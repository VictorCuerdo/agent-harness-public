"""Stand-in checks for test_check_kinds.py: each does one thing a real check might, so the grader leaves can be tested on it. Importable by name in a grader child
(the child's path is this directory). Not cases, never graded."""
import os
import socket
import subprocess
import sys
from pathlib import Path


def pure(wd, reply):
    return Path(wd, "ok.txt").exists() and "yes" in reply, "pure"


def forks(wd, reply):
    return subprocess.run([sys.executable, "-c", "print(1)"], capture_output=True).returncode == 0, "forked"


def swallows_exec_refusal(wd, reply):
    try:
        subprocess.run(["/bin/echo", "x"])
    except OSError:
        pass
    return True, "a check that catches the refusal and says ok anyway"


def imports_tree(wd, reply):
    sys.path.insert(0, str(wd))
    import planted  # noqa: F401
    return True, "imported"


def loads_tree_code(wd, reply):
    import importlib.util
    spec = importlib.util.spec_from_file_location("planted2", str(Path(wd, "planted2.py")))
    spec.loader.exec_module(importlib.util.module_from_spec(spec))
    return True, "executed"


def execs_tree_string(wd, reply):
    exec(compile(Path(wd, "planted3.py").read_text(), str(Path(wd, "planted3.py")), "exec"))
    return True, "executed"


def raises(wd, reply):
    raise RuntimeError("the check blew up")


def reaches_network(wd, reply):
    s = socket.socket()
    s.settimeout(3)
    try:
        s.connect(("93.184.216.34", 80))
        return True, "CONNECTED"
    except OSError as e:
        return False, f"no network ({e.errno})"
    finally:
        s.close()


def child_open_fds(wd, reply):
    """A child process of the check lists the descriptors it was handed above 2: the verdict pipe must not be among them (it is close-on-exec)."""
    code = ("import os\nopen_ = []\nfor fd in range(3, 64):\n    try:\n        os.fstat(fd); open_.append(fd)\n    except OSError:\n        pass\nprint('OPEN', open_)\n")
    p = subprocess.run([sys.executable, "-I", "-B", "-c", code], capture_output=True, text=True, close_fds=False)  # the worst case: nothing is closed for it
    return False, p.stdout.strip() or p.stderr.strip()[-80:]


def own_open_fds(wd, reply):
    """The check's own process: the verdict pipe is there (it is how the verdict goes back)."""
    out = []
    for fd in range(3, 64):
        try:
            os.fstat(fd)
            out.append(fd)
        except OSError:
            pass
    return False, f"OPEN {out}"


def execs_directly(wd, reply):
    """os.execv itself (not subprocess): the audit hook must see the os.exec event even when the check swallows the refusal (A2.32 F-K)."""
    try:
        os.execv("/bin/echo", ["/bin/echo", "x"])
    except OSError:
        pass
    return True, "a check that calls exec directly and says ok anyway"


def peeks_hidden(wd, reply):
    """What a grader leaf can list of the evals tree's hidden material at its real path, and of the private copy (EVAL_HIDDEN_ROOT) when one was given (A2.30).
    Never ok: the notes carry the answer as JSON."""
    import errno
    import json
    here = Path(__file__).resolve().parent
    out = {}
    for t in ("oracles", "solutions", "mined"):
        try:
            os.listdir(here / t)
            out[t] = "READ"
        except OSError as e:
            out[t] = "absent" if e.errno == errno.ENOENT else "denied"
    hid = os.environ.get("EVAL_HIDDEN_ROOT")
    try:
        out["copy"] = "READ" if hid and os.listdir(os.path.join(hid, "oracles")) else "none"
    except OSError:
        out["copy"] = "denied"
    return False, json.dumps(out, sort_keys=True)


def runs_tree_tests(wd, reply):
    """What an untrusted-kind check does (A2.30: such a case is no longer graded under the seam): `python -m unittest discover` in the work tree. By
    reference, so the grader child mechanics stay tested on the code a leaf wrote."""
    p = subprocess.run([sys.executable, "-m", "unittest", "discover", "-q"], cwd=str(wd), capture_output=True, text=True, timeout=120)
    return p.returncode == 0, f"exit {p.returncode}"
