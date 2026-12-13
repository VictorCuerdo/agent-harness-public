"""The frozen judge: where the critical set and the holdout seed come from. Python 3 stdlib only.

By default both live in this repo (`evals/critical.json`, `evals/holdout.seed`): source "internal". A person can move them to a
separate private repo that only they change (branch protection, they merge) and pin it in harness.yaml:

    judge:
      dir: ~/harness-judge         # a git checkout holding critical.json and holdout.seed
      commit: "<full sha>"         # the judge commit the person approved
      required: true               # an experiment is rejected while no external judge is configured

The installer writes that block into ~/.agents/harness.json (core/hcfg.py reads it). The judge is then source "external" and is
used only when the checkout is exactly at the pinned commit with no local edits; anything else raises JudgeError (fail closed),
so a loop that edited the judge, or a checkout that drifted, stops the eval instead of grading against a different judge.

Residual: a process that can write ~/.agents/harness.json or the judge checkout can change what is pinned. The loop's own children
run sandboxed and the fence keeps them out of both; the pin protects against drift and silent edits, not against the owner's account.
"""
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "core"))
import hcfg  # noqa: E402

INTERNAL_CRITICAL = HERE / "critical.json"
INTERNAL_SEED = HERE / "holdout.seed"
_CACHE = {}


class JudgeError(RuntimeError):
    """The external judge is configured but unusable: missing, not at the pinned commit, or edited locally."""


def config(cfg=None):
    """The `judge` block of harness.json (or of `cfg`, a dict shaped like harness.json), or None when no external judge is set."""
    j = (hcfg.load() if cfg is None else cfg).get("judge") or {}
    return j if isinstance(j, dict) and j.get("dir") else None


def required(cfg=None):
    j = (hcfg.load() if cfg is None else cfg).get("judge") or {}
    return bool(isinstance(j, dict) and j.get("required"))


def _git(d, *args):
    r = subprocess.run(["git", "-C", str(d), *args], capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        raise JudgeError(f"judge {d}: git {' '.join(args)} failed: {(r.stderr or r.stdout).strip()[:200]}")
    return r.stdout.strip()


def resolve(cfg=None):
    """-> {"source": "internal"|"external", "dir", "commit", "required"}. Raises JudgeError when an external judge is set but unusable."""
    j = config(cfg)
    req = required(cfg)
    if not j:
        return {"source": "internal", "dir": str(HERE), "commit": None, "required": req}
    d = hcfg._expand(j["dir"])
    pin = str(j.get("commit") or "").strip().lower()
    key = (str(d), pin)
    if key in _CACHE:
        return dict(_CACHE[key], required=req)
    if len(pin) != 40 or any(ch not in "0123456789abcdef" for ch in pin):
        raise JudgeError(f"judge {d}: `commit` must be the full 40-character sha the person approved, got {pin[:12]!r}")
    if not d.is_dir():
        raise JudgeError(f"judge {d}: directory not found")
    head = _git(d, "rev-parse", "HEAD").lower()
    if head != pin:
        raise JudgeError(f"judge {d}: checkout is at {head[:12]}, the pinned commit is {pin[:12]}; only a person moves the pin")
    dirty = _git(d, "status", "--porcelain", "--untracked-files=all")
    if dirty:
        raise JudgeError(f"judge {d}: the checkout has local changes ({len(dirty.splitlines())} path(s)); the judge is read only")
    for name in ("critical.json", "holdout.seed"):
        if not (d / name).is_file():
            raise JudgeError(f"judge {d}: {name} is missing at the pinned commit")
    _CACHE[key] = {"source": "external", "dir": str(d), "commit": pin}
    return dict(_CACHE[key], required=req)


def critical_path(cfg=None):
    r = resolve(cfg)
    return Path(r["dir"]) / "critical.json" if r["source"] == "external" else INTERNAL_CRITICAL


def seed_path(cfg=None):
    r = resolve(cfg)
    return Path(r["dir"]) / "holdout.seed" if r["source"] == "external" else INTERNAL_SEED


def describe(cfg=None):
    """One dict for results and digests: which judge graded this run."""
    return resolve(cfg)


if __name__ == "__main__":  # `python3 evals/judge.py`: prints which judge is in force, exit 1 when it is unusable
    try:
        print(json.dumps(describe()))
    except JudgeError as e:
        print(f"judge unusable: {e}", file=sys.stderr)
        sys.exit(1)
