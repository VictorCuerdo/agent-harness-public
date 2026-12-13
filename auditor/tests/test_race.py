"""A1.8: the in-flight and weekly limits hold across processes. 100 two-process trials per mode, real spawned processes, one data dir each.
A mutant without the lock lets both succeed in nearly every trial; with the lock exactly one does in all of them."""
import datetime as dt
import multiprocessing as mp
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
NOW = dt.datetime(2026, 11, 20, 12, tzinfo=dt.timezone.utc)
H1 = "ab" * 32
TRIALS = 100


def _init():
    sys.path[:0] = [str(HERE), str(HERE.parent)]


def _worker(args):
    data, pid, mode, t_go = args
    import core
    import gates
    ctx = core.Ctx(data, now=NOW)
    p = gates.load_proposals(ctx)[pid]
    while time.time() < t_go:
        pass
    try:
        if mode == "accept":
            ok, _ = gates.auto_accept(ctx, p, H1)
        else:
            gates.mark_applied(ctx, p, [], [], diff_sha256=H1)
            ok = True
    except gates.StateError:
        ok = False
    return ok


def _setup(mode):
    import core
    import gates
    d = Path(tempfile.mkdtemp(prefix="aud-race-"))
    ctx = core.Ctx(d, now=NOW)
    ctx.set_cfg("autonomy", "fence")  # the limits under test only bind in fence mode; a fresh config defaults to propose
    ctx.set_cfg("auto_max_in_flight", 1 if mode == "accept" else 5)
    ctx.set_cfg("auto_max_applies_per_week", 2)
    ids = []
    for i in range(2):
        p = gates.new_proposal(ctx, "PATTERN", f"t{i}", {"k": 4}, fingerprint=f"t{i}")
        p["route"], p["state"] = "auto", ("pending" if mode == "accept" else "experiment")
        p["fence"] = {"inside": True, "diff_sha256": H1, "before": {}, "reasons": [], "paths": [], "lines_changed": 1}
        gates.save_proposal(ctx, p)
        ids.append(p["id"])
    if mode == "apply":  # one apply already inside the week: room for exactly one more
        p = gates.new_proposal(ctx, "PATTERN", "done", {"k": 4}, fingerprint="done")
        p.update(route="auto", state="verified")
        p["history"].append({"ts": core.iso(NOW - dt.timedelta(days=1)), "state": "applied", "note": "x", "by": "executor"})
        gates.save_proposal(ctx, p)
    return str(d), ids


class TwoProcessLimits(unittest.TestCase):
    def run_mode(self, mode):
        ctx = mp.get_context("spawn")
        wins = []
        with ctx.Pool(2, initializer=_init) as pool:
            for _ in range(TRIALS):
                d, ids = _setup(mode)
                t_go = time.time() + 0.05
                res = pool.map(_worker, [(d, i, mode, t_go) for i in ids], chunksize=1)
                wins.append(sum(res))
        return wins

    def test_in_flight_limit_never_overshoots(self):
        wins = self.run_mode("accept")
        self.assertEqual(set(wins), {1}, f"distribution {sorted(set(wins))}")

    def test_weekly_apply_limit_never_overshoots(self):
        wins = self.run_mode("apply")
        self.assertEqual(set(wins), {1}, f"distribution {sorted(set(wins))}")


if __name__ == "__main__":
    unittest.main()
