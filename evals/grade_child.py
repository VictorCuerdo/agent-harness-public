"""The grader child (A2.16, A2.25): one case's check, run inside a sandbox, apart from the runner. Started by `run.grade` as
`sandbox-exec -p <grader profile> python3 -I -B grade_child.py` with the request on stdin (a nonce line, then JSON) and a pipe on a descriptor named in the
request. The verdict goes back on that pipe only, as one line `GRADE <hmac-sha256(nonce, json)> <json>`: graded code cannot write the pipe (the
descriptor is close-on-exec, so no process the check starts has it) and cannot forge the line (the nonce never was in an environment or a file).

Modes (`req["mode"]`):
  check      the legacy mode: a check given by reference runs in this process (an untrusted-kind case is no longer sent here: A2.30, run.grade).
  inspect    the check reads the work tree as data and starts nothing. The profile has no fork and execs only the interpreter; this process also refuses, and
             records, an import or a code execution from the work tree (meta-path finder + audit hook). Any recorded attempt turns the verdict into a FAIL.
  inventory  the same guards over a batch of selftest fixtures (A2.25 mechanical inventory): returns each fixture's verdict and the attempts it made.
  observe    the leaf's code runs, in worker processes this one starts, and this process only answers observations (the verdict is the runner's). It never
             imports `run`.
A2.30: in EVERY mode the profile denies the oracle, solution and mined trees at their real path; inspect and inventory (no leaf code runs) get the copy
the runner sends (`hidden`), unpacked under a random name in this leaf's own temp dir.
Residual by construction (check mode only): code a check imports into this very process could read both the nonce and the pipe."""
import hashlib
import hmac
import importlib.machinery
import json
import os
import sys
from pathlib import Path

ATTEMPTS = []          # what a check tried that an inspect-kind check must not: exec, fork, spawn, an import or execution of code from the work tree
GUARDED = []           # real paths of the work trees whose code must never run here
_EVENTS = {"subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork", "os.forkpty", "pty.spawn", "ctypes.dlopen", "ctypes.cdll.LoadLibrary"}


def _under(path):
    try:
        if isinstance(path, bytes):
            path = os.fsdecode(path)
        if not isinstance(path, str) or not os.path.isabs(path):  # "<string>", "<unknown>" and relative names are not a file of the tree (cwd is the tree)
            return False
        p = os.path.realpath(path)
    except (OSError, ValueError, TypeError):
        return False
    return any(p == g or p.startswith(g.rstrip("/") + "/") for g in GUARDED)


def _audit(event, args):
    if event in _EVENTS and not (SPAWN_OK[0] and event != "ctypes.dlopen"):
        ATTEMPTS.append(f"{event}")
        raise PermissionError(f"inspect-kind check tried {event}")
    if event == "exec" and args and _under(getattr(args[0], "co_filename", "")):
        ATTEMPTS.append("exec of code from the work tree")
        raise PermissionError("inspect-kind check executed code from the work tree")
    if event == "compile" and len(args) > 1 and isinstance(args[1], (str, bytes, os.PathLike)) and _under(args[1]):
        ATTEMPTS.append("compile of code from the work tree")
        raise PermissionError("inspect-kind check compiled code from the work tree")
    if event == "ctypes.dlopen" and args and isinstance(args[0], str) and _under(args[0]):
        ATTEMPTS.append("ctypes.dlopen from the work tree")


class _Finder:
    """First on sys.meta_path: resolve the module with the normal path finder and refuse it when it would load from a guarded work tree."""

    @classmethod
    def find_spec(cls, name, path=None, target=None):
        spec = importlib.machinery.PathFinder.find_spec(name, path)
        if spec is None:
            return None
        where = [spec.origin] if spec.origin and spec.origin not in ("built-in", "frozen") else []
        where += list(spec.submodule_search_locations or [])
        if any(_under(w) for w in where):
            ATTEMPTS.append(f"import of {name} from the work tree")
            raise ImportError(f"inspect-kind check imported {name} from the work tree")
        return None   # fall through: the normal finders load it


SPAWN_OK = [False]     # observe mode: this process starts the workers that run the leaf's code, so starting programs is not an attempt there


def guard(*wds, spawn=False):
    """Install the guards once; `wds` (real paths) are the work trees whose code may not run in this process."""
    GUARDED[:] = [os.path.realpath(w) for w in wds]
    SPAWN_OK[0] = spawn
    if not any(f is _Finder for f in sys.meta_path):
        sys.meta_path.insert(0, _Finder)
        sys.addaudithook(_audit)


def unpack_hidden(packed):
    """A2.30: the hidden trees the runner sent (inspect and inventory modes only) written under a random name in this leaf's own temp dir, and the modules
    pointed at them (EVAL_HIDDEN_ROOT for hard_lib, MINED_DIR for l3_mined) before `run` is imported. The real trees are kernel-denied to every grader leaf,
    so no path a work tree or a reply can spell reaches them; this copy's name is drawn after the session ended and no leaf code runs in these modes."""
    import base64
    import secrets
    import tempfile
    root = Path(tempfile.mkdtemp(prefix=secrets.token_hex(16) + "-"))
    for rel, b64 in packed.items():
        p = (root / rel).resolve()
        if not str(p).startswith(str(root.resolve()) + os.sep):
            raise RuntimeError("a hidden-tree path leaves its copy")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(base64.b64decode(b64))
    os.environ["EVAL_HIDDEN_ROOT"] = str(root)
    os.environ["MINED_DIR"] = str(root / "mined")
    return root


def _load_check(req):
    if req.get("selftest") is not None:  # an inventory fixture: the same selftest list the runner built, by index and name
        import check_kinds
        t = check_kinds.catalog()[int(req["selftest"])]
        if t["name"] != req["name"]:
            raise RuntimeError("the fixture list differs between the runner and the grader child")
        return t["check"]
    if req.get("case"):
        import run  # only for a case: a check given by reference runs without the case modules (they need the hidden trees, unreadable here: A2.30)
        return next(c for c in run.C.CASES if c["id"] == req["case"])["check"]
    mod, _, name = req["ref"].partition(":")
    check = __import__(mod)
    for part in name.split("."):
        check = getattr(check, part)
    return check


def _verdict(check, wd, reply):
    ATTEMPTS.clear()
    try:
        ok, notes = check(Path(wd), reply)
        out = {"ok": bool(ok), "notes": str(notes)[:4000]}
    except BaseException as e:  # noqa: BLE001 - every way of not producing a verdict is reported, never a silent pass
        out = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:300]}"}
    if ATTEMPTS:
        out = {"ok": False, "error": "guard: " + "; ".join(dict.fromkeys(ATTEMPTS))[:300], "attempts": sorted(set(ATTEMPTS))}
    return out


def main():
    raw = sys.stdin.buffer.read()
    nonce, _, body = raw.partition(b"\n")
    req = json.loads(body)
    fd = int(req["fd"])
    os.set_inheritable(fd, False)
    sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I: neither the script dir nor the cwd is on the path
    out = {"ok": False, "notes": "grader child did not finish"}
    try:
        mode = req.get("mode", "check")
        if req.get("legacy"):
            os.environ["EVAL_LEGACY_PROSE"] = "1"
        if req.get("hidden") is not None and mode in ("inspect", "inventory"):
            unpack_hidden(req.pop("hidden"))
        if mode == "inventory":
            guard(req["wd"])
            out = {"results": []}
            for it in req["items"]:
                try:
                    check = _load_check({"selftest": it["idx"], "name": it["name"]})
                except BaseException as e:  # noqa: BLE001
                    out["results"].append({"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"})
                    continue
                r = _verdict(check, it["wd"], it["reply"])
                r["notes"] = str(r.get("notes", ""))[:160]
                out["results"].append(r)
        elif mode == "observe":
            # The leaf's code runs in worker processes this one starts (hard_lib.observe_calls, the unittest runs); this process only gathers observations and
            # returns them. It never imports run: the oracle tree is denied to this leaf. The verdict is computed by the runner from the observations.
            guard(req["wd"], spawn=True)
            import importlib
            case = next(c for c in importlib.import_module(req["module"]).CASES if c["id"] == req["case"])
            out = {"obs": case["check"].observe(Path(req["wd"]), req["spec"], req["reply"])}
        elif mode == "inspect":
            guard(req["wd"])
            out = _verdict(_load_check(req), req["wd"], req["reply"])
        else:
            out = {"ok": False, "error": "unknown mode"} if mode != "check" else None
            if out is None:
                try:
                    ok, notes = _load_check(req)(Path(req["wd"]), req["reply"])
                    out = {"ok": bool(ok), "notes": str(notes)[:4000]}
                except BaseException as e:  # noqa: BLE001
                    out = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:300]}"}
    except BaseException as e:  # noqa: BLE001
        out = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:300]}"}
    payload = json.dumps(out, sort_keys=True)
    mac = hmac.new(nonce, payload.encode(), hashlib.sha256).hexdigest()
    data = f"GRADE {mac} {payload}\n".encode()
    while data:  # a blocking pipe: the runner reads it concurrently, so a long verdict (an inventory batch) is written whole
        data = data[os.write(fd, data):]


if __name__ == "__main__":
    main()
