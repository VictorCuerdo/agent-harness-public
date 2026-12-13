"""One observation (A2.25): import a module from the work tree copy, make ONE call, print the answer. Started by hard_lib.observe_calls inside the observe leaf,
as `python3 -I -B observe_worker.py` with the request on stdin: {"root", "tmp", "call": {"module", "func", "args", "kwargs", "env", "env_clear"}}. The answer is the
last line `@@OBS@@<json>`: {"returns": value} or {"raises": exception type name}. This process runs the leaf's code; whatever it prints is an answer to a
question whose expected value it cannot read: the oracle is denied to the leaf and the comparison happens in the runner."""
import importlib
import json
import os
import sys

req = json.loads(sys.stdin.read())
call = req["call"]
sys.path.insert(0, req["root"])
os.chdir(req["tmp"])
if call.get("env_clear"):
    os.environ.clear()
os.environ.update(call.get("env") or {})
try:
    fn = getattr(importlib.import_module(call["module"]), call["func"])
    ans = {"returns": fn(*call.get("args", []), **call.get("kwargs", {}))}
    try:
        json.dumps(ans)
    except (TypeError, ValueError):
        ans = {"returns_repr": repr(ans["returns"])[:500]}
except BaseException as e:  # noqa: BLE001 - the exception type is the observation
    ans = {"raises": type(e).__name__}
sys.stdout.write("\n@@OBS@@" + json.dumps(ans) + "\n")
sys.stdout.flush()
