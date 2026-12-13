#!/usr/bin/env python3
"""Seeded simulation of the edit rule's FALSE-BETTER rate when the change has NO effect (README, "Level 3": the measured rate at the minimum size).

  sim_edit.py [--trials 2000] [--seed 7]        prints the rate per configuration

Every case has its own pass probability (heterogeneous: `gauss` = N(0.5, 0.2) clipped to [0.02, 0.98], `two-point` = 0.2 or 0.8) and BOTH arms use it, so any
`better` is a false one. The verdict comes from the code that decides: `experiment.analyse_pairs` below EDIT_BOOT_MIN_CASES target cases, `experiment.analyse` on
the by-case rows (the cluster bootstrap over cases) from there. Stdlib only; a trial of the bootstrap path costs ~30 ms."""
import argparse
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import experiment as X  # noqa: E402


def false_better(ncases, reps, trials=2000, seed=7, het="gauss"):
    """Fraction of `trials` null experiments whose edit verdict is `better`."""
    rng = random.Random(seed)
    better = 0
    for _ in range(trials):
        base, cand = [], []
        for u in range(ncases):
            q = min(max(rng.gauss(0.5, 0.2), 0.02), 0.98) if het == "gauss" else rng.choice([0.2, 0.8])
            for _r in range(reps):
                base.append({"case": f"c{u}", "account": "personal", "ok": rng.random() < q, "cost": 1})
                cand.append({"case": f"c{u}", "account": "personal", "ok": rng.random() < q, "cost": 1})
        an = X.analyse_pairs(base, cand) if ncases < X.EDIT_BOOT_MIN_CASES else X.analyse(X.by_case(base), X.by_case(cand), 1)
        better += an["verdict"] == "better"
    return better / trials


# (target cases, repeats): the smallest edit of each path, and the neighbours that matter
CONFIGS = ((1, 10), (2, 6), (4, 3), (X.EDIT_BOOT_MIN_CASES - 1, 2), (X.EDIT_BOOT_MIN_CASES, 1), (X.EDIT_BOOT_MIN_CASES, 3), (X.EDIT_BOOT_MIN_CASES, 10))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--trials", type=int, default=2000)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args(argv)
    print(f"false-better rate under no effect, {a.trials} trials, seed {a.seed}; paired-run McNemar below {X.EDIT_BOOT_MIN_CASES} cases (>= {X.PAIRS_MIN} pairs), bootstrap from there")
    worst = 0.0
    for het in ("gauss", "two-point"):
        for n, reps in CONFIGS:
            if n < X.EDIT_BOOT_MIN_CASES and n * reps < X.PAIRS_MIN:
                continue
            r = false_better(n, reps, a.trials, a.seed, het)
            worst = max(worst, r)
            print(f"  {het:9} cases={n:2} repeats={reps:2}: {r:.4f}", flush=True)
    print(f"worst: {worst:.4f}")
    return 0 if worst <= 0.05 else 1


if __name__ == "__main__":
    sys.exit(main())
