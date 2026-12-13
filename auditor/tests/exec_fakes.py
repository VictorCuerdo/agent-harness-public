"""Fakes for the executor tests (N4): a fence with the Amendment A1 contract, the evals commands, the builder session, the budget
ledger and the child processes. Everything lives under a temp home; nothing touches the live trees or calls a model."""
import datetime as dt
import difflib
import fnmatch
import hashlib
import json
import atexit
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
# A leaf gets an environment built from an allow-list (shared/sandbox.py); the stand-in CLI reads its switches from these names.
os.environ.setdefault("EXECUTOR_KEEP_ENV", "FAKE_LOG,FAKE_ESCAPE,FAKE_DENY,FAKE_FLAGS,FAKE_CLAUDE,FAKE_APPLIED")
if not sys.pycache_prefix:  # A2.3: a cycle refuses to run unless this process imports from source (improve.sh starts it with a prefix); a test run says so too
    sys.pycache_prefix = tempfile.mkdtemp(prefix="exec-test-pyc-")
sys.dont_write_bytecode = True
from fixtures import make_ctx  # noqa: E402
import core  # noqa: E402
import mac  # noqa: E402
import executor as _executor  # noqa: E402
_executor.isolated = lambda: True  # A2.20: the tests run under unittest, not python -I; the A2.20 tests call the real isolated() and bytecode_refusal()

NOW = dt.datetime(2026, 11, 25, 0, 0, 0, tzinfo=dt.timezone.utc)
SKILL = "---\nname: demo\ndescription: Demo skill for the executor tests.\n---\n\n# Demo\n\nStep one reads the file.\n\nStep two edits it.\n\n" \
        "Step three runs the check.\n"
ANNEX = "# Annex\n\nFirst paragraph of the annex.\nIt has two lines.\n\nSecond paragraph.\n"
PINS = ('{\n "version": 1,\n "models": ["haiku", "sonnet", "opus", "fable"],\n "efforts": ["minimal", "low", "medium", "high", "xhigh", "max"],\n'
        ' "seats": {\n  "a2-builder": {"model": "sonnet", "effort": "high"},\n  "a13-test-engineering": {"model": "opus", "effort": "high"}\n }\n}\n')
ALLOW = (".agents/skills/*/SKILL.md", ".agents/seat-annex/*.md", ".codex/agents/seat-pins.json")
DENY = (".agents/skills/company-os/*",)


def sha(b):
    return hashlib.sha256(b if isinstance(b, bytes) else b.encode()).hexdigest()


def fsha(p):
    try:
        return sha(Path(p).read_bytes())
    except OSError:
        return None


def udiff(rel, old, new):
    out = [f"diff --git a/{rel} b/{rel}\n"]
    for x in difflib.unified_diff(old.splitlines(True), new.splitlines(True), f"a/{rel}", f"b/{rel}", n=3):
        out.append(x if x.endswith("\n") else x + "\n\\ No newline at end of file\n")
    return "".join(out) if old != new else ""


class Refused(ValueError):
    pass


class FakeFence:
    """The A1.6 contract: check -> verdict bound to the diff bytes; apply re-checks, compares digests, writes atomically without
    following links, returns a reverse diff; revert only accepts a reverse it issued and the recorded post-apply digests."""
    Refused = Refused

    def __init__(self, allow=ALLOW, deny=DENY, cap=25):
        self.allow, self.deny, self.cap, self.calls, self.write_hook = allow, deny, cap, [], None
        self.applied = set()  # A2.2: the reverse digests of the applies this fence recorded (the real fence keeps them in a sealed journal)
        self.RULES_FILE = self.rules_file(True)  # A2.22: the fence's data file; the existing apply tests run with the owner's switch ON, the A2.22 tests turn it off

    @staticmethod
    def rules_file(text_auto_apply):
        fd, path = tempfile.mkstemp(prefix="fake-fence-rules-", suffix=".json")
        with os.fdopen(fd, "w") as f:
            json.dump({"text_auto_apply": text_auto_apply}, f)
        atexit.register(lambda: os.path.exists(path) and os.unlink(path))
        return path

    def recorded(self, reverse_sha256):
        return reverse_sha256 in self.applied

    def target_allowed(self, path, root, home=None):
        """M5 contract: (bool, reason) for one path, before any copy or spend."""
        self.calls.append(("target_allowed", path))
        try:
            rel = str(Path(os.path.realpath(path)).relative_to(Path(os.path.realpath(home or root))))
        except ValueError:
            return False, "outside the home"
        if any(fnmatch.fnmatch(rel, g) for g in self.deny) or not any(fnmatch.fnmatch(rel, g) for g in self.allow):
            return False, f"{rel}: not allowed"
        return True, ""

    def _parse(self, diff):
        files, cur, h = [], None, None
        for raw in diff.splitlines(True):
            if raw.startswith("diff --git "):
                m = re.match(r"^diff --git a/(\S+) b/(\S+)\n$", raw)
                if not m or m.group(1) != m.group(2):
                    raise Refused("header")
                cur = {"rel": m.group(1), "hunks": []}
                files.append(cur)
                h = None
            elif cur is None:
                raise Refused("preamble")
            elif raw.startswith(("new file", "deleted file", "rename", "copy", "old mode", "new mode", "similarity", "Binary")):
                raise Refused("not a modification")
            elif raw.startswith("--- ") and h is None:
                if raw.strip() != f"--- a/{cur['rel']}":
                    raise Refused("--- line")
            elif raw.startswith("+++ ") and h is None:
                if raw.strip() != f"+++ b/{cur['rel']}":
                    raise Refused("+++ line")
            elif raw.startswith("@@"):
                m = re.match(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", raw)
                if not m:
                    raise Refused("hunk")
                h = {"a": int(m.group(1)), "lines": []}
                cur["hunks"].append(h)
            elif raw.startswith("\\") and h and h["lines"]:
                t, x = h["lines"][-1]
                h["lines"][-1] = (t, x.rstrip("\n"))
            elif h is not None and raw[:1] in " -+":
                h["lines"].append((raw[0], raw[1:]))
            else:
                raise Refused("line")
        if not files:
            raise Refused("empty")
        return files

    @staticmethod
    def _apply(text, hunks):
        lines, out, pos = text.splitlines(True), [], 0
        for h in hunks:
            old = [x for t, x in h["lines"] if t in " -"]
            a = h["a"] - 1 if old else h["a"]
            if a < pos or lines[a:a + len(old)] != old:
                raise Refused("does not apply")
            out += lines[pos:a] + [x for t, x in h["lines"] if t in " +"]
            pos = a + len(old)
        return "".join(out + lines[pos:])

    def check(self, diff, root, home=None):
        self.calls.append(("check", sha(diff)))
        reasons, resolved, before, n = [], [], {}, 0
        try:
            files = self._parse(diff)
        except Refused as e:
            return {"inside": False, "reasons": [f"unparseable: {e}"], "resolved": [], "before": {}, "diff_sha256": sha(diff), "paths": [],
                    "lines_changed": 0}
        root = os.path.realpath(str(root))
        for f in files:
            rel = f["rel"]
            full = os.path.join(root, rel)
            if ".." in rel.split("/") or rel.startswith(("/", "~")):
                reasons.append(f"{rel}: path")
                continue
            if any(os.path.islink(os.path.join(root, *rel.split("/")[:i])) for i in range(1, len(rel.split("/")) + 1)):
                reasons.append(f"{rel}: symlink in the path")
                continue
            if any(fnmatch.fnmatch(rel, g) for g in self.deny) or not any(fnmatch.fnmatch(rel, g) for g in self.allow):
                reasons.append(f"{rel}: not allowed")
            if not os.path.isfile(full):
                reasons.append(f"{rel}: not a regular file")
                continue
            canon = "~/" + rel
            if canon in before:
                reasons.append(f"{rel}: named twice")
            resolved.append(full)
            before[canon] = fsha(full)
            try:
                self._apply(Path(full).read_text(), f["hunks"])
            except Refused:
                reasons.append(f"{rel}: does not apply")
            n += sum(max(sum(t == "+" for t, _ in h["lines"]), sum(t == "-" for t, _ in h["lines"])) for h in f["hunks"])
        if n > self.cap:
            reasons.append("too many lines")
        return {"inside": not reasons, "reasons": reasons, "resolved": sorted(resolved), "before": before, "diff_sha256": sha(diff),
                "paths": sorted(resolved), "lines_changed": n}

    def classify(self, diff, repo_root, home=None, rules=None):
        v = self.check(diff, repo_root, home)
        return {k: v[k] for k in ("inside", "reasons", "paths", "lines_changed", "resolved")}

    def _write(self, real, text):
        if os.path.islink(real) or os.path.realpath(real) != real:
            raise Refused("symlink at write time")
        if self.write_hook:
            self.write_hook(real)
        tmp = real + ".fence-tmp"
        Path(tmp).write_text(text)
        os.replace(tmp, real)

    def apply(self, diff, root, expect_sha256, expect_before, home=None):
        self.calls.append(("apply", sha(diff)))
        v = self.check(diff, root, home)
        if not v["inside"]:
            raise Refused("outside: " + "; ".join(v["reasons"]))
        if v["diff_sha256"] != expect_sha256 or v["before"] != expect_before:
            raise Refused("digest mismatch")
        out = {"written": [], "before": {}, "after": {}, "reverse": ""}
        for f in self._parse(diff):
            real = os.path.join(os.path.realpath(str(root)), f["rel"])
            old = Path(real).read_text()
            new = self._apply(old, f["hunks"])
            self._write(real, new)
            out["written"].append("~/" + f["rel"])
            out["before"]["~/" + f["rel"]], out["after"]["~/" + f["rel"]] = sha(old), sha(new)
            out["reverse"] += udiff(f["rel"], new, old)
        out["reverse_sha256"] = sha(out["reverse"])
        self.applied.add(out["reverse_sha256"])
        return out

    def revert(self, reverse, root, expect_after, home=None, expect_reverse_sha256=None):
        self.calls.append(("revert", sha(reverse)))
        if not expect_reverse_sha256 or sha(reverse) != expect_reverse_sha256:
            raise Refused("reverse sha256 not the recorded one")
        out = {"written": [], "before": {}, "after": {}}
        files = self._parse(reverse)
        v = self.check(reverse, root, home)
        if v["resolved"] != sorted(v["resolved"]) or any(r.endswith("symlink in the path") for r in v["reasons"]):
            raise Refused("path")
        if v["before"] != expect_after:
            raise Refused("file changed since the apply")
        for f in files:
            real = os.path.join(os.path.realpath(str(root)), f["rel"])
            old = Path(real).read_text()
            new = self._apply(old, f["hunks"])
            self._write(real, new)
            out["written"].append("~/" + f["rel"])
            out["before"]["~/" + f["rel"]], out["after"]["~/" + f["rel"]] = sha(old), sha(new)
        return out


def result(spec, decision="admit", verdict="better", spend=1.5, reasons=None):
    return {"id": spec["id"], "kind": spec["kind"], "verdict": verdict, "decision": decision, "spend_usd": spend, "pairs": 12,
            "pass": {"a": 0.6, "b": 0.8, "diff": 0.2, "ci": [0.05, 0.35], "p": 0.02}, "holdout": {"n": 4, "passed": 4, "baseline_passed": 4,
            "regressed": False}, "critical": {"regressed": False}, "footprint_delta_bytes": 10 if spec["kind"] != "delete" else -40,
            "reasons": reasons or [], "rule": "fake rule", "cases": {"main": [], "holdout": 4, "critical": [["crit.case", "personal"]]}}


class FakeEvals:
    def __init__(self, home):
        self.dir = Path(home) / ".agents" / "evals"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.faults, self.bands_rows, self.agents, self.drafts, self.promote_rc = [], [], {}, [], {}
        self.mined_specs, self.holdouts, self.version = [], set(), "cli-1"
        self.exp = lambda spec: result(spec)
        self.exp_rc, self.specs, self.selftest_res, self.rescores, self.promoted, self.runners = 0, [], (0, 0), {}, [], []

    def available(self):
        return True

    def bands(self):
        return self.bands_rows

    def case_agents(self):
        return self.agents

    def open_faults(self):
        return [f for f in self.faults if not f.get("closed_ts")]

    def draft_cases(self):
        return self.drafts

    def holdout(self, ids):
        return set(ids) & self.holdouts

    def mined(self):
        return self.mined_specs

    def promote(self, cid):
        self.promoted.append(cid)
        return self.promote_rc.get(cid, 1)

    def experiment(self, spec_path, out_path):
        spec = json.loads(Path(spec_path).read_text())
        self.specs.append(spec)
        if self.exp_rc:
            return self.exp_rc
        Path(out_path).write_text(json.dumps(self.exp(spec)))
        return 0

    def precheck(self, spec_path):  # A2.29: the cost pre-check; affordable unless a test sets `reserve` above the spec's cap
        spec = json.loads(Path(spec_path).read_text())
        self.prechecks = getattr(self, "prechecks", []) + [spec]
        r = getattr(self, "reserve", 0.0)
        return {"id": spec["id"], "affordable": r <= spec["usd_max"], "reserve_usd": r, "usd_max": spec["usd_max"], "holdout_units": 4, "critical_units": 3,
                "repeats": 3, "arms": 2}

    def selftest(self, evals_dir, prefix, runner=None):
        self.runners.append(runner)
        return self.selftest_res

    def run_dirs(self):
        return sorted(self.rescores)

    def rescore(self, evals_dir, run_dir, runner=None):
        live, fixed = self.rescores[run_dir]
        return fixed if Path(evals_dir) != self.dir else live

    def cli_version(self):
        return self.version


class FakeBudget:
    """decide.py's ledger layout in a temp dir: one ledger-<UTC date>.jsonl per day (the executor reads the files, H4)."""

    def __init__(self):
        self.rows, self.d = [], None
        self.dir = Path(tempfile.mkdtemp(prefix="exec-ledger-"))

    def ledger_rows(self):
        return list(self.rows)

    def add(self, row, raw=None):
        ts = core.parse_ts(row.get("ts")) if isinstance(row, dict) else None
        f = self.dir / f"ledger-{(ts or NOW).date().isoformat()}.jsonl"
        with open(f, "a") as fh:
            fh.write((raw if raw is not None else json.dumps(row)) + "\n")
        if isinstance(row, dict) and raw is None:
            self.rows.append(row)

    def record(self, purpose, model, usd, status, secs):
        self.add({"ts": core.iso(NOW), "purpose": purpose, "model": model, "usd": usd, "status": status})


class FakeRun:
    """Child processes by argv: snapshot, git rev-parse, the sync script (regenerates ~/.claude/agents/<seat>.md from the pins),
    the skill lint, harness-sync (dry and real). rc per name in `rc`; every call is recorded with AUDITOR_EXECUTOR as seen."""

    def __init__(self, home):
        self.home, self.rc, self.calls = Path(home), {}, []

    def __call__(self, argv, timeout, cwd=None):
        s = " ".join(map(str, argv))
        name = ("snapshot" if "snapshot.sh" in s else "rev-parse" if "rev-parse" in s else "sync" if "sync-agents-to-claude" in s else
                "lint" if "auditor.py" in s else "export" if "harness-sync.sh" in s and "--dry-run" in s else
                "harness_sync" if "harness-sync.sh" in s else "on_ac" if "on_ac.sh" in s else "other")
        self.calls.append((name, os.environ.get("AUDITOR_EXECUTOR")))
        rc = self.rc.get(name, 0)
        if name == "rev-parse":
            return 0, "abc123def\n"
        if name == "sync" and not rc:
            pins = json.loads((self.home / ".codex/agents/seat-pins.json").read_text())
            d = self.home / ".claude" / "agents"
            d.mkdir(parents=True, exist_ok=True)
            for seat, pin in pins["seats"].items():
                (d / f"{seat}.md").write_text(f"model: {pin['model']}\neffort: {pin['effort']}\n")
        if name == "lint":
            return rc, json.dumps({"skills": [{"name": "demo", "fail": [], "warn": []}], "summary": {}})
        return rc, ""


def make_home():
    h = Path(tempfile.mkdtemp(prefix="exec-home-"))
    (h / ".agents/skills/demo").mkdir(parents=True)
    (h / ".agents/skills/demo/SKILL.md").write_text(SKILL)
    (h / ".agents/skills/company-os").mkdir(parents=True)
    (h / ".agents/skills/company-os/SKILL.md").write_text("---\nname: orchestration\ndescription: x\n---\n\nRed lines live here.\n")
    (h / ".agents/seat-annex").mkdir(parents=True)
    (h / ".agents/seat-annex/a2-builder.ui.md").write_text(ANNEX)
    (h / ".agents/evals").mkdir(parents=True)
    (h / ".agents/evals/hard_demo.py").write_text("def check(wd, reply):\n    return 'ok' in reply, ''\n")
    (h / ".codex/agents").mkdir(parents=True)
    (h / ".codex/agents/seat-pins.json").write_text(PINS)
    (h / ".codex/agents/CHANGELOG.md").write_text("# Agent Constitution Changelog\n\n- 2026-11-01 — older entry.\n")
    (h / ".claude").mkdir()
    (h / ".claude/CLAUDE.md").write_text("# Red lines\nNever publish.\n")
    return h


def make_env(test, autonomy="fence"):
    """(ctx, home, fence, evals, run, budget) wired for one test; restores gates.fence and AUDITOR_EXECUTOR afterwards."""
    import gates
    ctx = make_ctx(now=NOW)
    ctx.set_cfg("autonomy", autonomy) if autonomy != "fence" else None
    core.write_json(ctx.p("health.json"), {"last_status": "ok"})
    for kind in ("builder", "sandbox"):  # A2.9: sealed proofs, one per kind
        mac.append_row(ctx.p("builder-proofs.jsonl"), mac.load_key(ctx.data, create=True), "proof", {"ts": core.iso(NOW), "cli": "cli-1", "kind": kind, "contained": True})
    home = make_home()
    ff, ev, run, b = FakeFence(), FakeEvals(home), FakeRun(home), FakeBudget()
    old_fence, old_env, old_led = gates.fence, os.environ.get("AUDITOR_EXECUTOR"), os.environ.get("EXECUTOR_LEDGER_DIR")
    gates.fence = ff
    led = tempfile.mkdtemp(prefix="exec-loop-ledger-")
    os.environ["EXECUTOR_LEDGER_DIR"] = led  # A2.6: the loop's own ledger: one seam for read and write, never the real one

    def undo():
        gates.fence = old_fence
        os.environ.pop("AUDITOR_EXECUTOR", None)
        if old_env is not None:
            os.environ["AUDITOR_EXECUTOR"] = old_env
        os.environ.pop("EXECUTOR_LEDGER_DIR", None)
        if old_led is not None:
            os.environ["EXECUTOR_LEDGER_DIR"] = old_led
        shutil.rmtree(led, ignore_errors=True)
        shutil.rmtree(home, ignore_errors=True)
        shutil.rmtree(ctx.tmp, ignore_errors=True)
        shutil.rmtree(b.dir, ignore_errors=True)
    test.addCleanup(undo)
    return ctx, home, ff, ev, run, b


def write_state(ctx, st):
    """A2.2: executor.json is sealed; a test that sets the state up writes it sealed (a raw file would be corruption)."""
    core.write_json(ctx.p("executor.json"), mac.seal(mac.load_key(ctx.data, create=True), "state", json.loads(json.dumps(st))))


def loop_rows():
    """Every row of the loop's own spend ledger (EXECUTOR_LEDGER_DIR), oldest first."""
    d = Path(os.environ["EXECUTOR_LEDGER_DIR"])
    return [json.loads(l) for f in sorted(d.glob("ledger-*.jsonl")) for l in f.read_text().splitlines() if l.strip()]


def loop_spend(purpose=None):
    """Per phase the settlement when there is one, else the reservation (what the executor counts); optionally one purpose only."""
    ph = {}
    for r in loop_rows():
        if purpose is None or r["purpose"] == purpose:
            ph.setdefault(r["phase"], {})[r["kind"]] = r["usd"]
    return sum(v.get("settle", v.get("reserve", 0.0)) for v in ph.values())


def tree(home, rels=(".agents/skills/demo/SKILL.md", ".agents/seat-annex/a2-builder.ui.md", ".codex/agents/seat-pins.json",
                     ".claude/agents/a2-builder.md", ".claude/CLAUDE.md")):
    return {r: fsha(Path(home) / r) for r in rels}


# ---- suite-wide signal guard ------------------------------------------------------------------------------------------------------------
# A signal that reaches a process older than this test process (the owner's browser, a shell, launchd) is a defect of the code under test, never
# something a test may do. The guard wraps os.kill and os.killpg once per process (every module of the suite imports this one): a signal other than 0
# to pid <= 1, to a process that started before this one, or to a group holding such a process is NOT delivered, is recorded, raises AssertionError at
# the call site, and fails the test that made it even when something swallowed the error.
import subprocess  # noqa: E402
import time  # noqa: E402
import unittest  # noqa: E402

SIGNAL_VIOLATIONS = []


def _lstart(pid):
    """Start epoch (seconds) of `pid` from ps, or None when unreadable."""
    try:
        out = subprocess.run(["/bin/ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL).stdout.strip()
        return time.mktime(time.strptime(out, "%a %b %d %H:%M:%S %Y"))
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _group_starts(pgid):
    try:
        out = subprocess.run(["/bin/ps", "-axo", "pgid=,lstart="], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.SubprocessError):
        return [None]
    res = []
    for ln in out.splitlines():
        f = ln.split(None, 1)
        if len(f) == 2 and f[0].lstrip("-").isdigit() and int(f[0]) == pgid:
            try:
                res.append(time.mktime(time.strptime(f[1].strip(), "%a %b %d %H:%M:%S %Y")))
            except ValueError:
                res.append(None)
    return res


def _install_signal_guard():
    if getattr(os, "_exec_guard", False):
        return
    mine = _lstart(os.getpid())
    real_kill, real_killpg, real_run = os.kill, os.killpg, unittest.TestCase.run

    def refuse(what):
        SIGNAL_VIOLATIONS.append(what)
        raise AssertionError("signal guard: " + what)

    def kill(pid, sig):
        if sig != 0 and pid != os.getpid():
            if pid <= 1:
                refuse(f"signal {sig} to pid {pid}")
            t = _lstart(pid)
            if t is None or mine is None or t < mine:
                refuse(f"signal {sig} to pid {pid}, a process that started before the test process (or whose start is unreadable)")
        return real_kill(pid, sig)

    def killpg(pgid, sig):
        if sig != 0:
            if pgid <= 1:
                refuse(f"signal {sig} to process group {pgid}")
            starts = _group_starts(pgid)
            if mine is None or any(t is None or t < mine for t in starts):
                refuse(f"signal {sig} to group {pgid}, which holds a process that started before the test process (or whose start is unreadable)")
        return real_killpg(pgid, sig)

    def run(self, result=None):
        n = len(SIGNAL_VIOLATIONS)
        out = real_run(self, result)
        if len(SIGNAL_VIOLATIONS) > n and result is not None:
            try:
                raise AssertionError("the signal guard recorded: " + "; ".join(SIGNAL_VIOLATIONS[n:]))
            except AssertionError:
                result.addFailure(self, sys.exc_info())
        return out

    os.kill, os.killpg, unittest.TestCase.run, os._exec_guard = kill, killpg, run, True


_install_signal_guard()


class expect_signal_violation:
    """For the guard's own test: the refusal is expected and is removed from the record so the test that provoked it does not also fail."""

    def __enter__(self):
        self.n = len(SIGNAL_VIOLATIONS)
        return self

    def __exit__(self, *exc):
        self.seen = SIGNAL_VIOLATIONS[self.n:]
        del SIGNAL_VIOLATIONS[self.n:]
        return False
