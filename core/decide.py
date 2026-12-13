#!/usr/bin/env python3
"""Vendor-neutral decision layer: ask an external probabilistic classifier a few questions about a piece of state.

  decide(state, questions, *, provenance, purpose, project=None) -> {question: answer | None}
    answer = {"choice", "p", "probabilities"} | {"p"} (yes/no) | {"score", "probabilities"}; "p" is the probability of
    the chosen option (threshold on it, never on a spread statistic). None = no answer: a failure is never a "no",
    the caller falls back (e.g. to a local model).
  decide_ex(...) -> (answers, info)       same, plus {status, usd, secs, in_tokens, cache_hit, model}
  python3 decide.py --selftest | --canary

question = {"type": "choice"|"noul"|"score", "instructions": ..., "criteria": ...}.
Backend: DECIDE_BACKEND (environment, else ~/.agents/adapters/env) names ~/.agents/adapters/<name>.py, which provides
MODEL_ID (the pinned model), ask(state, questions, ledger=False) -> object with answers, usage, usd, secs, model, error,
status (HTTP status, 0 = network), rid, and optionally aliases() -> {alias: model that answers}. No backend -> None.

Gate, in order, each refusing BEFORE any request: provenance in {personal, synthetic} (corporate and unknown never go
external); credential redaction (umlib.redact); size cap. Then: kill switch
(<DIR>/STOP, created on 401/403), per-question cache (answers and probabilities only, never state text), circuit
breaker, per-run and daily budgets, response.model == pin. Every call appends a numbers-only ledger row.
"""
import datetime as dt
import hashlib
import importlib.util
import json
import os
import re
import sqlite3
import sys
import threading
import time
from contextlib import closing
from pathlib import Path

HOME = Path.home()
AGENTS = HOME / ".agents"
sys.path.insert(0, str(AGENTS / "user-model" / "bin"))
import umlib  # noqa: E402

DIR = HOME / ".local" / "share" / "agent-harness" / "decide"
ADAPTERS = AGENTS / "adapters"
PROVENANCE_OK = {"personal", "corporate", "synthetic"}  # CEO 2026-11-22: both accounts feed the classifier
MAX_CHARS = 120_000  # request body cap (~30k tokens, under the per-question limit)
BREAKER_N, BREAKER_T = 5, 300  # consecutive 5xx/network failures -> open for this many seconds
RUN_USD = float(os.environ.get("DECIDE_RUN_USD", 0.50))
DAILY_USD = float(os.environ.get("DECIDE_DAILY_USD", 2.00))
_lock = threading.Lock()
_RUN = [0.0]
_AD = {}


def _cfg(key):
    if os.environ.get(key):
        return os.environ[key]
    try:
        for line in (ADAPTERS / "env").read_text().splitlines():
            m = re.match(rf"\s*(?:export\s+)?{key}=(.*)", line)
            if m:
                return m.group(1).strip().strip("\"'")
    except OSError:
        pass
    return None


def _adapter():
    name = _cfg("DECIDE_BACKEND")
    if not name or not re.fullmatch(r"[A-Za-z0-9_]+", name):
        return None
    if name not in _AD:
        try:
            spec = importlib.util.spec_from_file_location(f"adapter_{name}", ADAPTERS / f"{name}.py")
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            _AD[name] = mod
        except Exception:
            return None
    return _AD[name]


# ---- gate ------------------------------------------------------------------------------------
def _redact(x):
    """umlib.redact on every string of the state (dict keys untouched)."""
    def walk(v):
        if isinstance(v, str):
            return umlib.redact(v)
        if isinstance(v, list):
            return [walk(i) for i in v]
        if isinstance(v, dict):
            return {k: walk(i) for k, i in v.items()}
        return v

    return walk(x)


def _canon(x):
    return json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


# ---- runtime state ---------------------------------------------------------------------------
def _db():
    DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    c = sqlite3.connect(DIR / "cache.sqlite", timeout=10)
    c.execute("create table if not exists cache(k text primary key, v text, ts real)")
    c.execute("create table if not exists kv(k text primary key, v text)")
    return c


def _ledger_file():
    return DIR / f"ledger-{dt.datetime.now(dt.timezone.utc):%Y-%m-%d}.jsonl"


def _day_spent():
    """Today's spend. Fails closed: an unparseable row, or a cost that is not a finite non-negative number, reads as an exhausted budget."""
    try:
        lines = _ledger_file().read_text().splitlines()
    except OSError:
        return 0.0
    total = 0.0
    for l in lines:
        if not l.strip():
            continue
        try:
            v = float(json.loads(l).get("usd", 0))
        except (ValueError, TypeError, AttributeError):
            return float("inf")
        if v != v or v in (float("inf"), float("-inf")) or v < 0:
            return float("inf")
        total += v
    return total


def _breaker(failed=None):
    """failed=None: read -> seconds the breaker stays open (0 = closed). True/False: record a failure/success."""
    with _lock, closing(_db()) as c:
        row = c.execute("select v from kv where k='breaker'").fetchone()
        st = json.loads(row[0]) if row else {"fails": 0, "until": 0}
        if failed is None:
            return max(0.0, st["until"] - time.time())
        st["fails"] = st["fails"] + 1 if failed else 0
        st["until"] = time.time() + BREAKER_T if failed and st["fails"] >= BREAKER_N else 0
        c.execute("insert or replace into kv values('breaker', ?)", (json.dumps(st),))
        c.commit()


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _norm(q, a):
    """Raw answer -> normalized answer, or None when it does not have the shape the question needs."""
    t = q.get("type")
    if not isinstance(a, dict) or a.get("type", t) != t:
        return None
    if t == "choice":
        pr, c = a.get("probabilities"), a.get("choice")
        if not isinstance(pr, dict) or c not in pr or not _num(pr[c]):
            return None
        return {"choice": c, "p": pr[c], "probabilities": pr}
    if t == "noul":
        return {"p": a["noul"]} if _num(a.get("noul")) and 0 <= a["noul"] <= 1 else None
    if t == "score":
        pr = a.get("probabilities")
        return {"score": a["score"], "probabilities": pr} if a.get("score") is not None and isinstance(pr, dict) else None
    return None


# ---- decide ----------------------------------------------------------------------------------
def decide_ex(state, questions, *, provenance, purpose, project=None, cache=True):
    none = {n: None for n in questions}
    ad = _adapter()
    if ad is None or not questions:
        return none, {"status": "no_backend", "usd": 0.0, "secs": 0.0, "in_tokens": 0, "cache_hit": False, "model": None}
    pin, t0 = ad.MODEL_ID, time.monotonic()

    def out(status, answers=None, usd=0.0, tokens=0, hit=False, model=None):
        info = {"status": status, "usd": usd, "secs": round(time.monotonic() - t0, 3), "in_tokens": tokens,
                "cache_hit": hit, "model": model or pin}
        row = {"ts": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "purpose": purpose,
               "provenance": provenance if isinstance(provenance, str) else None, "model": pin, "in_tokens": tokens,
               "usd": usd, "secs": info["secs"], "cache_hit": hit, "status": status}
        with _lock:
            DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
            with open(_ledger_file(), "a") as f:
                f.write(json.dumps(row) + "\n")
        return (answers or none), info

    if provenance not in PROVENANCE_OK:
        return out("refused:provenance")
    state = _redact(state)
    if len(_canon([state, questions])) > MAX_CHARS:
        return out("refused:size")
    if (DIR / "STOP").exists():
        return out("stopped")
    cs = _canon(state)
    keys = {n: hashlib.sha256("\0".join((pin, cs, _canon(q))).encode()).hexdigest() for n, q in questions.items()}
    answers = dict(none)
    if cache:
        with closing(_db()) as c:
            for n, k in keys.items():
                row = c.execute("select v from cache where k=?", (k,)).fetchone()
                if row:
                    answers[n] = json.loads(row[0])
    miss = {n: q for n, q in questions.items() if answers[n] is None}
    if not miss:
        return out("hit", answers, hit=True)
    if _breaker() > 0:
        return out("breaker_open", answers)
    if _RUN[0] >= RUN_USD:  # ponytail: checked before the call, so one request can overshoot; add a token estimate if that matters
        return out("budget:run", answers)
    if _day_spent() >= DAILY_USD:
        return out("budget:daily", answers)
    r = ad.ask(state, miss, ledger=False)
    usd, tokens = float(r.usd or 0), int((r.usage or {}).get("input_tokens") or 0)
    with _lock:
        _RUN[0] += usd
    if r.error:
        if not str(r.error).startswith("refused"):
            _breaker(r.status == 0 or r.status == 408 or r.status >= 500)
        if r.status in (401, 403):
            DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
            (DIR / "STOP").write_text(f"{dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')} http {r.status}\n")
        return out(f"error:{str(r.error)[:150]}", answers, usd, tokens, model=r.model)
    _breaker(False)
    if r.model != pin:
        return out(f"model_mismatch:{str(r.model)[:60]}", answers, usd, tokens, model=r.model)
    with closing(_db()) as c:
        for n in miss:
            a = _norm(miss[n], (r.answers or {}).get(n))
            answers[n] = a
            if a is not None and cache:
                c.execute("insert or replace into cache values(?, ?, ?)", (keys[n], _canon(a), time.time()))
        c.commit()
    return out("ok", answers, usd, tokens, model=r.model)


def decide(state, questions, *, provenance, purpose, project=None):
    return decide_ex(state, questions, provenance=provenance, purpose=purpose, project=project)[0]


# ---- version canary --------------------------------------------------------------------------
def _decision(q, a, th):
    """Post-threshold decision of one answer: the label (or ESCALATE below the threshold), or yes/no/unsure."""
    if a is None:
        return None
    if q["type"] == "choice":
        return a["choice"] if a["p"] >= th["choice"] else "ESCALATE"
    return "yes" if a["p"] >= th["noul_hi"] else "no" if a["p"] <= th["noul_lo"] else "unsure"


def canary(path=None):
    """Frozen synthetic cases vs expected post-threshold decisions, cache bypassed. Exit 1 on drift beyond noise
    (any easy/negative case changed, or more hard cases changed than `hard_tolerance` allows), a pin mismatch or any
    error. A moved alias is a notice (re-validate before bumping the pin), not a failure."""
    ad = _adapter()
    if ad is None:
        print("canary: no backend configured")
        return 0
    spec = json.loads(Path(path or ADAPTERS / "canary_cases.json").read_text())
    qs, th, bad, errs, hard_bad, tiers = spec["questions"], spec["thresholds"], [], [], 0, {}
    for case in spec["cases"]:
        ans, info = decide_ex(case["state"], qs, provenance="synthetic", purpose="canary", cache=False)
        tiers[case["tier"]] = tiers.get(case["tier"], 0) + 1
        got = {n: _decision(qs[n], ans[n], th) for n in qs}
        if None in got.values():
            errs.append(f"{case['id']}: {info['status']}")
            continue
        diff = {n: (case["expect"][n], got[n]) for n in case["expect"] if got[n] != case["expect"][n]}
        if diff:
            bad.append((case, diff))
            hard_bad += case["tier"] == "hard"
    allowed = int(spec.get("hard_tolerance", 0.25) * tiers.get("hard", 0))
    hard_ok = hard_bad <= allowed
    firm = [(c, d) for c, d in bad if c["tier"] != "hard"]
    print(f"canary: backend={_cfg('DECIDE_BACKEND')} pin={ad.MODEL_ID} cases={len(spec['cases'])} " + " ".join(f"{k}={v}" for k, v in sorted(tiers.items())))
    print(f"  changed: easy/negative {len(firm)} (allowed 0), hard {hard_bad} (allowed {allowed}); errors {len(errs)}")
    for c, d in bad:
        print(f"    {c['id']} ({c['tier']}): " + ", ".join(f"{n} expected {e} got {g}" for n, (e, g) in d.items()))
    for e in errs:
        print(f"    error {e}")
    al = ad.aliases() if hasattr(ad, "aliases") else {}
    print("  aliases: " + (", ".join(f"{k} -> {v}" for k, v in al.items()) or "none listed"))
    moved = {k: v for k, v in al.items() if v != ad.MODEL_ID}
    for k, v in moved.items():
        print(f"  NOTICE alias {k} answers with {v}, pin is {ad.MODEL_ID}: re-validate before bumping the pin")
    ok = not firm and hard_ok and not errs
    print("  RESULT: " + ("OK" if ok else "DRIFT"))
    return 0 if ok else 1


# ---- selftest (offline: a fake adapter, a temp dir, no network) ------------------------------
_FAKE = '''
import types
MODEL_ID = "fake-1"
calls = []
mode = {"model": "fake-1", "status": 200, "error": None}
def ask(state, questions, ledger=False):
    calls.append((state, questions))
    ns = types.SimpleNamespace
    if mode["error"]:
        return ns(answers={}, usage={}, usd=0.0, secs=0.0, model=mode["model"], error=mode["error"], status=mode["status"], rid="r1")
    ans = {}
    for n, q in questions.items():
        ans[n] = {"choice": {"type": "choice", "choice": "A", "confidence": 0.9, "probabilities": {"A": 0.8, "B": 0.2}},
                  "noul": {"type": "noul", "noul": 0.9},
                  "score": {"type": "score", "score": 3, "confidence": 0.5, "legend": {}, "probabilities": {"3": 0.6}}}[q["type"]]
    return ns(answers=ans, usage={"input_tokens": 1000}, usd=0.000042, secs=0.01, model=mode["model"], error=None, status=200, rid="r1")
'''


def _selftest():
    import tempfile
    global DIR, ADAPTERS, RUN_USD, DAILY_USD
    tmp = Path(tempfile.mkdtemp(prefix="decide-selftest-"))
    DIR, ADAPTERS = tmp / "d", tmp / "adapters"
    ADAPTERS.mkdir()
    (ADAPTERS / "fake.py").write_text(_FAKE)
    os.environ.pop("DECIDE_BACKEND", None)
    q = {"label": {"type": "choice", "instructions": "x", "criteria": {"A": "a", "B": "b"}}}
    qn = {"asked": {"type": "noul", "instructions": "y"}}
    checks = []

    def chk(name, ok):
        checks.append((name, bool(ok)))

    r = decide({"t": "hello"}, q, provenance="personal", purpose="t")
    chk("no backend configured -> None", r == {"label": None})
    os.environ["DECIDE_BACKEND"] = "fake"
    ad = _adapter()
    n = len(ad.calls)
    for prov in ("unknown", None):
        chk(f"provenance {prov!r} refused before any request", decide({"t": "hello"}, q, provenance=prov, purpose="t") == {"label": None})
    chk("provenance gate sent nothing", len(ad.calls) == n)
    chk("size cap refuses before any request", decide({"t": "x" * (MAX_CHARS + 1)}, q, provenance="personal", purpose="t") == {"label": None} and len(ad.calls) == n)
    chk("provenance 'corporate' is accepted", decide({"t": "hello corp"}, q, provenance="corporate", purpose="t")["label"] is not None and len(ad.calls) == n + 1)
    fake_a = "sk-ant-" + "x" * 30
    decide({"t": f"my key is {fake_a}"}, q, provenance="personal", purpose="t")
    sent = json.dumps(ad.calls[-1][0])
    chk("credentials redacted before the request", fake_a not in sent and "[REDACTED:anthropic-key]" in sent)
    # normalization, cache
    n = len(ad.calls)
    allq = {**q, **qn, "lvl": {"type": "score", "instructions": "z", "criteria": {"1": "a", "3": "b"}}}
    st = {"t": "UNIQUE-MARKER-XYZ"}
    a1, i1 = decide_ex(st, allq, provenance="personal", purpose="t")
    chk("normalized answers", a1["label"] == {"choice": "A", "p": 0.8, "probabilities": {"A": 0.8, "B": 0.2}}
        and a1["asked"] == {"p": 0.9} and a1["lvl"]["score"] == 3)
    a2, i2 = decide_ex(st, allq, provenance="personal", purpose="t")
    chk("second pass served from cache, no request, $0", a2 == a1 and len(ad.calls) == n + 1 and i2["cache_hit"] and i2["usd"] == 0.0)
    a3, _ = decide_ex(st, {**allq, "extra": {"type": "noul", "instructions": "new"}}, provenance="personal", purpose="t")
    chk("only the uncached question is sent", list(ad.calls[-1][1]) == ["extra"] and a3["label"] == a1["label"])
    blob = b"".join(p.read_bytes() for p in DIR.iterdir())
    chk("cache and ledger hold no state text", b"UNIQUE-MARKER-XYZ" not in blob)
    rows = [json.loads(l) for f in DIR.glob("ledger-*.jsonl") for l in f.read_text().splitlines()]
    chk("ledger rows are numbers and short statuses", all(set(x) == {"ts", "purpose", "provenance", "model", "in_tokens", "usd", "secs", "cache_hit", "status"} for x in rows)
        and any(x["status"] == "refused:provenance" for x in rows) and any(x["cache_hit"] for x in rows))
    # model pin
    ad.mode["model"] = "fake-2"
    n = len(ad.calls)
    a, i = decide_ex({"t": "pin"}, q, provenance="personal", purpose="t")
    chk("model mismatch -> None, status recorded", a == {"label": None} and i["status"].startswith("model_mismatch:fake-2"))
    ad.mode["model"] = "fake-1"
    decide({"t": "pin"}, q, provenance="personal", purpose="t")
    chk("mismatched answer was not cached", len(ad.calls) == n + 2)
    # failure is never a no; request id kept; breaker
    ad.mode.update(error="http 529 [request r-529]", status=529)
    a, i = decide_ex({"t": "down 0"}, q, provenance="personal", purpose="t")
    chk("failure -> None with request id in status", a == {"label": None} and "[request r-529]" in i["status"])
    for k in range(1, BREAKER_N):
        decide({"t": f"down {k}"}, q, provenance="personal", purpose="t")
    n = len(ad.calls)
    a, i = decide_ex({"t": "down open"}, q, provenance="personal", purpose="t")
    chk("breaker open after N failures: None without calling", a == {"label": None} and i["status"] == "breaker_open" and len(ad.calls) == n)
    with closing(_db()) as c:
        c.execute("insert or replace into kv values('breaker', ?)", (json.dumps({"fails": BREAKER_N, "until": time.time() - 1}),))
        c.commit()
    ad.mode.update(error=None, status=200)
    a, i = decide_ex({"t": "recovered"}, q, provenance="personal", purpose="t")
    chk("breaker half-opens after T and closes on success", a["label"] is not None and len(ad.calls) == n + 1 and _breaker() == 0)
    # 4xx does not trip the breaker
    ad.mode.update(error="http 422", status=422)
    for k in range(BREAKER_N + 1):
        decide({"t": f"bad {k}"}, q, provenance="personal", purpose="t")
    chk("4xx errors do not open the breaker", _breaker() == 0)
    # kill switch
    ad.mode.update(error="http 401", status=401)
    decide({"t": "auth"}, q, provenance="personal", purpose="t")
    chk("401 creates the STOP file", (DIR / "STOP").exists())
    ad.mode.update(error=None, status=200)
    n = len(ad.calls)
    a, i = decide_ex({"t": "after stop"}, q, provenance="personal", purpose="t")
    chk("STOP file: None without calling", a == {"label": None} and i["status"] == "stopped" and len(ad.calls) == n)
    (DIR / "STOP").unlink()
    chk("removing STOP resumes", decide({"t": "after stop"}, q, provenance="personal", purpose="t")["label"] is not None)
    # budgets
    RUN_USD, DAILY_USD = _RUN[0], 1e9
    a, i = decide_ex({"t": "budget run"}, q, provenance="personal", purpose="t")
    chk("per-run budget exhausted -> None", a == {"label": None} and i["status"] == "budget:run")
    RUN_USD, DAILY_USD = 1e9, _day_spent()
    a, i = decide_ex({"t": "budget day"}, q, provenance="personal", purpose="t")
    chk("daily budget exhausted -> None", a == {"label": None} and i["status"] == "budget:daily")
    a, i = decide_ex(st, allq, provenance="personal", purpose="t")
    chk("cache hits stay free when the budget is spent", i["cache_hit"] and a["label"] is not None)
    RUN_USD = DAILY_USD = 1e9
    # canary logic on the fake backend
    import contextlib
    import io

    def quiet(path):
        with contextlib.redirect_stdout(io.StringIO()):
            return canary(path)
    cases = {"questions": q, "thresholds": {"choice": 0.7, "noul_hi": 0.7, "noul_lo": 0.3}, "hard_tolerance": 0.5,
             "cases": [{"id": "e1", "tier": "easy", "state": {"t": "c1"}, "expect": {"label": "A"}},
                       {"id": "h1", "tier": "hard", "state": {"t": "c2"}, "expect": {"label": "B"}},
                       {"id": "h2", "tier": "hard", "state": {"t": "c3"}, "expect": {"label": "A"}}]}
    cp = tmp / "cases.json"
    cp.write_text(json.dumps(cases))
    chk("canary tolerates hard-case noise", quiet(cp) == 0)
    cases["cases"][0]["expect"]["label"] = "B"
    cp.write_text(json.dumps(cases))
    chk("canary fails when an easy case changes", quiet(cp) == 1)
    cases["cases"][0]["expect"]["label"] = "A"
    cp.write_text(json.dumps(cases))
    ad.mode["model"] = "fake-2"
    chk("canary fails on a pin mismatch", quiet(cp) == 1)
    for name, ok in checks:
        print(("PASS " if ok else "FAIL ") + name)
    return all(ok for _, ok in checks)


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        sys.exit(0 if _selftest() else 1)
    if sys.argv[1:] == ["--canary"]:
        sys.exit(canary())
    print(__doc__)
