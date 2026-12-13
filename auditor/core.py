"""Shared plumbing for the cycle auditor: config, paths, guarded append-only journals, atomic writes, statistics.
Python stdlib only. Journals hold pointers, counts, hashes and names, never prompt or tool-output text (see guard.py)."""
import contextlib
import datetime as dt
import fcntl
import hashlib
import json
import math
import os
import secrets
import sys
import unicodedata
from pathlib import Path

import re

import guard

HOME = Path.home()
CODE = Path(__file__).resolve().parent
SCHEMA = 1

DEFAULTS = {
    "schema_version": SCHEMA,
    # scope (exclusions live here, never in code)
    "transcript_root": "~/.claude/projects",
    "exclude_dir_globs": ["*-private*"],
    "labels_path": "~/.claude/user-model/labels.jsonl",
    "skill_roots": [
        {"path": "~/.agents/skills", "state": "active", "kind": "first_party"},
        {"path": "~/.claude/skills", "state": "active", "kind": "first_party"},
        {"path": "~/.agents/parked-skills", "state": "parked", "kind": "first_party"},
    ],
    "third_party_dirs": ["synced"],
    "project_skill_days": 60,
    "usage_only_roots": [],  # transcript roots read only for skill names and dates: never parsed into cycles, labelled or sent to a model
    "agent_roots": ["~/.claude/agents"],
    # ingest
    "quiescence_s": 600,
    "new_file_max_age_days": 14,
    "retry_window": 5,
    "error_loop_min": 3,
    "repeat_read_min": 3,
    "long_cycle_pct": 90,
    "long_cycle_days": 60,
    "long_cycle_min_n": 10,
    "class_budgets": None,
    "fill_floor": 0.95,
    "fill_min_rows": 200,
    "unknown_type_frac": 0.2,
    # gates
    "pattern_codes": ["RETRY_SAME", "ERROR_LOOP", "REPEAT_READ", "OVER_ORCH", "COMPACT_HIT", "HUMAN_CORRECTION"],
    "update_codes": ["SKILL_MISS", "SKILL_MISFIRE", "SKILL_UNUSED_LOAD"],
    "window_days": 60,
    "g1_sessions": 4, "g1_days": 3, "g1_projects": 2,
    "watch_sessions": 3, "watch_max": 3,
    "rate_floor": 0.02,
    # where a skill name counts as "referenced" (whole-token match). "@active-skills" expands from the registry to every active
    # skill's own SKILL.md (a skill never counts its own file); the other globs are plain files.
    "reference_roots": [{"glob": "~/.claude/agents/*.md", "label": "agent"}, {"glob": "~/.agents/evals/*.py", "label": "eval"},
                        {"glob": "~/.agents/evals/fuzz/*.json", "label": "eval"}, {"glob": "@active-skills", "label": "skill"}],
    "retire_days": 30, "retire_min_cycles": 34,
    "max_open": 3, "max_open_pattern": 1, "pattern_gap_days": 14,
    "reject_days": 90, "snooze_days": 7, "ask_cooldown_h": 20, "accepted_nag_h": 24,
    "verify_days": 30, "verify_cycles": 100, "verify_min_cycles": 30,
    "max_run_s": 900,
    # model-layer time box (llm.time_left): the labeller may use at most llm_share_pct of max_run_s measured from the start of the run, both layers stop
    # starting calls llm_reserve_s before max_run_s (capped at 40% of max_run_s so a short max_run_s still leaves the model layer a share), a call is
    # never started when less than llm_min_call_s (capped at 10% of max_run_s) is left, and a call in flight gets min(240, time left) as its timeout.
    "llm_reserve_s": 120, "llm_share_pct": 60, "llm_min_call_s": 20,
    "label_stall_runs": 5,  # HEALTH item when the unlabelled backlog has not shrunk for this many consecutive runs that were allowed to call the model
    "free_text_max": 300, "draft_change_max_chars": 2000, "draft_change_max_lines": 25,
    "ingest_fail_persist": 2,
    "papercut_reports": 3, "papercut_sessions": 2, "papercut_days": 30,
    "no_applied_pause_days": 90,
    "skill_cap": None, "desc_bytes_cap": None, "desc_bytes_margin_pct": 3,
    # labeller / drafter
    "label_model": "haiku", "label_model2": "sonnet", "draft_model": "sonnet",
    "label_sample_pct": 15, "second_pass_neg_pct": 20, "label_seed": "auditor-1",
    "label_max_age_days": 30,
    "labeller_usd_per_day": 0.50, "drafter_usd_per_call": 0.50, "drafter_calls_per_night": 1,
    "call_budget_usd": 0.10,
    "kappa_min": 0.6, "kappa_min_n": 30,
    "card_max_chars": 900,
    # level 3 loop policy (POLICY_KEYS): settable only by a person at the CLI, never by an executor run (AUDITOR_EXECUTOR=1).
    # autonomy starts at "propose": a fresh install never applies a change on its own; a person turns on "fence" with `auditor.py config autonomy fence`.
    "autonomy": "propose", "auto_max_in_flight": 1, "auto_max_applies_per_week": 2, "loop_usd_per_week": 25, "experiment_usd_max": 8,
    # north-star metric (R1): below the minimum sample no rate is printed; bootstrap over sessions, fixed seed
    "metrics_min_sessions": 10, "metrics_min_turns": 100, "metrics_boot": 1000, "metrics_seed": "metrics-1",
    # ledger purposes (prefix match) whose spend counts against loop_usd_per_week in the digest
    "loop_purposes": ["loop", "experiment", "mine", "executor"],
}

POLICY_KEYS = ("autonomy", "auto_max_in_flight", "auto_max_applies_per_week", "loop_usd_per_week", "experiment_usd_max")
AUTONOMY = ("propose", "fence")


class PolicyRefused(ValueError):
    """A policy key was written where a person is not at the keyboard (AUDITOR_EXECUTOR=1) or with an invalid value."""


def executor_run():
    return os.environ.get("AUDITOR_EXECUTOR") == "1"


POLICY_CEILING = 1_000_000  # every numeric policy key is finite, non-negative and below this; anything else reads as the key's default


def _policy_ok(key, value):
    if key == "autonomy":
        return value in AUTONOMY
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and 0 <= value < POLICY_CEILING


def expand(p):
    return Path(os.path.expanduser(str(p)))


def utcnow():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def iso(t):
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_ts(s):
    """ISO-8601 string -> aware datetime, or None."""
    try:
        t = dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)
    except (ValueError, TypeError):
        return None


class Ctx:
    """Data dir + config + clock. Tests build one on a temp dir with a fixed `now`.
    Policy keys (POLICY_KEYS) are always read from the file on disk under a lock, never from the in-memory copy. A config that cannot be read
    reads as autonomy `propose` and is never rewritten."""

    def __init__(self, data=None, now=None, cfg=None):
        self.data = Path(data or os.environ.get("AUDITOR_DATA") or CODE / "data")
        self.data.mkdir(parents=True, exist_ok=True)
        self.now = now or utcnow()
        self.unreadable = False
        self.cfg = self._load(cfg)
        self.notify = None  # injectable (tests)
        self.budget = None  # injectable (tests)

    def p(self, name):
        return self.data / name

    @contextlib.contextmanager
    def cfg_lock(self, shared=False):
        """Advisory lock on data/.config.lock: a policy read never sees a half-done read-modify-write of the config."""
        fd = os.open(self.p(".config.lock"), os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def _disk(self):
        """The config file as a dict, or None when it is missing, unreadable or not an object."""
        try:
            d = json.loads(self.p("config.json").read_text())
        except (OSError, ValueError):
            return None
        return d if isinstance(d, dict) else None

    def _load(self, override):
        cfg = dict(DEFAULTS)
        f = self.p("config.json")
        with self.cfg_lock():
            if f.exists():
                d = self._disk()
                if d is None:
                    self.unreadable = True
                else:
                    cfg.update(d)
            if override:
                cfg.update(override)
            bad = [k for k in POLICY_KEYS if not _policy_ok(k, cfg.get(k))]
            for k in bad:  # an invalid policy value reads as the safe one and the file is left as the person wrote it
                cfg[k] = "propose" if k == "autonomy" else DEFAULTS[k]
            if self.unreadable or bad:  # never rewrite what we could not read (or could not accept): it may hold a person's setting
                if self.unreadable:
                    cfg["autonomy"] = "propose"
                cfg.setdefault("hash_salt", secrets.token_hex(8))
                return cfg
            had_salt = bool(cfg.get("hash_salt"))
            if not had_salt:
                cfg["hash_salt"] = secrets.token_hex(8)
            if not had_salt or not f.exists() or (override and any(cfg[k] != (self._disk() or {}).get(k, DEFAULTS[k]) for k in POLICY_KEYS)):
                if executor_run() and f.exists():  # an executor run never writes a policy value through the constructor
                    return cfg
                write_json(f, cfg, kind=None)
        return cfg

    def save_cfg(self):
        """Write the in-memory config. Under AUDITOR_EXECUTOR=1 only a narrowing of `autonomy` to propose may differ from the file. An
        unreadable config is left alone (returns False)."""
        if self.unreadable:
            return False
        with self.cfg_lock():
            disk = self._disk()
            if disk is None:
                return False
            if executor_run():
                for k in set(self.cfg) | set(disk):
                    if k in ("hash_salt",) and k not in disk:
                        continue
                    if self.cfg.get(k, DEFAULTS.get(k)) != disk.get(k, DEFAULTS.get(k)) and not (k == "autonomy" and self.cfg.get(k) == "propose"):
                        raise PolicyRefused(f"{k}: refused under AUDITOR_EXECUTOR=1 (only a person at the CLI changes the configuration)")
                disk["autonomy"] = self.cfg.get("autonomy", disk.get("autonomy", "propose"))
                write_json(self.p("config.json"), disk, kind=None)
                return True
            write_json(self.p("config.json"), self.cfg, kind=None)
        return True

    def set_cfg(self, key, value):
        """Config writer. A policy key is validated. Under AUDITOR_EXECUTOR=1 every key is refused except narrowing `autonomy` to `propose`:
        the one key is written onto the file as a person left it, never other values held in memory."""
        if key in POLICY_KEYS and not _policy_ok(key, value):
            raise PolicyRefused(f"{key}: invalid value")
        if executor_run() and not (key == "autonomy" and value == "propose"):
            raise PolicyRefused(f"{key}: refused under AUDITOR_EXECUTOR=1 (only a person at the CLI changes the configuration)")
        with self.cfg_lock():
            disk = self._disk()
            if executor_run():
                if disk is None:
                    self.cfg[key] = value
                    return
                disk[key] = value
                self.cfg[key] = value
                write_json(self.p("config.json"), disk, kind=None)
                return
            self.cfg[key] = value
            if self.unreadable:  # a person is repairing it: write what is in memory (defaults plus this key)
                self.unreadable = False
            write_json(self.p("config.json"), self.cfg, kind=None)

    def policy(self):
        """Policy keys as they are on disk now, sanitised: an unreadable file or an invalid value reads as the safe one (autonomy -> propose,
        numbers -> default). Re-reads the file on every call."""
        with self.cfg_lock(shared=True):
            d = self._disk()
        out = {}
        for k in POLICY_KEYS:
            v = DEFAULTS[k] if d is not None and k not in d else (d or {}).get(k)
            safe = "propose" if k == "autonomy" else DEFAULTS[k]
            out[k] = v if d is not None and _policy_ok(k, v) else safe
        if d is not None:
            for k in POLICY_KEYS:
                self.cfg[k] = out[k]
        return out

    def hash(self, s, n=12):
        return hashlib.sha256((self.cfg["hash_salt"] + "\0" + str(s)).encode()).hexdigest()[:n]


def sha(s, n=12):
    return hashlib.sha256(s if isinstance(s, bytes) else str(s).encode()).hexdigest()[:n]


EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+")


def dirty(s):
    """True when free text carries an email address or a credential pattern (such text is rejected, never stored)."""
    if not isinstance(s, str):
        return False
    # a bare long hex run is too generic to reject on (the redactor still masks it); every other credential pattern rejects
    return bool(EMAIL.search(s) or [h for h in guard.umlib.find_creds(s) if h != "long-hex"])


def clean_text(s, cap=300):
    """Free text from a model or the owner: redacted with the shared decide.py redactor, emails masked, one line, capped."""
    if s is None:
        return None
    s = str(s)
    try:
        import decide
        s = decide._redact(s)
    except Exception:
        s = guard.umlib.redact(s)
    s = EMAIL.sub("[email]", s)
    s = " ".join(s.split())
    return s[:cap]


def oneline(s, cap=None):
    """Display text: control, format and line-separator characters become spaces, runs of space collapse, optional cap. Never carries a newline."""
    s = "".join(" " if (unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") or ch in "\x85") else ch for ch in str(s))
    s = " ".join(s.split())
    return s[:cap] if cap else s


_TOKEN = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")


def safe_name(name):
    """A name from model output or disk is data, never a reason to abort. A clean token passes through unchanged; anything else
    (spaces, newlines, symbols, over 64 chars, a credential-like string, non-text) becomes <slug up to 40>-<6 hex of its hash>.
    The same input always gives the same token, so transcripts and the registry still match. Reversible only through the registry
    entry on disk (which carries the realpath); no raw text is stored."""
    if not isinstance(name, str):
        return "unknown-" + sha(repr(name), 6)
    if _TOKEN.match(name) and not guard.umlib.find_creds(name):
        return name
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-") or "name"
    if guard.umlib.find_creds(slug) or "@" in name:
        slug = "name"
    return f"{slug}-{sha(name, 6)}"


# ---- io ----------------------------------------------------------------------------------------------------
BAD_LINES = {}  # path -> count of unparseable lines seen by the latest read_jsonl of that file (surfaced in health)


def read_jsonl(path):
    p = Path(path)
    out = []
    if not p.exists():
        return out
    bad = 0
    with open(p, errors="replace") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    bad += 1  # a torn row never blocks the journal, but it is counted
    BAD_LINES[p.name] = bad
    return out


def _ensure_newline(fd, path):
    """A crash can leave the last row without its newline; the next append would then be glued to it. Add the missing newline."""
    size = os.fstat(fd).st_size
    if not size:
        return False
    with open(path, "rb") as f:
        f.seek(size - 1)
        last = f.read(1)
    if last != b"\n":
        os.write(fd, b"\n")
        return True
    return False


def append_rows(ctx, journal, rows):
    """Guarded append: every row is checked first (nothing is written when one is refused); one write per row."""
    rows = list(rows)
    for r in rows:
        guard.check(journal, r)
    if not rows:
        return 0
    path = ctx.p(f"{journal}.jsonl")
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        _ensure_newline(fd, path)
        for r in rows:
            os.write(fd, (json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n").encode())
    finally:
        os.close(fd)
    return len(rows)


def write_json(path, obj, kind=None):
    """Atomic: temp file + rename. `kind` names a guard schema (None = unchecked config/state files)."""
    if kind:
        guard.check(kind, obj)
    p = Path(path)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=False) + "\n")
    os.replace(tmp, p)


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def write_text(path, text):
    p = Path(path)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(text)
    os.replace(tmp, p)


# ---- statistics --------------------------------------------------------------------------------------------
def wilson(k, n, z=1.96):
    """(rate, lower, upper) Wilson score interval, 95% by default."""
    if n <= 0:
        return 0.0, 0.0, 1.0
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return p, max(0.0, (c - h) / d), min(1.0, (c + h) / d)


def pct(x):
    return f"{100 * x:.1f}"


def kappa(a, b):
    """Cohen's kappa of two equal-length boolean lists; None when undefined (no variation expected)."""
    n = len(a)
    if n == 0:
        return None
    po = sum(x == y for x, y in zip(a, b)) / n
    pa, pb = sum(a) / n, sum(b) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    return None if pe >= 1 else (po - pe) / (1 - pe)


def percentile(xs, q):
    xs = sorted(xs)
    if not xs:
        return None
    i = (len(xs) - 1) * q / 100
    lo, hi = int(math.floor(i)), int(math.ceil(i))
    return xs[lo] + (xs[hi] - xs[lo]) * (i - lo)


class RunLock:
    """Non-blocking advisory lock on data/.run.lock: two overlapping `run`s (nightly + manual) never interleave writes."""

    def __init__(self, ctx):
        self.path = ctx.p(".run.lock")
        self.f = None

    def __enter__(self):
        import fcntl
        self.f = open(self.path, "w")
        try:
            fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.f.close()
            self.f = None
        return self.f is not None

    def __exit__(self, *exc):
        if self.f:
            self.f.close()


def log(msg):
    print(msg, file=sys.stderr)
