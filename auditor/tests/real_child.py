"""Child half of test_executor_real.py: one executor cycle (or revert cycle) in its own process, killed with a real SIGKILL at a chosen point of the
journalled apply or revert. Not a test module. Fakes for the fence, evals and budget; the CHANGELOG, the skill file and the sealed state are real files
under the temp home the parent passes.
  python3 -B real_child.py <data> <home> <ledger> <cfg-json> <step> <phase>      phase: before|start|acted|done|torn"""
import json
import os
import signal
import sys
from pathlib import Path

data, home, led, cfg, step, phase = sys.argv[1:7]
os.environ.update(AUDITOR_DATA=data, EXECUTOR_HOME=home, EXECUTOR_LEDGER_DIR=led)
os.environ.pop("AUDITOR_EXECUTOR", None)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import exec_fakes as X  # noqa: E402
import core  # noqa: E402
import gates  # noqa: E402
import executor as E  # noqa: E402
import test_executor as T  # noqa: E402

ctx = core.Ctx(Path(data), now=X.NOW, cfg=json.loads(cfg))
ctx.notify = lambda n: None
ff = X.FakeFence()
ff.applied = set(json.loads(os.environ.get("FAKE_APPLIED", "[]")))  # the fake's stand-in for the real fence's sealed record of applies (a file there)
gates.fence = ff
ev = X.FakeEvals(home)
ev.mined_specs = [{"id": "mined.aaaa1111", "source": {"obs_ids": ["o1"]}}]
ex = E.Executor(ctx, home=Path(home), fence_mod=ff, evals=ev, builder=T.builder_edit(), run=X.FakeRun(home), budget=X.FakeBudget(), on_ac=lambda: True,
                out=lambda s: None)


def hook(s, ph):
    if phase == "torn" and (s, "start") == (step, ph):
        real_write = os.write

        def half(fd, b):
            real_write(fd, b[: len(b) // 2])
            os.kill(os.getpid(), signal.SIGKILL)
        os.write = half
    elif (s, ph) == (step, phase):
        os.kill(os.getpid(), signal.SIGKILL)


ex.hook = hook
ex.cycle()
