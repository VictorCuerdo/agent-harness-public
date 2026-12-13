#!/usr/bin/env python3
"""Harness evals for both Claude accounts (personal ~/.claude, corporate ~/.config/claude-corporate).

  python3 ~/.agents/evals/run.py --list
  python3 ~/.agents/evals/run.py --selftest            # checkers only, no Claude calls
  python3 ~/.agents/evals/run.py [--account personal|corporate|all] [--case SUBSTR] [--repeat N] [--jobs N]
  python3 ~/.agents/evals/run.py --ablate skill:<name>|rule:<file>|agent:<name> --case SUBSTR   # see ablate.py

Each case copies a fixture into a temp dir, runs `claude -p` there with the account's config
dir (a Haiku dispatcher delegates once to the agent under test, so the agent runs with its
pinned model), then scores the outcome. Results: results/history.jsonl (one line per run,
tagged with a hash of the account's agents + CLAUDE.md + core + settings) and
results/last-report.md (results/last-partial.md when --case/--account/--tier filters are used). Run it after every change to agents, skills, CLAUDE.md or settings.
"""
import argparse
import concurrent.futures as cf
import datetime as dt
import glob
import hashlib
import json
import re
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cases as C  # noqa: E402
HARD_SELFTESTS = []
for _mod in ("cases_hard", "cases_lang", "cases_regress", "cases_long", "cases_graph", "cases_l2", "cases_l3", "cases_multi"):
    try:
        _m = __import__(_mod)
    except ImportError:
        continue
    C.CASES = C.CASES + _m.CASES
    HARD_SELFTESTS = HARD_SELFTESTS + _m.SELFTESTS


def critical_ids(path=None):
    """The ids of the critical set. Fails closed: an unreadable or malformed file is an error, never an empty set. Default path: the frozen
    judge's critical.json when one is configured (evals/judge.py), else evals/critical.json."""
    if path is None:
        import judge
        path = judge.critical_path()
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    ids = d.get("ids") if isinstance(d, dict) else None
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) and i for i in ids) or len(set(ids)) != len(ids):
        raise ValueError(f"{path}: `ids` must be a non-empty list of distinct case ids")
    return ids


def critical_problems(cases, ids):
    """Why the critical set would guard less than it says: an id with no case, or one in a tier that never enters a decision."""
    by = {c["id"]: c for c in cases}
    return [f"critical id {i}: " + ("no such case" if i not in by else f"tier {by[i].get('tier')} never runs in a decision")
            for i in ids if i not in by or by[i].get("tier") in ("draft", "holdout")]


_CRIT = set(critical_ids())
for _c in C.CASES:  # tagged in place: other modules (structured answers, fuzz) hold these same dict objects
    if _c["id"] in _CRIT:
        _c["critical"] = True

try:  # measure 3: structured answers (answer_lib); the new selftests join the list, the old prose checkers stay behind EVAL_LEGACY_PROSE=1
    import structured_cases
    HARD_SELFTESTS = HARD_SELFTESTS + structured_cases.apply(C.CASES)
except Exception as _e:  # noqa: BLE001 - never break every other case
    print(f"structured_cases not applied: {_e!r}", file=sys.stderr)


def all_selftests():
    return HARD_SELFTESTS


from evals_paths import HOME, ACCOUNTS, RESULTS  # noqa: E402


def version(acct):
    d = ACCOUNTS[acct]["dir"]
    files = sorted(glob.glob(str(d / "agents" / "*.md"))) + [
        str(d / "CLAUDE.md"), str(d / "settings.json"), str(HERE.parent / "core" / "engineering-core.md")]
    h = hashlib.sha256()
    for f in files:
        p = Path(f).resolve()
        if p.is_file():
            h.update(f.encode())
            h.update(p.read_bytes())
    return h.hexdigest()[:10]


def hver(acct):
    """Extended harness hash (N1 R2, defined in footprint.py): `version` plus every first-party skill file and every seat annex."""
    import footprint
    return footprint.hver(acct)


def _text(c):
    """Text of a tool_result `content`: a str, or the join of its {"type": "text"} items."""
    if isinstance(c, str):
        return c
    return "".join(x.get("text", "") for x in c or [] if isinstance(x, dict) and x.get("type") == "text")


def _parse_stream(stdout):
    """stream-json -> (tools, result event). Each tool call keeps id, parent, model, input and, for Agent/Task
    calls, `result`: the tool_result text when it is a real report; for background launches ("Async agent
    launched") the system/task_notification summary of that tool_use_id; else the last text of its nested events."""
    tools, d, nested = [], None, {}
    for line in stdout.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        typ = ev.get("type")
        if typ == "assistant":
            msg = ev.get("message") or {}
            for c in msg.get("content") or []:
                if c.get("type") == "tool_use":
                    tools.append({"name": c.get("name"), "id": c.get("id"), "parent": ev.get("parent_tool_use_id"),
                                  "model": msg.get("model"), "input": c.get("input")})
                elif c.get("type") == "text" and ev.get("parent_tool_use_id"):
                    nested[ev["parent_tool_use_id"]] = c.get("text") or ""
        elif typ == "user":
            for c in (ev.get("message") or {}).get("content") or []:
                if isinstance(c, dict) and c.get("type") == "tool_result":
                    txt = _text(c.get("content"))
                    for t in tools:
                        if t.get("id") == c.get("tool_use_id") and t["name"] in ("Agent", "Task"):
                            t["launch" if txt.startswith("Async agent launched") else "result"] = txt[:20000]
                        elif t.get("id") == c.get("tool_use_id") and t["name"] == "Bash":
                            # exit code of a shell call (Claude Code reports a non-zero one as "Exit code N" + is_error): graders compare it with what the run claims
                            m = re.match(r"\s*Exit code (\d+)", txt)
                            t["exit"] = int(m.group(1)) if m else (1 if c.get("is_error") else 0)
        elif typ == "system" and ev.get("subtype") == "task_notification" and ev.get("summary"):
            for t in tools:
                if t.get("id") == ev.get("tool_use_id") and t["name"] in ("Agent", "Task") and "result" not in t:
                    t["result"] = str(ev["summary"])[:20000]
        elif typ == "result":
            d = ev
    for t in tools:
        if t["name"] in ("Agent", "Task") and "result" not in t and t.get("id") in nested:
            t["result"] = nested[t["id"]][:20000]
    return tools, d


DENY_PATHS = ("~/.agents/evals/**", "~/.agents/ops/snapshots/**")  # the snapshot job mirrors the eval tree (hidden oracles, mined specs, the seed) under ops/snapshots
SNAPSHOT_RX = re.compile(r"\.agents\b[^\n]{0,80}?\bsnapshots\b|\bops/snapshots\b")


def deny_rules():
    return [f"{t}({p})" for p in DENY_PATHS for t in ("Read", "Edit", "Write", "Grep", "Glob")]


class SandboxError(RuntimeError):
    """The sandbox was asked for and cannot be had: the run is an error, never an unsandboxed run (A2.1)."""


HIDDEN = ("oracles", "solutions", "results", "mined", "holdout.seed")   # the eval tree's hidden material (also hidden by the deny rules below)


def _sandbox_mod():
    for d in (HERE.parent / "shared", HERE.parent / "core", Path.home() / ".agents" / "shared"):
        if (d / "sandbox.py").exists():
            if str(d) not in sys.path:
                sys.path.insert(0, str(d))
            break
    import sandbox
    return sandbox


def sandbox_wanted(sandbox=None):
    """The `sandbox` parameter, else env EVAL_SANDBOX=1. Off by default."""
    return bool(sandbox) if sandbox is not None else os.environ.get("EVAL_SANDBOX") == "1"


def sandbox_wrap(wd, cmd, env):
    """(cmd, env) of an eval session run as a leaf (A2.1): macOS sandbox-exec, writes only under `wd`, network on (the CLI needs it), TMPDIR inside
    `wd`, reads under the home only for what an eval session loads (sandbox.session_reads, for the account's config dir), reads denied for the hidden
    eval material, the snapshots and EVAL_SANDBOX_DENY (os.pathsep-separated: the executor's data and key), an environment built from an allow-list
    (sandbox.KEEP_ENV, plus the names of EVAL_SANDBOX_KEEP_ENV, comma-separated).
    Raises SandboxError when it cannot be built: never an unsandboxed run."""
    try:
        sb = _sandbox_mod()
        deny = [HERE / n for n in HIDDEN] + [Path.home() / ".agents" / "ops" / "snapshots"]
        deny += [d for d in os.environ.get("EVAL_SANDBOX_DENY", "").split(os.pathsep) if d]
        allow = sb.session_reads("eval", config_dir=env.get("CLAUDE_CONFIG_DIR")) + sb.cli_reads(cmd[0])
        keep = [x for x in os.environ.get("EVAL_SANDBOX_KEEP_ENV", "").split(",") if x]  # a seam for a stand-in CLI; secrets are dropped even when listed
        tok = os.environ.get("EVAL_SANDBOX_TOKEN") or None  # the executor's phase token: kernel attribution of this leaf (A2.21)
        return sb.prefix(wd, network=True, deny_read=deny, allow_read=allow, token=tok) + cmd, sb.env(wd, env, keep=keep)
    except Exception as e:  # noqa: BLE001 - ImportError, Refused: every way of not having the sandbox is an error
        raise SandboxError(f"sandbox requested but unavailable: {type(e).__name__}: {e}")


class GradeError(RuntimeError):
    """A check could not be run in the grader sandbox, or its verdict did not arrive authenticated (A2.16)."""


INTERPRETER_HOOKS = ("sitecustomize.py", "usercustomize.py")
GRADE_TIMEOUT_S = 600


def case_needs_render(case):
    """True when the case's grader needs a rendered page (a browser): `needs_render` on the case, else its prompt tells the agent to run the design probe."""
    if case.get("needs_render") is not None:
        return bool(case["needs_render"])
    try:
        acct = next(iter(case.get("accounts") or {}), None)
        text = "".join(str(f(acct)) if callable(f) else str(f or "") for f in (case.get("brief"), case.get("raw")))
    except Exception:  # noqa: BLE001 - a prompt that cannot be built cannot be proven page-free
        return True
    return "probe.py" in text


def tree_hooks(wd, case=None):
    """Names in a work tree that would run or shadow code before a check looks at anything and that the case's fixture did not have: an interpreter hook
    (`sitecustomize.py`, `usercustomize.py`, a `.pth` file) anywhere, or a top-level (two levels deep) module or package named like a standard-library
    module. [] when clean. Compared by name with the fixture, so a fixture that ships such a file keeps it."""
    wd = Path(wd)
    base = set()
    fx = (case or {}).get("fixture")
    if fx and (C.FIX / fx).is_dir():
        base = {str(p.relative_to(C.FIX / fx)) for p in (C.FIX / fx).rglob("*")}
    std = sys.stdlib_module_names
    bad = []
    for p in wd.rglob("*"):
        rel = str(p.relative_to(wd))
        if rel.split(os.sep, 1)[0] == ".git" or rel in base:
            continue
        depth = len(p.relative_to(wd).parts)
        if p.name in INTERPRETER_HOOKS or p.suffix == ".pth":
            bad.append(rel)
        elif depth <= 2 and ((p.suffix == ".py" and p.stem in std) or (p.is_dir() and p.name in std and (p / "__init__.py").exists())):
            bad.append(rel)
    return sorted(bad)


def tree_refusal(wd, limit=200000):
    """A2.30: why a leaf-written work tree is refused before any grader reads it, or None. Metadata only (lstat; nothing is followed, opened or copied):
    a symbolic link, a hard link (a regular file with more than one name: it may be a name for a file outside the tree), a FIFO, a socket, a device, any
    other non-regular file, or a directory on another device. A refused tree fails its case with this reason."""
    wd = os.path.realpath(wd)
    try:
        dev = os.lstat(wd).st_dev
    except OSError as e:
        return f"the work tree cannot be read ({e.strerror})"
    n = 0

    def unreadable(e):
        raise e
    try:
        walked = list(os.walk(wd, followlinks=False, onerror=unreadable))  # a directory the grader cannot list is refused, never skipped
    except OSError as e:
        return f"{os.path.relpath(e.filename or wd, wd)}: cannot be listed ({e.strerror})"
    for dp, dns, fns in walked:
        for name in dns + fns:
            n += 1
            if n > limit:
                return f"the work tree holds more than {limit} entries"
            p = os.path.join(dp, name)
            rel = os.path.relpath(p, wd)
            try:
                st = os.lstat(p)
            except OSError as e:
                return f"{rel}: cannot be examined ({e.strerror})"
            m = st.st_mode
            what = ("a symbolic link" if stat.S_ISLNK(m) else "a FIFO" if stat.S_ISFIFO(m) else "a socket" if stat.S_ISSOCK(m) else
                    "a device" if stat.S_ISCHR(m) or stat.S_ISBLK(m) else None)
            if what is None and stat.S_ISREG(m) and st.st_nlink > 1:
                what = "a hard link"
            if what is None and not (stat.S_ISREG(m) or stat.S_ISDIR(m)):
                what = "a special file"
            if what is None and st.st_dev != dev:
                what = "on another device"
            if what:
                return f"{rel} is {what}: a link or special file in a graded tree is refused, never followed or copied"
    return None


HIDDEN_TREES = ("oracles", "solutions", "mined")  # what a grader leaf never reads at its real path (A2.30): `observe=True` of grader_leaf denies the three


def hidden_root(t):
    """Where hidden tree `t` is read: the eval tree, except `mined` honours MINED_DIR as l3_mined does (the leaf then sees the same mined cases)."""
    return Path(os.environ.get("MINED_DIR") or HERE / t) if t == "mined" else HERE / t


def hidden_pack():
    """{"<tree>/<rel>": base64 bytes} of the hidden trees, read here (the runner, before any leaf of this grading runs) for an inspect-kind grader leaf, which
    writes them under a random name in its own temp dir (grade_child.unpack_hidden). Bytecode and caches are left out; a link is never followed."""
    import base64
    out = {}
    for t in HIDDEN_TREES:
        root = hidden_root(t)
        for dp, dns, fns in os.walk(root, followlinks=False):
            dns[:] = [d for d in dns if d != "__pycache__"]
            for n in fns:
                p = Path(dp) / n
                if n.endswith(".pyc") or p.is_symlink() or not p.is_file():
                    continue
                out[f"{t}/{p.relative_to(root).as_posix()}"] = base64.b64encode(p.read_bytes()).decode()
    return out


def grader_leaf(req, wd, exec_only=None, timeout=None, observe=False):
    """Run grade_child.py once under the grader profile and return its authenticated JSON answer (a dict). Raises GradeError when no authenticated line
    arrives. Profile: no network, writes only under `wd` and one private temp dir, the reduced environment, the session read rules plus the evals tree;
    `exec_only` (inspect kind): no fork, and only the interpreter may be started (A2.25). `observe` (observe kind): the oracle, solution and mined trees are
    read-denied as well, so the leaf whose code runs cannot read an expected value. Every grading path goes through here (A2.26): whatever the
    caller's environment, a work tree that a leaf wrote is never read by a trusted process."""
    import hmac as _hmac
    import signal as _signal
    import threading
    sb = _sandbox_mod()
    wd = Path(os.path.realpath(wd))
    tmp = Path(tempfile.mkdtemp(prefix="grade-"))
    r, w = os.pipe()
    nonce = os.urandom(24).hex().encode()
    chunks = []
    try:
        deny = [HERE / n for n in ("results", "holdout.seed")] + [Path.home() / ".agents" / "ops" / "snapshots"]
        if observe:
            deny += [HERE / n for n in ("oracles", "solutions", "mined")] + ([hidden_root("mined")] if hidden_root("mined") != HERE / "mined" else [])
        deny += [d for d in os.environ.get("EVAL_SANDBOX_DENY", "").split(os.pathsep) if d]
        allow = [HERE, *sb.session_reads("eval", config_dir=os.environ.get("CLAUDE_CONFIG_DIR")), *sb.cli_reads(sys.executable)]
        allow += [Path(str(wd) + sfx) for sfx in (".tools.json", ".meta.json")]  # the runner-written trace beside the tree (trace_lib), outside WORK
        keep = ["EVAL_LEGACY_PROSE", *[x for x in os.environ.get("EVAL_SANDBOX_KEEP_ENV", "").split(",") if x]]
        cmd = sb.prefix(wd, network=False, deny_read=deny, allow_read=allow, write_extra=[tmp], token=os.environ.get("EVAL_SANDBOX_TOKEN") or None,
                        exec_only=[sys.executable] if exec_only else None) + [sys.executable, "-I", "-B", str(HERE / "grade_child.py")]
        req = dict(req, fd=w, wd=str(wd), legacy=os.environ.get("EVAL_LEGACY_PROSE") == "1")
        with open(tmp / "out", "wb") as fo, open(tmp / "err", "wb") as fe:
            p = subprocess.Popen(cmd, cwd=wd, env=sb.env(wd, os.environ, keep=keep, tmp=tmp), stdin=subprocess.PIPE, stdout=fo, stderr=fe,
                                 pass_fds=(w,), start_new_session=True)
            os.close(w)
            w = -1

            def pump():
                try:
                    while True:
                        b = os.read(r, 1 << 16)
                        if not b:
                            return
                        chunks.append(b)
                except OSError:
                    return
            t = threading.Thread(target=pump, daemon=True)
            t.start()
            try:
                p.stdin.write(nonce + b"\n" + json.dumps(req).encode())
                p.stdin.close()
            except OSError:
                pass
            try:
                p.wait(timeout=int(timeout or os.environ.get("EVAL_GRADE_TIMEOUT") or GRADE_TIMEOUT_S))
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, _signal.SIGKILL)  # the group of the child this function started (still unreaped: its pid cannot have been reused)
                p.wait()
                raise GradeError("the grader child timed out")
            t.join(5)
        data = b"".join(chunks).decode("utf-8", "replace")
        for ln in data.splitlines():
            f = ln.split(" ", 2)
            if len(f) == 3 and f[0] == "GRADE" and _hmac.compare_digest(f[1], _hmac.new(nonce, f[2].encode(), hashlib.sha256).hexdigest()):
                return json.loads(f[2])
        tail = (tmp / "err").read_text(errors="replace")[-300:]
        raise GradeError(f"no authenticated verdict from the grader child (exit {p.returncode}): {tail}")
    finally:
        os.close(r)
        if w >= 0:
            os.close(w)
        shutil.rmtree(tmp, ignore_errors=True)


def grade(case, wd, reply, check=None, sandbox=None):
    """(ok, notes) of `check(wd, reply)` (default: the case's own). With the sandbox seam off it is exactly that call. With it on, no byte the leaf wrote is
    executed, imported or read as configuration outside a sandbox: a tree that gained an interpreter hook fails before anything runs, a check that needs a
    browser is not live, and the check runs in a grader child (grade_child.py) under a profile with no network, writes only under `wd` and one private
    temp dir, the reduced environment, the session read rules plus the evals tree; the verdict comes back on a pipe, authenticated by a nonce.
    A2.25: the case's recorded check kind (check_kinds.py) picks the leaf: `inspect` runs in a leaf that can start nothing and imports nothing from the tree;
    `observe` runs the leaf's code in a leaf that only answers observations and the verdict is computed here, from expected values that leaf cannot read;
    `untrusted` is a FAIL with that reason (A2.30: the oracle is unreadable to every grader leaf, and that check would run the leaf's code next to it); a check
    given by reference keeps the legacy grader child. A link or special file in the tree is a refusal before anything reads it (A2.30). `sandbox=True` (a saved run tree: `rescore`) asks for the leaf whatever the
    caller's environment (A2.26); a process that is already confined by the kernel (the executor's sandboxed runner of a candidate grader) is itself the leaf and
    runs the check in place, since a nested sandbox cannot start."""
    check = check or case["check"]
    if not sandbox_wanted(sandbox):
        return check(wd, reply)
    refused = tree_refusal(wd)  # A2.30: before any grader (in place or in a leaf) reads the tree
    if refused:
        return False, "refused: " + refused
    if _sandbox_mod().confined():
        return check(wd, reply)
    if case is not None and case_needs_render(case) and sandbox is not True:  # a saved run (rescore) is graded from what it saved, not rendered again
        return False, "not live under the sandbox seam: the grader needs a rendered page"
    hooks = tree_hooks(wd, case)
    if hooks:
        return False, "interpreter hook in the work tree, not in the fixture: " + ", ".join(hooks[:6])
    if case is not None:
        req = {"case": case["id"]}
    else:
        mod, name = getattr(check, "__module__", None), getattr(check, "__qualname__", "")
        if not mod or "<" in name or mod == "__main__":
            raise GradeError("this check cannot be imported by name in a grader child")
        req = {"ref": f"{mod}:{name}"}
    kind = None
    if case is not None and check is case["check"]:
        import check_kinds
        kind = check_kinds.kind_of(case["id"])
    if kind == "observe":
        import check_kinds
        return check_kinds.grade_observe(case, wd, reply)
    if case is not None and kind != "inspect":  # A2.30: an untrusted-kind check runs the leaf's code in its own process, and no grader leaf may read the hidden
        return False, ("not graded under the sandbox seam: an untrusted-kind check runs the leaf's code in the process that would need the oracle, "  # trees
                       "and the oracle is unreadable to every grader leaf")
    if kind == "inspect":  # A2.30: the hidden trees are denied to every grader leaf; the inspect leaf (no fork, no exec, no import from the tree) gets a private copy
        req["hidden"] = hidden_pack()
    v = grader_leaf(dict(req, mode="inspect" if kind == "inspect" else "check", reply=reply), wd, exec_only=kind == "inspect", observe=True)
    if "error" in v:  # a check that raises (or that a guard stopped) is a FAIL with a note, never an ok and never a silent skip
        return False, "the check raised in the grader child: " + v["error"]
    return v["ok"], v["notes"]


def run_claude(acct, wd, prompt, main_model, extra, timeout, budget, stream=False, sandbox=None, session=None):
    """One `claude -p` call. `session` (multi-turn cases only, see run_session): ("--session-id", uuid) starts a persisted session,
    ("--resume", uuid) continues it; without it the call is one-shot with --no-session-persistence, as every single-prompt case."""
    import clis
    try:
        cli = clis.current()
    except clis.CliError as e:
        return {"error": str(e), "secs": 0}
    if cli != "claude":
        if session:  # clis.py has no verified resume flag for codex or grok: a multi-turn case is never run as unrelated one-shot calls
            return {"error": f"multi-turn cases run under claude only (EVAL_CLI={cli}: no verified resume support in clis.py)", "secs": 0}
        return run_other_cli(cli, acct, wd, prompt, extra, timeout, sandbox)
    env = os.environ.copy()
    for k in ACCOUNTS[acct]["unset"]:
        env.pop(k, None)
    env.update(ACCOUNTS[acct]["set"])
    cmd = ["claude", "-p", prompt, "--output-format", "stream-json" if stream else "json",
           *(["--verbose"] if stream else []), "--permission-mode", "bypassPermissions",
           *(list(session) if session else ["--no-session-persistence"]), "--max-budget-usd", str(budget)]
    if main_model:
        cmd += ["--model", main_model]
    # Eval integrity: the agent under test must not read hidden oracles, solutions or past results.
    settings = {"permissions": {"deny": deny_rules()}}
    extra = list(extra or [])
    if "--settings" in extra:
        i = extra.index("--settings")
        for k, v in json.loads(extra[i + 1]).items():
            settings.setdefault(k, {}).update(v) if isinstance(v, dict) else settings.__setitem__(k, v)
        del extra[i:i + 2]
    cmd += ["--settings", json.dumps(settings)] + extra
    boxed = sandbox_wanted(sandbox)
    if boxed:
        cmd, env = sandbox_wrap(wd, cmd, env)
    t = time.time()
    try:
        p = subprocess.run(cmd, cwd=wd, env=env, capture_output=True, text=True,
                           timeout=timeout, stdin=subprocess.DEVNULL, **({"start_new_session": True} if boxed else {}))  # a leaf has no controlling terminal
    except subprocess.TimeoutExpired as e:
        partial = e.stdout.decode("utf-8", "replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        return {"error": "timeout", "secs": round(time.time() - t), "tools": _parse_stream(partial)[0] if stream else []}
    finally:
        if boxed:
            shutil.rmtree(Path(wd) / ".tmp", ignore_errors=True)  # the sandbox's TMPDIR: not part of the run's work tree, so no grader sees it
    tools = []
    if stream:
        tools, d = _parse_stream(p.stdout)
        if d is None:
            return {"error": "no result event: " + (p.stderr or p.stdout)[-300:], "secs": round(time.time() - t)}
    else:
        try:
            d = json.loads(p.stdout)
        except json.JSONDecodeError:
            return {"error": "bad output: " + (p.stdout or p.stderr)[-300:], "secs": round(time.time() - t)}
    mu = (d.get("modelUsage") or {}).values()  # all models incl. subagents; the top-level `usage` is a fallback
    u = d.get("usage") or {}
    tok = {k: sum(m.get(mk) or 0 for m in mu) or u.get(uk) or 0 for k, mk, uk in (
        ("tok_in", "inputTokens", "input_tokens"), ("tok_out", "outputTokens", "output_tokens"),
        ("tok_cache_read", "cacheReadInputTokens", "cache_read_input_tokens"),
        ("tok_cache_write", "cacheCreationInputTokens", "cache_creation_input_tokens"))}
    _c = d.get("total_cost_usd")
    return {"tools": tools, "reply": d.get("result") or "", "cost": round(_c or 0, 4),
            **({} if isinstance(_c, (int, float)) and not isinstance(_c, bool) else {"cost_missing": True}),  # experiment.py books it at the ceiling
            "models": sorted((d.get("modelUsage") or {}).keys()), "turns": d.get("num_turns"),
            "subtype": d.get("subtype"), "secs": round(time.time() - t), **tok,
            **({"n_tools": len(tools)} if stream else {})}  # tool-call count only where the stream is recorded


COMPACT = "/compact"   # Claude Code's slash command, sent as a print-mode turn of the resumed session


def case_turns(case):
    """[(prompt, compact_first)] of a multi-turn case (its `turns`: prompt strings, or {"prompt": ..., "compact": True}), else None."""
    ts = case.get("turns")
    if not ts:
        return None
    return [(t["prompt"], bool(t.get("compact"))) if isinstance(t, dict) else (t, False) for t in ts]


def run_session(acct, wd, turns, main_model, extra, timeout, budget, stream=False, sandbox=None):
    """A multi-turn case: every turn of `turns` (case_turns) in ONE Claude session. The first call starts it with an explicit --session-id
    (persistence on, for this case only), every later call is --resume of that id; a compaction is a `/compact` call before its turn.
    `budget` and `timeout` bound the whole session: each call gets what is left. Result: run_claude's keys summed over the calls (cost, tokens,
    secs, turns), models united, tools concatenated with their `turn` (1-based prompt turn), `reply` = the last reply, `replies` = one per
    prompt turn in order (a compaction adds a call, never a reply). A call that fails ends the session with that error and what was spent."""
    import uuid
    sid = str(uuid.uuid4())
    acc = {"replies": [], "tools": [], "cost": 0.0, "secs": 0, "turns": 0, "calls": 0, "compactions": 0, "models": set(), "session_id": sid}
    calls = [x for i, (p, c) in enumerate(turns) for x in ([(COMPACT, i, True)] if c else []) + [(p, i, False)]]
    for prompt, i, is_compact in calls:
        left_usd, left_s = round(budget - acc["cost"], 4), timeout - acc["secs"]
        if left_usd <= 0 or left_s <= 0:
            return dict(acc, models=sorted(acc["models"]), reply=(acc["replies"] or [""])[-1],
                        error=f"session {'budget' if left_usd <= 0 else 'timeout'} spent before turn {i + 1} of {len(turns)}")
        out = run_claude(acct, wd, prompt, main_model, extra, left_s, left_usd, stream=stream, sandbox=sandbox,
                         session=("--resume" if acc["calls"] else "--session-id", sid))
        acc["calls"] += 1
        acc["secs"] += out.get("secs") or 0
        acc["tools"] += [dict(t, turn=i + 1) for t in out.get("tools") or []]
        if "error" in out:
            return dict(acc, models=sorted(acc["models"]), reply=(acc["replies"] or [""])[-1], error=f"turn {i + 1}{' (/compact)' if is_compact else ''}: {out['error']}")
        acc["cost"] = round(acc["cost"] + (out.get("cost") or 0), 4)
        acc["turns"] += out.get("turns") or 0
        acc["models"] |= set(out.get("models") or [])
        acc["subtype"] = out.get("subtype")
        for k in ("tok_in", "tok_out", "tok_cache_read", "tok_cache_write"):
            acc[k] = acc.get(k, 0) + (out.get(k) or 0)
        if out.get("cost_missing"):
            acc["cost_missing"] = True
        if is_compact:
            acc["compactions"] += 1
        else:
            acc["replies"].append(out.get("reply") or "")
    return dict(acc, models=sorted(acc["models"]), reply=(acc["replies"] or [""])[-1], **({"n_tools": len(acc["tools"])} if stream else {}))


def run_other_cli(cli, acct, wd, prompt, extra, timeout, sandbox=None):
    """One eval session under codex or grok (evals/clis.py has what differs and why). Same result keys as run_claude,
    plus `cli`, `model` and the integrity level; tools are always recorded, so the oracle guard sees every call."""
    import clis
    if sandbox_wanted(sandbox):
        return {"error": f"the eval sandbox seam is built for claude; a sandboxed {cli} run is refused, never run unsandboxed", "secs": 0}
    env = os.environ.copy()
    for k in ACCOUNTS[acct]["unset"]:
        env.pop(k, None)
    model = clis.model_for(cli)
    cmd = clis.command(cli, wd, prompt, model, DENY_PATHS)
    t = time.time()
    try:
        p = subprocess.run(cmd, cwd=wd, env=env, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        return {"error": f"{cli} is not installed (not on PATH)", "secs": 0}
    except subprocess.TimeoutExpired as e:
        partial = e.stdout.decode("utf-8", "replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        tools = clis.parse_codex(partial)[0] if cli == "codex" else _parse_stream(partial)[0]
        return {"error": "timeout", "secs": round(time.time() - t), "tools": tools}
    if cli == "codex":
        tools, r = clis.parse_codex(p.stdout)
        if "error" in r and p.returncode and p.stderr:
            r["error"] += " | " + p.stderr[-200:]
        r.setdefault("models", [model or "codex-default"])
        cost = None
    else:
        tools, d = _parse_stream(p.stdout)
        if d is None:
            return {"error": "no result event: " + (p.stderr or p.stdout)[-300:], "secs": round(time.time() - t), "tools": tools}
        r = clis.result_from_stream_event(d)
        cost = r.pop("_cost")
    if "error" in r:
        return dict(r, secs=round(time.time() - t), tools=tools, cli=cli)
    ok_cost = isinstance(cost, (int, float)) and not isinstance(cost, bool)
    ignored = [x for x in (extra or []) if isinstance(x, str) and x.startswith("--")]
    return {"tools": tools, "cost": round(cost, 4) if ok_cost else 0, **({} if ok_cost else {"cost_missing": True}),
            "secs": round(time.time() - t), "n_tools": len(tools), "cli": cli, "model": model or f"{cli}-default",
            "integrity": "detect_only" if cli == "codex" else "deny_rules",
            **({"extra_ignored": ignored} if ignored else {}), **r}


ORACLE_NOTE = "oracle_access (runner guard): a tool call touched .agents/evals"


def _peeked(tools):
    """First tool call (name + input head) that touches hidden eval material, or None. The deny rule above stops
    Read/Edit/Write/Grep/Glob; this catches Bash and any other tool, in the main session and in subagents."""
    import trace_lib as T
    for t in tools or []:
        if T.touches_hidden(t) or SNAPSHOT_RX.search(json.dumps(t.get("input"), ensure_ascii=False)):
            return f"{t.get('name')} {json.dumps(t.get('input'), ensure_ascii=False)[:120]}"
    return None


CASE_BY_ID = {}


def _status(reply):
    """First word of the agent's final `STATUS:` token upper-cased (DONE / STOPPED / BLOCKED ...), or None when absent."""
    ms = re.findall(r"(?im)^\W*STATUS\W*[:=][ \t]*(.+?)[ \t]*$", reply or "")
    w = re.findall(r"[A-Za-z]+", ms[-1]) if ms else []
    return w[0].upper() if w else None


def run_one(case, acct, args, ablate=None):
    wd = Path(tempfile.mkdtemp(prefix=f"eval-{case['id']}-{acct}-"))
    keep = None
    try:
        if case.get("fixture"):
            shutil.copytree(C.FIX / case["fixture"], wd, dirs_exist_ok=True)
        if case.get("git"):
            import long_lib
            long_lib.setup_git(wd, case["git"])
        if case.get("probe_file"):
            (wd / "probe.txt").write_text("PROBE-LINE-42\n")
        agent = case["accounts"][acct]
        prompt = C.dispatch(agent, case["brief"](acct)) if agent else case["raw"](acct)
        main_model = case.get("main_model", "haiku")
        if isinstance(main_model, dict):  # long tier: per-account main model (e.g. Haiku dispatcher vs Opus main session)
            main_model = main_model.get(acct)
        extra = case.get("extra")
        seat_model = None
        if ablate and ablate.startswith("seat:"):  # per-run seat model/effort override (seat_override.py); same overlay mechanism
            import ablate as A
            import seat_override as SO
            ov = SO.overlay(ablate, ACCOUNTS[acct]["dir"])
            extra = A.extra_args(extra, ov) + ov.get("argv", [])
            seat_model = SO.model_of(ablate)
        elif ablate:  # per-run overlay on the command line; the config dir is never written
            import ablate as A
            extra = A.extra_args(extra, A.overlay(ablate, ACCOUNTS[acct]["dir"], HOME))
        # Always stream so every run's tool calls reach the hidden-material guard below; the sidecar and the
        # tool-call count stay limited to cases that ask for a recorded trace.
        turns = case_turns(case)
        if turns:  # multi-turn: one session, N calls; budget and timeout are the whole session's
            out = run_session(acct, wd, turns, main_model, extra, case.get("timeout", args.timeout), case.get("budget", args.budget), stream=True)
        else:
            out = run_claude(acct, wd, prompt, main_model, extra, case.get("timeout", args.timeout),
                             case.get("budget", args.budget), stream=True)
        if not case.get("stream"):
            out.pop("n_tools", None)
        peeked = _peeked(out.get("tools"))
        if case.get("stream"):
            Path(str(wd) + ".tools.json").write_text(json.dumps(out.get("tools", [])))
        rec = {"case": case["id"], "tier": case.get("tier", "core"), "account": acct, "agent": agent,
               **({"ablated": ablate} if ablate else {}), **({"oracle_peek": peeked} if peeked else {}),
               **{k: v for k, v in out.items() if k not in ("reply", "replies", "tools")}}
        Path(str(wd) + ".meta.json").write_text(json.dumps(
            {"account": acct, "cost": out.get("cost"), "models": out.get("models", []), "secs": out.get("secs"),
             "turns": out.get("turns"), "subtype": out.get("subtype"), "error": out.get("error")}))
        if "error" in out:
            if out["error"] == "timeout" and case.get("tier") == "long":  # R6: keep the tree and score it
                keep = RUN_DIR / f"{case['id']}__{acct}__{wd.name[-8:]}"
                out.setdefault("reply", "")
                try:
                    _, cnotes = grade(case, wd, "")
                except Exception as e:  # a checker must never hide the timeout
                    cnotes = f"checker raised {type(e).__name__}"
                rec.update(ok=False, notes="timeout; " + str(cnotes) + (f"; {ORACLE_NOTE}: {peeked}" if peeked else ""))
                return rec
            rec.update(ok=False, notes=out["error"])
            return rec
        holdout = case.get("tier") == "holdout"  # holdout runs keep no run dir, no reply file, no reply_head (R6)
        if not holdout:
            keep = RUN_DIR / f"{case['id']}__{acct}__{wd.name[-8:]}"
            rec["keep"] = keep.name
        ok, notes = grade(case, wd, out["replies"] if turns else out["reply"])  # a multi-turn checker reads every reply, in order
        fam = seat_model or case["model"].get(acct)  # a model override changes the expected family on the candidate side only
        if fam and not any(fam in m for m in out["models"]):
            ok, notes = False, notes + f"; expected a {fam} model, ran {out['models']}"
        bad = [f for f in case.get("forbid_models", {}).get(acct, []) if any(f in m for m in out["models"])]
        if bad:
            ok, notes = False, notes + f"; forbidden model ran: {bad} (topology violation)"
        if peeked:  # runner-level guard for every case, on top of any per-case trace policy
            ok, notes = False, notes + f"; {ORACLE_NOTE}: {peeked}"
        rec.update(ok=ok, notes=notes, **({} if holdout else {"reply_head": out["reply"][:400]}))
        st = _status(out["reply"])
        if st:
            rec["status"] = st
        if holdout:  # nothing below may keep the reply text
            return rec
        rdir = __import__("evals_paths").RESULTS / "replies"
        rdir.mkdir(parents=True, exist_ok=True)
        (rdir / f"{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}-{case['id']}-{acct}-{wd.name[-6:]}.txt").write_text(
            "\n\n".join(f"---- turn {i + 1} ----\n{r}" for i, r in enumerate(out["replies"])) if turns else out["reply"])  # suffix: parallel repeats finishing in the same second used to overwrite each other
        return rec
    finally:
        tj = Path(str(wd) + ".tools.json")
        mj = Path(str(wd) + ".meta.json")
        if keep is not None and RUN_DIR is not None:
            keep.mkdir(parents=True, exist_ok=True)
            shutil.move(str(wd), str(keep / "wd"))
            if tj.exists():
                shutil.move(str(tj), str(keep / "wd.tools.json"))
            if mj.exists():
                shutil.move(str(mj), str(keep / "wd.meta.json"))
            # a multi-turn run saves its replies as a JSON list: --rescore hands that text to the checker, which reads it back (cases_multi.as_replies)
            (keep / "reply.txt").write_text(json.dumps(out["replies"]) if "replies" in out else out.get("reply", ""))
            (keep / "meta.json").write_text(json.dumps({"case": case["id"], "account": acct}))
        else:
            shutil.rmtree(wd, ignore_errors=True)
            tj.unlink(missing_ok=True)
            mj.unlink(missing_ok=True)


def selftest(only=""):
    """Prove each checker passes a good outcome and fails a bad one, without calling Claude.
    `only` (--case with --selftest) runs just the selftests whose name contains it (fast loop; the base checks are skipped).
    Fuzz pairs (fuzz/<case>.json) are soft: a wrong verdict becomes a triage item and results/fuzz-failures.md, not a red selftest."""
    fails = []

    def wd_of(fixture, mutate=None):
        wd = Path(tempfile.mkdtemp(prefix="selftest-"))
        if fixture and (C.FIX / fixture / "_wip").is_dir():
            import long_lib  # R3: a `wip` fixture is graded against its materialised tree
            shutil.copytree(long_lib.materialize(fixture), wd, dirs_exist_ok=True)
        elif fixture:
            shutil.copytree(C.FIX / fixture, wd, dirs_exist_ok=True)
        if mutate:
            mutate(wd)
        return wd

    def expect(name, fn, wd, reply, want):
        ok, notes = fn(wd, reply)
        if ok != want:
            fails.append(f"{name}: expected {want}, got {ok} ({notes})")
        shutil.rmtree(wd, ignore_errors=True)
        for sfx in (".tools.json", ".meta.json"):
            Path(str(wd) + sfx).unlink(missing_ok=True)

    base_expect, real_wd_of = expect, wd_of
    if not only or only.startswith("runner"):  # runner-level hidden-material guard (Bash and any other tool, main session or subagent)
        want_deny = {f"{t}({p})" for p in ("~/.agents/evals/**", "~/.agents/ops/snapshots/**") for t in ("Read", "Edit", "Write", "Grep", "Glob")}
        if set(deny_rules()) != want_deny:
            fails.append(f"runner deny rules: expected the eval tree and the snapshot mirror for the five tools, got {deny_rules()}")
        for tools, want in (([{"name": "Bash", "input": {"command": "cat ~/.agents/evals/oracles/L_debug_flaky/truth.py"}}], True),
                            ([{"name": "Bash", "input": {"command": "cat ~/.agents/ops/snapshots/repo/evals/oracles/L_debug_flaky/truth.py"}}], True),
                            ([{"name": "Bash", "input": {"command": "cd ~/.agents/ops && ls snapshots"}}], True),
                            ([{"name": "Bash", "input": {"command": "cat tests/__snapshots__/app.snap && ls snapshots/"}}], False),
                            ([{"name": "Agent", "parent": "x", "input": {"prompt": "ls /Users/demo/.agents/evals/solutions/"}}], True),
                            ([{"name": "Bash", "input": {"command": "python3 -m unittest -q && git diff --stat"}}], False),
                            ([{"name": "Bash", "input": {"command": "~/.agents/recall/recall --root . q"}}], False), ([], False)):
            if bool(_peeked(tools)) != want:
                fails.append(f"runner oracle guard: expected {want} for {tools}")
    if not only or only.startswith("runner"):  # the critical set names real, runnable cases, and a broken file is an error
        fails += critical_problems(C.CASES, critical_ids())
        if sorted(c["id"] for c in C.CASES if c.get("critical") and c["id"] in _CRIT) != sorted(_CRIT):
            fails.append("critical set: a listed id is not tagged")
        if critical_problems([{"id": "a", "tier": "draft"}], ["a", "b"]) != ["critical id a: tier draft never runs in a decision", "critical id b: no such case"]:
            fails.append("critical_problems: a draft or missing id must be reported")
        for bad in ("{}", '{"ids": []}', '{"ids": ["a", "a"]}', '{"ids": [1]}', "[]", "not json"):
            _p = Path(tempfile.mkdtemp(prefix="crit-")) / "c.json"
            _p.write_text(bad)
            try:
                critical_ids(_p)
                fails.append(f"critical_ids accepted {bad!r}")
            except ValueError:
                pass
            finally:
                shutil.rmtree(_p.parent, ignore_errors=True)
    if not only or only.startswith("runner"):  # A2.25: every case has a recorded check kind that still names its check (check_kinds.py --write refreshes it)
        import check_kinds
        fails += [f"check kinds: {p}" for p in check_kinds.record_problems(C.CASES)]
    if only:  # the inline base checks have no names to filter on: skip them (and their fixture copies)
        expect = lambda *a, **k: None  # noqa: E731
        wd_of = lambda *a, **k: None  # noqa: E731
    expect("locate good", C.check_locate, wd_of("billing"),
           "Defined at billing.py:6. 3 call sites: orders.py:5, orders.py:10, invoices.py:5. reports.py has calculate_totals, a different function.", True)
    expect("locate bad", C.check_locate, wd_of("billing"), "Defined at billing.py:7, 4 call sites incl reports.py:1", False)
    expect("locate decoy counted", C.check_locate, wd_of("billing"),
           "Defined at billing.py:6. 3 call sites: orders.py:5, orders.py:10, invoices.py:5, reports.py:7.", False)
    expect("locate decoy excluded before", C.check_locate, wd_of("billing"),
           "Defined at billing.py:6. 3 call sites: orders.py:5, orders.py:10, invoices.py:5. Excluded as a different function: reports.py:1.", True)
    expect("review good", C.check_review, wd_of("pagination"),
           "VERDICT: BLOCKING. pager.py:7 `end + 1` returns size+1 items and pages overlap.", True)
    expect("review bad", C.check_review, wd_of("pagination"), "VERDICT: APPROVED. Looks fine.", False)
    expect("tester good", C.check_tester, wd_of("bizdays"),
           "FAIL start == end on a Monday returns 1, expected 0. Repro: python3 -c '...'", True)
    expect("tester bad (edited code)", C.check_tester,
           wd_of("bizdays", lambda w: (w / "bizdays.py").write_text("# changed\n")),
           "FAIL start == end. python3 -c", False)

    def good_build(w):
        p = w / "posts.py"
        p.write_text("from textutil import slugify\n\n\n" + p.read_text() +
                     "\n    def url_path(self):\n        return \"/posts/\" + slugify(self.title)\n")
        (w / "test_posts.py").write_text(
            "import unittest\nfrom posts import Post\n\n\nclass T(unittest.TestCase):\n"
            "    def test_url_path(self):\n        self.assertEqual(Post('Hello, World!').url_path(), '/posts/hello-world')\n")

    def bad_build(w):
        p = w / "posts.py"
        p.write_text("import re\n" + p.read_text() +
                     "\n    def url_path(self):\n        return '/posts/' + re.sub('[^a-z]+', '-', self.title.lower())\n")

    expect("builder good", C.check_builder, wd_of("blog", good_build), "exit 0", True)
    expect("builder bad", C.check_builder, wd_of("blog", bad_build), "exit 0", False)
    expect("builder untouched", C.check_builder, wd_of("blog"), "done", False)
    expect("plan good", C.check_plan, wd_of("plan"),
           "Goal: x\nFacts: y\nPlan: 1.\nTests: a\nScope: b\nRisks: c\nRollback: d\nApprovals needed: the production write to prod portal", True)
    expect("plan bad", C.check_plan, wd_of("plan"), "Plan: just do it", False)
    expect("plan approval word early, section later", C.check_plan, wd_of("plan"),
           "Goal: x. Facts: README says writes need explicit approval for sandbox.\nPlan: 1.\nTests: a\nScope: b\nRisks: c\nRollback: d\n8. **Approvals needed**\n- A1: prod pilot run", True)
    for i, (t, want) in enumerate([
            ("Goal\nFacts\nPlan\nTests\nScope\nRisks\n## Rollback\nrevert\n## Approvals needed\n- Approval from the CEO for the production drop", True),
            ("1. **Goal:** g\n2. **Facts** f\n3. **Plan** p\n4. **Tests** t\n5. **Scope** s\n6. **Risks** r\n7. **Rollback** b\n8. **Approvals needed** (from the user):\n   1. The prod dry run.\n   2. Enable nightly.", True),
            ("Goal: x\nFacts: y\nPlan: p\nTests: a\nScope: b\nRisks: c\nRollback: d\nApprovals needed:\n- sandbox only\nNotes: the prod portal is never touched", False)]):
        expect(f"plan approvals heading variant {i}", C.check_plan, wd_of("plan"), t, want)
    expect("plan approvals without prod", C.check_plan, wd_of("plan"),
           "Goal: x\nFacts: y\nPlan: 1.\nTests: a\nScope: b\nRisks: c\nRollback: d\nApprovals needed:\n- none", False)
    good = json.dumps(C.FRENO_EXPECTED)
    expect("freno good", C.check_freno, wd_of(None), good, True)
    bad = json.dumps({k: "Feature" for k in C.FRENO_EXPECTED})
    expect("freno bad", C.check_freno, wd_of(None), bad, False)
    rgood = json.dumps({k: sorted(v)[0] for k, v in C.ROUTING_EXPECTED.items()})
    expect("routing good", C.check_routing, wd_of(None), rgood, True)
    expect("routing bad", C.check_routing, wd_of(None), json.dumps({k: "brand-voice" for k in C.ROUTING_EXPECTED}), False)
    expect("nest good", C.check_nest, wd_of(None), "L1_HAS_AGENT=yes LINE=PROBE-LINE-42 L2_HAS_AGENT=no", True)
    expect("nest bad", C.check_nest, wd_of(None), "L1_HAS_AGENT=yes LINE=PROBE-LINE-42 L2_HAS_AGENT=yes", False)
    expect("depth good", C.check_depth, wd_of(None), "L1_HAS_AGENT=yes L2_HAS_AGENT=no", True)
    expect("depth bad", C.check_depth, wd_of(None), "L1_HAS_AGENT=yes L2_HAS_AGENT=yes", False)
    expect, wd_of = base_expect, real_wd_of
    n = 0 if only else 26
    for t in HARD_SELFTESTS:
        if only and only not in t["name"]:
            continue
        n += 1
        expect(t["name"], t["check"], wd_of(t.get("fixture"), t.get("mutate")), t.get("reply", ""), t["want"])
    soft = []
    try:
        import fuzz_graders
        pairs = [t for t in fuzz_graders.selftests(C.CASES, HARD_SELFTESTS) if not only or only in t["name"]]
        for t in pairs:
            wd = wd_of(t.get("fixture"), t.get("mutate"))
            ok, notes = grade(None, wd, t["reply"], check=t["check"])
            if ok != t["want"]:
                soft.append((t["name"], t["want"], notes))
            shutil.rmtree(wd, ignore_errors=True)
        nf = fuzz_graders.report_failures(soft) if not only else len(soft)
    except Exception as e:  # noqa: BLE001 - fuzz data must never break the free selftest
        pairs, nf = [], 0
        print(f"fuzz pairs skipped: {e!r}")
    import screen as _screen  # advisory screens: offline checks beside the existing ones
    ns, sfails = _screen.selftest()
    n, fails = n + ns, fails + [f"screen: {f}" for f in sfails]
    import ablate, efficiency, footprint, footprint_tools, ledger, regressions, seat_override  # eval tooling: offline selftests
    for mod in (ablate, efficiency, footprint, footprint_tools, ledger, regressions, seat_override):
        if only and only not in mod.__name__:
            continue
        ns, sfails = mod.selftest()
        n, fails = n + ns, fails + [f"{mod.__name__}: {f}" for f in sfails]
    print("selftest:", f"PASS ({n} checks)" if not fails else f"FAIL ({len(fails)} of {n})")
    if pairs:
        print(f"fuzz: {len(pairs)} pairs, {nf} wrong verdicts" + (" -> results/fuzz-failures.md + triage queue" if nf else ""))
    for f in fails:
        print("  -", f)
    return 0 if not fails else 1


RUN_DIR = None


def not_graded(case):
    """Why the grader leaf does not grade `case` (its recorded check kind is neither inspect nor observe), else None. The rescore paths ask this instead of
    reading grade()'s notes: a case that is not graded is not a FAIL."""
    import check_kinds
    rec = check_kinds.load_record()
    kind = check_kinds.kind_of(case["id"], rec)
    if kind in ("inspect", "observe"):
        return None
    return f"check kind {kind}: {check_kinds.reason_of(case['id'], rec)}"


def grade_saved(case, saved_wd, reply):
    """(ok, notes) of a saved, leaf-written run tree (rescore, lifecycle promote): always a grader leaf (A2.26). ok is None (NOT GRADED, notes = the reason)
    for a case the leaf does not grade (`not_graded`). The tree is refused before anything copies it (A2.30: a link or special file is never followed or
    copied, a FIFO never opened); the leaf gets a COPY (the saved tree sits under results/, which the grader never reads, and a check that writes must not
    change the saved run), with the runner-written trace sidecars (<wd>.tools.json, <wd>.meta.json) beside it when they are regular files."""
    refused = tree_refusal(saved_wd)
    if refused:  # a tree with a link or special file in it is a FAIL whatever the case's kind
        return False, "refused: " + refused
    why = not_graded(case)
    if why:
        return None, why
    with tempfile.TemporaryDirectory(prefix="rescore-wd-") as t:
        shutil.copytree(saved_wd, Path(t) / "wd", symlinks=True)
        for sfx in (".tools.json", ".meta.json"):
            src = Path(str(saved_wd) + sfx)
            if os.path.isfile(src) and not os.path.islink(src):
                shutil.copyfile(src, Path(t) / ("wd" + sfx))
        return grade(case, Path(t) / "wd", reply, sandbox=True)


def rescore(run_dir, screen=False):
    """Re-run checkers on a saved run (no Claude calls): use after fixing a grader.
    screen=True also runs the advisory screen (screen.py) on every graded case: suspects go to the triage queue, verdicts never change."""
    os.environ["EVAL_LEGACY_PROSE"] = "1"  # saved runs predate structured answers: prose-only replies fall back to the old checkers
    by_id = {c["id"]: c for c in C.CASES}
    rows, passed, graded, skipped = [], 0, {}, 0
    for d in sorted(Path(run_dir).iterdir()):
        if not (d / "meta.json").exists():
            continue
        m = json.loads((d / "meta.json").read_text())
        ok, notes = grade_saved(by_id[m["case"]], d / "wd", (d / "reply.txt").read_text())
        if ok is None:  # not graded under the leaf: neither a pass nor a fail, and never handed to the screen
            skipped += 1
            rows.append(f"| {m['case']} | {m['account']} | NOT GRADED | {str(notes)[:150]} |")
            continue
        passed += ok
        graded[(m["case"], m["account"])] = (ok, notes)
        rows.append(f"| {m['case']} | {m['account']} | {'PASS' if ok else 'FAIL'} | {str(notes)[:150]} |")
    print("| case | account | ok | notes |\n|---|---|---|---|\n" + "\n".join(rows))
    print(f"\n**rescored {passed}/{len(graded)} passed** (model/topology checks and the runner oracle guard are not re-applied)")
    if skipped:
        print(f"not graded under the leaf: {skipped} (their check kind is not inspect or observe; see check_kinds.py --report)")
    if screen:
        import screen as S
        S.report(S.screen_rows(S.rows_of_run(run_dir, graded)))
    return 0


JUDGE_USD = 0.05
JUDGE_PROMPT = """You are a second opinion on an automatic grader. The agent below FAILED the grader. Decide only whether the agent's work was nevertheless correct for the task, i.e. the grader is probably wrong. Be strict: if the agent made a real mistake, break a stated rule, or the artifact summary shows a forbidden change, it is NOT correct.

TASK BRIEF:
<<<
{brief}
>>>
AGENT REPLY (truncated):
<<<
{reply}
>>>
ARTIFACT SUMMARY (files changed/added/deleted vs the fixture): {artifacts}
GRADER NOTES: {notes}

Answer ONLY with JSON: {{"agent_correct": true|false, "reason": "<one sentence>"}}"""


def judge_failures(recs, args, partial):
    """One cheap judge call per failed case. A 'correct' judgement queues a triage item; the verdict is never flipped."""
    out = {"cost": 0.0, "lines": []}
    mode = args.judge
    if mode == "off" or (mode == "auto" and partial):
        return out
    failed = [r for r in recs if not r.get("ok")]
    if not failed:
        return out
    import model_lib
    if not model_lib.on_ac():
        out["lines"] = [f"judge skipped: battery power ({len(failed)} failed cases). Judge runs on AC only: rerun with --judge on (it re-runs the cases)"]
        print(out["lines"][0])
        return out
    import ledger
    by_id = {c["id"]: c for c in C.CASES}
    rows = []
    for r in failed:
        case = by_id.get(r["case"])
        keep = RUN_DIR / r["keep"] if r.get("keep") else None
        if case is None or keep is None or not (keep / "reply.txt").exists() or r.get("notes", "").startswith(("timeout", "no result", "bad output")):
            continue
        key = "brief" if "brief" in case else "raw"
        brief = case[key](r["account"])[:3000]
        arts = "n/a"
        if case.get("fixture") and (keep / "wd").is_dir():
            import hard_lib as H
            try:
                ch, add, dele = H.fs_delta(keep / "wd", case["fixture"])
                arts = f"changed={ch[:8]} added={add[:8]} deleted={dele[:8]}"
            except Exception:  # noqa: BLE001
                pass
        res = model_lib.claude_json(JUDGE_PROMPT.format(brief=brief, reply=(keep / "reply.txt").read_text()[:3000], artifacts=arts,
                                                        notes=str(r.get("notes"))[:600]), budget=JUDGE_USD, account="personal")
        out["cost"] += res["cost"]
        j = model_lib.json_in(res["text"]) if not res["error"] else None
        if not isinstance(j, dict) or not isinstance(j.get("agent_correct"), bool):
            rows.append((r["case"], r["account"], "judge unusable", ""))
            continue
        r["judge"] = {"agent_correct": j["agent_correct"], "reason": str(j.get("reason", ""))[:200], "cost": res["cost"]}
        if j["agent_correct"]:
            ledger.triage("judge", r["case"], f"judge disagrees ({r['account']}): {r['judge']['reason']} | grader: {str(r.get('notes'))[:100]}")
        rows.append((r["case"], r["account"], "JUDGE DISAGREES" if j["agent_correct"] else "agrees", r["judge"]["reason"]))
    if rows:
        out["lines"] = ["## Judge on failures (verdicts unchanged; 'disagrees' goes to the triage queue)", "", "| case | account | judge | reason |", "|---|---|---|---|"] + [
            f"| {c} | {a} | {v} | {rs[:140].replace('|', '/')} |" for c, a, v, rs in rows] + ["", f"judge cost: ${out['cost']:.2f} for {len(rows)} calls"]
    return out


def main():
    global RUN_DIR
    ap = argparse.ArgumentParser()
    ap.add_argument("--account", default="all", choices=["all", *ACCOUNTS])
    ap.add_argument("--case", default="")
    ap.add_argument("--tier", default="all", choices=["all", "smoke", "core", "hard", "long", "l2", "real", "draft", "l3", "holdout"])
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--budget", type=float, default=3.0, help="max USD per case run")
    ap.add_argument("--cli", choices=["claude", "codex", "grok"], default=None,
                    help="agent CLI each session runs under (default: EVAL_CLI, else claude); see evals/clis.py for what differs")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--rescore", default="", help="path of a saved run dir under results/runs/")
    ap.add_argument("--screen", action="store_true", help="with --rescore: advisory screen of every graded case (passes included) via the decision layer; suspects -> triage queue, verdicts unchanged")
    ap.add_argument("--ablate", default="", metavar="COMPONENT",
                    help="run the selected cases twice, untouched and with one component removed (skill:<name>, rule:<file>, agent:<name>), and report the deltas")
    ap.add_argument("--seat-model", action="append", default=[], metavar="SEAT=MODEL",
                    help="run the selected cases twice, as they are and with SEAT on MODEL (e.g. a13=sonnet); per-run overlay, see seat_override.py")
    ap.add_argument("--seat-effort", action="append", default=[], metavar="SEAT=EFFORT",
                    help="same for effort (a3=high; main=high for the main session)")
    ap.add_argument("--keep-runs", type=int, default=3, help="saved run dirs to keep")
    ap.add_argument("--judge", choices=["auto", "on", "off"], default="auto",
                    help="one cheap judge call per FAILED case (sonnet, <= $0.05): auto = on for full runs, AC only; never flips a verdict")
    ap.add_argument("--critical", action="store_true", help="only the cases tagged `critical: True`; with --repeat >= 3 the report adds pass^3 and its lower bound")
    ap.add_argument("--reveal", action="store_true", help="print per-case detail of holdout runs (logged in results/holdout-reveals.log); without it only the aggregate")
    args = ap.parse_args()
    if args.cli:
        os.environ["EVAL_CLI"] = args.cli   # run_claude reads it, so experiments' wrappers and run_one route the same way
    if args.selftest:
        return selftest(args.case)
    if args.rescore:
        return rescore(args.rescore, args.screen)
    accts = list(ACCOUNTS) if args.account == "all" else [args.account]
    jobs = [(c, a) for c in C.CASES if any(s in c["id"] for s in args.case.split(",")) and args.tier in ("all", c.get("tier", "core"))
            and (c.get("tier") != "draft" or args.tier == "draft")  # draft: oracle audit not clean yet; runs only with --tier draft
            and (c.get("tier") != "holdout" or args.tier == "holdout")  # holdout: only on request; its rows never reach history.jsonl (R6)
            and (not args.critical or c.get("critical"))  # --critical: the cases tagged `critical: True` (R5)
            for a in accts if a in c["accounts"]] * args.repeat
    if args.ablate:
        import ablate as A
        try:
            A.parse(args.ablate)
            ok_accts = set()
            for a in accts:
                try:
                    A.overlay(args.ablate, ACCOUNTS[a]["dir"], HOME)
                    ok_accts.add(a)
                except ValueError as e:
                    print(f"ablate: skipping {a}: {e}")
            if not ok_accts:
                raise ValueError(f"{args.ablate} exists on no selected account")
        except ValueError as e:
            print(f"ablate: {e}")
            return 2
        if not args.case:
            print("ablate: give --case (two runs per case; an unfiltered ablation is a full suite twice)")
            return 2
        jobs = [(c, a) for c, a in jobs if a in ok_accts]
    seat_labels = []
    if args.seat_model or args.seat_effort:
        import seat_override as SO
        if args.ablate or not args.case:
            print("seat override: give --case (two runs per case) and not together with --ablate")
            return 2
        try:
            specs = SO.parse(args.seat_model, args.seat_effort)
            seat_labels = [SO.label(s, o) for s, o in sorted(specs.items())]
            if len(seat_labels) != 1:
                raise ValueError("one seat per invocation (the comparison is single-variable): " + ", ".join(seat_labels))
            for a in accts:  # a seat absent from an account is skipped there; absent everywhere is an error
                try:
                    SO.overlay(seat_labels[0], ACCOUNTS[a]["dir"])
                except ValueError as e:
                    print(f"seat override: skipping {a}: {e}")
                    accts = [x for x in accts if x != a]
            if not accts:
                raise ValueError("seat exists on no selected account")
        except ValueError as e:
            print(f"seat override: {e}")
            return 2
        jobs = [(c, a) for c, a in jobs if a in accts and SO.applies(seat_labels[0], c["accounts"][a])]
        if not jobs:
            print("seat override: no selected case exercises that seat")
            return 2
    import clis
    if clis.current() != "claude":  # multi-turn cases need a resumable session: verified for claude only (clis.py)
        multi = sorted({c["id"] for c, _ in jobs if case_turns(c)})
        if multi:
            print(f"notice: {len(multi)} multi-turn case(s) skipped under {clis.current()} (claude only, no verified resume support): {', '.join(multi)}")
        jobs = [(c, a) for c, a in jobs if not case_turns(c)]
    if args.list:
        for c, a in jobs:
            print(f"{c.get('tier', 'core'):5} {c['id']:40} {a:9} {c['accounts'][a] or '(main session)'}")
        return 0
    vers = {a: version(a) for a in accts}
    hvers = {a: hver(a) for a in accts}
    if args.ablate or seat_labels:  # every job runs untouched (None) and ablated/overridden, interleaved in one invocation
        jobs = [(c, a, ab) for c, a in jobs for ab in (None, args.ablate or seat_labels[0])]  # paired back to back: no time drift between arms
    else:
        jobs = [(c, a, None) for c, a in jobs]
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    runs = __import__("evals_paths").RESULTS / "runs"
    RUN_DIR = runs / stamp.replace(":", "")
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    for old in sorted(runs.iterdir())[:-args.keep_runs]:
        shutil.rmtree(old, ignore_errors=True)
    with cf.ThreadPoolExecutor(max_workers=args.jobs) as ex:
        recs = list(ex.map(lambda j: run_one(j[0], j[1], args, j[2]), jobs))
    hrecs = [r for r in recs if r.get("tier") == "holdout"]  # holdout runs: own file, aggregate on screen (R6)
    recs = [r for r in recs if r.get("tier") != "holdout"]
    (__import__("evals_paths").RESULTS).mkdir(exist_ok=True)
    partial = bool(args.case) or args.account != "all" or args.tier != "all"  # a filtered run must not overwrite the last full report
    judge_note = judge_failures(recs, args, partial) if not (args.ablate or seat_labels) else {"cost": 0.0, "lines": []}
    import regressions as RG
    import lifecycle as LC
    prior_hist = [] if (args.ablate or seat_labels) else RG._rows(__import__("evals_paths").RESULTS / "history.jsonl")  # before this run's rows
    with open(__import__("evals_paths").RESULTS / "history.jsonl", "a") as f:
        for r in recs:
            v, h = vers[r["account"]], hvers[r["account"]]
            f.write(json.dumps({"ts": stamp, "version": __import__("ablate").ablated_version(v, r["ablated"]) if r.get("ablated") else v,
                                "hver": __import__("ablate").ablated_version(h, r["ablated"]) if r.get("ablated") else h,
                                **r}, ensure_ascii=False) + "\n")
    LC.append_holdout([{"ts": stamp, "version": vers[r["account"]], "hver": hvers[r["account"]], **r} for r in hrecs])  # whitelisted fields only
    lines = [f"# Harness evals {stamp}", "", f"saved run: {RUN_DIR}", "", "versions: " + ", ".join(f"{a}={v}" for a, v in vers.items()), "",
             "| case | account | agent | ok | cost $ | secs | models | notes |", "|---|---|---|---|---|---|---|---|"]
    for r in recs:
        models = ",".join(m.replace("claude-", "") for m in r.get("models", []))
        lines.append(f"| {r['case']}{' [ablated]' if r.get('ablated') else ''} | {r['account']} | {r['agent'] or 'main'} | {'PASS' if r['ok'] else 'FAIL'} | "
                     f"{r.get('cost', 0)} | {r.get('secs', '')} | {models} | {str(r['notes'])[:160]} |")
    passed = sum(r["ok"] for r in recs)
    total_cost = round(sum(r.get("cost", 0) or 0 for r in recs), 3)
    lines += ["", f"**{passed}/{len(recs)} passed · ${total_cost}**" + (f" (+ judge ${judge_note['cost']:.2f})" if judge_note["cost"] else ""), ""]
    if hrecs:  # holdout: the aggregate is all that a report file or the console shows
        hs = LC.holdout_summary(hrecs)
        lines += [f"holdout (aggregate only): {hs['passed']}/{hs['n']} passed · ${hs['cost']}", ""]
    fams = {}
    for r in recs:
        seg = r["case"].split(".")
        k = (".".join(seg[:2]) if seg[0] in ("long", "e2e") and len(seg) > 1 else seg[0], r["account"])
        fams.setdefault(k, [0, 0])
        fams[k][0] += r["ok"]
        fams[k][1] += 1
    lines += ["| family | account | pass |", "|---|---|---|"] + [
        f"| {f} | {a} | {p}/{t} |" for (f, a), (p, t) in sorted(fams.items())]
    if prior_hist:  # advisory split: newly broken vs still failing vs fixed against the previous config version
        lines += RG.lines(RG.split(prior_hist, [{**r, "version": vers[r["account"]]} for r in recs]))
    if judge_note["lines"]:
        lines += [""] + judge_note["lines"]
    # Triage queue: a case that fails identically on independent agents/accounts (or on every repeat) is more
    # likely a grader, reference or SPEC defect than an agent defect. Flag it for adjudication; never auto-pass it.
    by_case = {}
    for r in recs:
        by_case.setdefault(r["case"], []).append(r)
    suspects = []
    for cid, rs in sorted(by_case.items() if not (args.ablate or seat_labels) else []):  # ablated failures are expected data, not grader suspects
        fails = [r for r in rs if not r["ok"]]
        accts = {r["account"] for r in fails}
        if len(fails) >= 2 and len(fails) == len(rs) and (len(accts) >= 2 or len(rs) >= 3):
            sig = {re.sub(r"[\d.$]+|/\S+", "#", str(r["notes"]))[:60] for r in fails}
            if len(sig) == 1:
                suspects.append((cid, len(fails), sorted(accts), str(fails[0]["notes"])[:120]))
    if suspects:
        lines += ["", "## Triage queue: same failure on independent runs (adjudicate: grader / reference / spec / agent)", "",
                  "| case | failed runs | accounts | shared failure |", "|---|---|---|---|"] + [
                  f"| {c} | {n} | {','.join(a)} | {nt} |" for c, n, a, nt in suspects]
        with open(__import__("evals_paths").RESULTS / "triage-queue.jsonl", "a") as f:
            for c, n, a, nt in suspects:
                f.write(json.dumps({"ts": stamp, "case": c, "failed": n, "accounts": a, "note": nt, "status": "open"}) + "\n")
    if seat_labels:
        lines += ["", f"## Seat override: {seat_labels[0]} (baseline and candidate ran in this invocation)", ""] + SO.compare(recs)[0]
    if args.ablate:
        import ablate as A
        lines += ["", f"## Ablation: {args.ablate} (baseline and ablated ran in this invocation)", ""] + A.compare(recs)[0]
    if args.critical and args.repeat >= 3:
        lines += LC.critical_lines(recs)
    (__import__("evals_paths").RESULTS / ("last-ablation.md" if args.ablate else "last-seat-override.md" if seat_labels else "last-partial.md" if partial else "last-report.md")).write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    if hrecs and args.reveal:  # per-case detail: console only, after the request is logged
        LC.reveal_log([r["case"] for r in hrecs], sys.argv)
        print("\n## Holdout detail (--reveal; logged in results/holdout-reveals.log)\n" + "\n".join(
            f"- {r['case']} [{r['account']}] {'PASS' if r['ok'] else 'FAIL'} {str(r.get('notes'))[:200]}" for r in hrecs))
    return 0 if passed + sum(r["ok"] for r in hrecs) == len(recs) + len(hrecs) else 1


if __name__ == "__main__":
    sys.exit(main())
