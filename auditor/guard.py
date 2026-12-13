"""Write guard: a row may only carry schema fields, short token-like strings and no credential pattern.
Refuses (raises Refused) instead of sanitizing: a refused row is a bug in the producer, never silently dropped.
Credential patterns are the ones of ops/secrets_scan.py (umlib.CRED), loaded at import."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path.home() / ".agents" / "user-model" / "bin"))
import umlib  # noqa: E402


class Refused(ValueError):
    pass


_EV = {"session", "agent", "from", "to"}
SCHEMAS = {
    "cycles": {"schema_version", "cycle_id", "session", "rev", "project_hash", "project_label", "ts_start", "ts_end", "wall_s",
               "active_s", "human_wait_s", "turns", "model_calls", "tool_calls", "errors", "api_errors", "retries", "denials",
               "spawns", "subagents", "subagent_detail", "tokens", "usd_est", "compactions", "interruptions", "corrections",
               "skills_used", "models", "cc_version", "segmentation_rule", "class", "evidence", "skill_tokens"},
    "observations": {"schema_version", "obs_id", "cycle_id", "session", "rev", "ts", "project_hash", "code", "fingerprint",
                     "avoidable", "source", "judge", "labeller", "shadow", "n", "span_s", "tokens_est", "evidence", "skill",
                     "novel_hash", "kind", "target", "fp"},  # kind/target/fp: PAPERCUT rows only (tokens, never the report text)
    "llm_runs": {"schema_version", "ts", "cycle_id", "rev", "judge", "model", "prompt_version", "codes", "usd", "status"},
    "registry_events": {"schema_version", "ts", "event", "entity", "key", "name", "kind", "state", "hash", "old_hash", "old_name",
                        "desc_chars"},
    "decisions": {"schema_version", "ts", "proposal", "decision", "by", "note", "state_after"},
    "registry": {"schema_version", "generated", "skills", "agents"},
    "proposal": {"schema_version", "id", "kind", "target", "code", "fingerprint", "state", "created", "updated", "rec", "numbers",
                 "evidence", "metric", "draft", "needs_draft", "asked_ts", "snooze_until", "decided_ts", "applied_ts",
                 "baseline", "verification", "history", "skills", "note", "route", "fence", "experiment", "applied_fence"},
    "versions": {"schema_version", "ts", "account", "version", "hver"},
    "hypotheses": {"schema_version", "ts", "proposal", "state", "fingerprint", "candidate", "target_file", "rung", "reason", "numbers",
                   "evidence_count"},
}
# fields whose subtree is free text: still secret-scanned and length-capped, but exempt from the short-token rule
FREE = {"decisions": {"note"}, "registry": {"realpath"}, "proposal": {"draft", "note", "history", "realpath", "metric", "text", "reason", "fence", "experiment"},
        "hypotheses": {"reason", "target_file"}}
_KEY = re.compile(r"^[A-Za-z0-9_.:@/~\-]{1,200}$")
_SHA = re.compile(r"^[0-9a-f]{64}$")
DIGEST_KEYS = {"diff_sha256", "reverse_sha256", "before", "after"}  # a sha256 of a diff or a file is a digest, not a credential
FREE_MAX = 6000


def _scan(path, s):
    hits = umlib.find_creds(s)
    if hits:
        raise Refused(f"{path}: credential pattern {hits}")


def _digest_ok(v):
    """A 64-hex digest, or a {path: digest} map of them."""
    if isinstance(v, str):
        return bool(_SHA.match(v))
    return isinstance(v, dict) and all(isinstance(k, str) and _KEY.match(k) and isinstance(x, str) and _SHA.match(x) for k, x in v.items())


def _walk(path, v, free):
    if isinstance(v, str):
        _scan(path, v)
        if free:
            if len(v) > FREE_MAX:
                raise Refused(f"{path}: free text over {FREE_MAX} chars")
        elif len(v) > 160 or "\n" in v or sum(c.isspace() for c in v) > 2:
            raise Refused(f"{path}: string is not a short token (len {len(v)})")
    elif isinstance(v, dict):
        for k, x in v.items():
            if not isinstance(k, str) or not _KEY.match(k):
                raise Refused(f"{path}: key is not a token")
            _scan(path, k)
            if k in DIGEST_KEYS and _digest_ok(x):
                continue
            _walk(f"{path}.{k}", x, free or k in _ALLFREE)
    elif isinstance(v, (list, tuple)):
        for i, x in enumerate(v):
            _walk(f"{path}[{i}]", x, free)
    elif v is not None and not isinstance(v, (bool, int, float)):
        raise Refused(f"{path}: type {type(v).__name__} not allowed")


_ALLFREE = {k for s in FREE.values() for k in s}


def check(kind, row):
    """Raise Refused unless `row` is a dict of schema fields with clean values. kind=None skips (config/state files)."""
    if kind is None:
        return
    if kind not in SCHEMAS:
        raise Refused(f"unknown journal {kind}")
    if not isinstance(row, dict):
        raise Refused("row is not an object")
    extra = set(row) - SCHEMAS[kind]
    if extra:
        raise Refused(f"{kind}: field(s) outside the schema: {sorted(extra)}")
    for k, v in row.items():
        _walk(f"{kind}.{k}", v, k in FREE.get(kind, ()))
