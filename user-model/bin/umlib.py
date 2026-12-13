"""Shared helpers for the user-model tools. Python 3 stdlib only. No personal data lives in this file."""
import datetime as dt
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "core"))
import hcfg  # noqa: E402  (account config dirs come from harness.json)

HOME = hcfg.home()
CODE = Path(__file__).resolve().parents[1]  # <harness home>/user-model: code and schemas, never data
CONFIG = hcfg.account_dirs()
# Data lives in each account's config dir (its CLAUDE.md imports <dir>/user-model/card.md), never in the repo.
DATA = {
    "personal": Path(os.environ.get("UM_DATA_PERSONAL", CONFIG["personal"] / "user-model")),
    "corporate": Path(os.environ.get("UM_DATA_CORPORATE", CONFIG["corporate"] / "user-model")),
}
SPEND = hcfg.data_home() / "user-model-spend.jsonl"  # ledger of numbers only (usd per call), no content
ACCOUNTS = ("personal", "corporate")

# ---- credentials -----------------------------------------------------------------------------
CRED = [
    ("anthropic-key", r"sk-ant-[A-Za-z0-9_\-]{20,}"),
    ("openai-style-key", r"\bsk-[A-Za-z0-9]{32,}"),
    ("github-token", r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}"),
    ("gitlab-token", r"\bglpat-[A-Za-z0-9_\-]{20,}"),
    ("slack-token", r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"),
    ("aws-access-key", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ("google-api-key", r"\bAIza[0-9A-Za-z_\-]{35}"),
    ("jwt", r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"),
    ("private-key-block", r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    ("bearer-token", r"(?i)\bbearer\s+[A-Za-z0-9._~+/=\-]{20,}"),
    ("key-assignment", r"(?i)\b(?:api[_\-]?key|secret|token|passwd|password|authorization|client[_\-]?secret)[\"']?\s*[:=]\s*[\"']?"
                       r"(?=[A-Za-z0-9_\-./+=]*\d)(?=[A-Za-z0-9_\-./+=]*[A-Za-z])[A-Za-z0-9_\-./+=]{16,}"),
    ("long-hex", r"\b[0-9a-fA-F]{64,}\b"),
    # kept in sync with ops/export_harness.py (2026-11-22: this list gates text sent to external classifiers)
    ("password-in-url", r"(?i)\b[a-z][a-z0-9+.\-]*://[^/\s:@'\"]+:[^/\s@'\"${<][^/\s@'\"]{2,}@[^/\s'\"]+"),
]
CRED_RE = [(n, re.compile(p)) for n, p in CRED]


def find_creds(text):
    """Names of credential patterns present in text (never the values)."""
    return sorted({n for n, r in CRED_RE if r.search(text)})


def redact(text):
    for n, r in CRED_RE:
        text = r.sub(f"[REDACTED:{n}]", text)
    return text


# ---- accounts ----------------------------------------------------------------------------------
def enc(path):
    """Claude Code project-dir encoding of a path."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


_ACC = None


def accounts_cfg():
    """Project-path -> account map. Order: $UM_ACCOUNTS, <harness home>/user-model/accounts.json (rendered at install),
    accounts.example.json (empty map: everything personal)."""
    global _ACC
    if _ACC is None:
        for p in (os.environ.get("UM_ACCOUNTS"), hcfg.harness_home() / "user-model" / "accounts.json", CODE / "accounts.example.json"):
            if p and Path(p).is_file():
                _ACC = json.loads(Path(p).read_text())
                break
    return _ACC


def classify(dirname):
    """Project dir name -> 'personal' | 'corporate' | None (ignored scratch/eval dir)."""
    a = accounts_cfg()
    if any(dirname.startswith(p) for p in a["ignore_dir_prefixes"]):
        return None
    best, best_len = None, -1
    for path, acct in a["projects"].items():
        e = enc(path)
        if (dirname == e or dirname.startswith(e + "-")) and len(e) > best_len:
            best, best_len = acct, len(e)
    home = a.get("home") or str(HOME)
    home_len = len(enc(home))
    if best is not None and best_len > home_len:
        return best
    rest = dirname[home_len:] if dirname.startswith(enc(home)) else dirname
    if a.get("corporate_patterns") and re.search("|".join(a["corporate_patterns"]), rest, re.I):
        return "corporate"
    return best or a["default"]


def project_path(dirname):
    """Best-effort real path for an encoded project dir (known projects only), else the encoded name."""
    best, best_len = None, -1
    for path in accounts_cfg()["projects"]:
        e = enc(path)
        if dirname == e and len(e) > best_len:
            best, best_len = path, len(e)
    return best or dirname


def project_dirs():
    """Yield (config_account, dirpath, dirname, classified_account) for every non-ignored project dir."""
    for cfg_acct, cdir in CONFIG.items():
        base = cdir / "projects"
        if not base.is_dir():
            continue
        for d in sorted(base.iterdir()):
            if d.is_dir():
                c = classify(d.name)
                if c:  # anything under the corporate config dir belongs to the corporate account, whatever its path says
                    yield cfg_acct, d, d.name, "corporate" if cfg_acct == "corporate" else c


# ---- io -----------------------------------------------------------------------------------------
def read_jsonl(path):
    p = Path(path)
    if not p.exists():
        return []
    out = []
    for line in p.read_text(errors="replace").splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return out


def jsonl_text(rows):
    return "".join(json.dumps(r, ensure_ascii=False, sort_keys=False) + "\n" for r in rows)


def write_if_changed(path, text):
    """Rewrite only when content differs (keeps the cached prompt prefix and git history stable)."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists() and p.read_text() == text:
        return False
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(text)
    tmp.replace(p)
    return True


def append_jsonl(path, rows):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def today():
    return dt.date.today().isoformat()


def wilson(f, a, z=1.0):
    """Wilson lower bound of f/(f+a). z=1.0 so that 3 supporting observations can reach 0.7 (see BUILD_LOG)."""
    n = f + a
    if n == 0:
        return 0.0
    p = f / n
    return round(max(0.0, (p + z * z / (2 * n) - z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / (1 + z * z / n)), 2)


# ---- claude + spend --------------------------------------------------------------------------
def spend_total():
    return round(sum(r.get("usd", 0) for r in read_jsonl(SPEND)), 4)


def claude_json(prompt, model, acct, budget=0.5, system="You output only the requested JSON.", timeout=300):
    """One headless call through the owning account's config dir. Returns (text, usd, error)."""
    env = os.environ.copy()
    env.pop("CLAUDE_CONFIG_DIR", None)
    if acct == "corporate":
        env["CLAUDE_CONFIG_DIR"] = str(CONFIG["corporate"])
    cmd = ["claude", "-p", prompt, "--model", model, "--output-format", "json", "--no-session-persistence",
           "--max-budget-usd", str(budget), "--tools", "", "--disable-slash-commands", "--strict-mcp-config",
           "--setting-sources", "", "--system-prompt", system]
    try:
        with tempfile.TemporaryDirectory(prefix="um-") as wd:
            p = subprocess.run(cmd, cwd=wd, env=env, capture_output=True, text=True, timeout=timeout,
                               stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return "", 0.0, "timeout"
    try:
        d = json.loads(p.stdout)
    except json.JSONDecodeError:
        return "", 0.0, "bad output: " + (p.stderr or p.stdout)[-200:]
    usd = float(d.get("total_cost_usd") or 0)
    append_jsonl(SPEND, [{"ts": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "model": model,
                          "acct": acct, "usd": round(usd, 5)}])
    if d.get("is_error"):
        return "", usd, "claude error: " + str(d.get("result"))[:200]
    return d.get("result") or "", usd, None


def git_commit(d, msg):
    """Commit pending changes in a data dir (local repo, no remote). Returns True if a commit was made."""
    def g(*a):
        return subprocess.run(["git", "-C", str(d), *a], capture_output=True, text=True)
    if not (Path(d) / ".git").exists():
        return False
    g("add", "-A")
    if g("diff", "--cached", "--quiet").returncode == 0:
        return False
    return g("-c", "user.name=user-model", "-c", "user.email=user-model@localhost", "commit", "-q", "-m", msg).returncode == 0
