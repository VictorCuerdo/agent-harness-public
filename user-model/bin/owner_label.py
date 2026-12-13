#!/usr/bin/env python3
"""Owner labelling: the owner labels a stratified sample of his own personal turns, blind, so every labeller can be scored
against him instead of against a stronger model. Local only: nothing is sent anywhere.

  owner_label.py               label the next unlabelled turns (resumable; keys 1-9 = labels, s skip, b back, q quit)
  owner_label.py --report      kappa of every cached labeller vs the owner on the same items, plus the paired bootstrap
                               95% CI of (external labeller - haiku pass-1)
  owner_label.py --selftest    offline check of the session loop and the report on synthetic data

The sample is drawn with label_turns.sample_rows from the personal turns the reference model already labelled (a stable
pool), then shuffled. Only pointers and the chosen label are written (owner_labels.jsonl); the turn text is re-read
from the transcripts at display time. The last row per turn wins, so `back` relabels.
"""
import argparse
import datetime as dt
import json
import random
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import label_turns as lt  # noqa: E402
import umlib  # noqa: E402

OUT = umlib.CODE / "owner_labels.jsonl"
KEYS = {str(i + 1): lab for i, lab in enumerate(lt.LABELS)}
BASE = ("opus", "sonnet")


def pool(ref="opus"):
    """Personal label rows the reference model already labelled: the same items every cached labeller can be scored on."""
    have = {(x["s"], x["t"]) for x in umlib.read_jsonl(umlib.CODE / "validation.jsonl") if x["acct"] == "personal" and x["model"] == ref}
    return [r for r in umlib.read_jsonl(umlib.DATA["personal"] / "labels.jsonl") if (r["s"], r["t"]) in have]


def build_sample(n):
    s = lt.sample_rows(pool(), n)
    random.Random(7).shuffle(s)  # blind order: no hint of the pass-1 label
    return [(r["s"], r["t"]) for r in s]


def contexts(keys):
    want, ctx, seen = {s for s, _ in keys}, {}, set()
    for path, dirname, cfg, acct in lt.all_files():
        if acct == "personal" and path.stem in want:
            for t in lt.extract(path, dirname, cfg, acct, seen):
                if (t["s"], t["t"]) in keys:
                    ctx[(t["s"], t["t"])] = t
    return ctx


def load(path):
    return {(r["s"], r["t"]): r["label"] for r in umlib.read_jsonl(path) if r.get("label") in lt.LABELS}


def key():
    if sys.stdin.isatty():
        import termios
        import tty
        fd = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
        try:
            tty.setraw(fd)
            c = sys.stdin.read(1)
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)
        if c == "\x03":
            raise KeyboardInterrupt
        return c.lower()
    line = sys.stdin.readline()
    return line.strip()[:1].lower() if line else "q"  # piped: one command per line; EOF quits


def show(k, turn, pos, total, done):
    print("\033[2J\033[H" if sys.stdin.isatty() else "\n" + "=" * 70)
    print(f"turn {pos + 1}/{total} to label   ({done} labelled)   keys: 1-9 label, s skip, b back, q quit\n")
    for num, lab in KEYS.items():
        print(f" {num}  {lab:<16} {lt.LABEL_DEFS[lab]}")
    print("\n--- assistant (tail of its previous message) ---\n" + (turn["assistant"] or "(none)"))
    print("\n--- the turn to label ---" + ("   [first turn of the session]" if turn["first"] else "") + "\n" + turn["user"] + "\n")


def session(todo, ctx, owner, out, getkey=key, display=show):
    """Label `todo` in order. Writes each label at once. Returns the number labelled in this session."""
    pos, n = 0, 0
    while 0 <= pos < len(todo):
        k = todo[pos]
        display(k, ctx[k], pos, len(todo), len(owner))
        c = getkey()
        if c == "q":
            break
        if c == "s":
            pos += 1
        elif c == "b":
            pos = max(0, pos - 1)
        elif c in KEYS:
            owner[k] = KEYS[c]
            umlib.append_jsonl(out, [{"acct": "personal", "s": k[0], "t": k[1], "label": KEYS[c], "ts": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}])
            n, pos = n + 1, pos + 1
    return n


def bootstrap_diff(trip, reps=2000, seed=20261122):
    """trip = [(a, b, owner)]. Paired bootstrap of kappa(a, owner) - kappa(b, owner): (point, lo95, hi95)."""
    rnd = random.Random(seed)
    k = lambda ps: lt.kappa(ps, lt.LABELS)  # noqa: E731
    point = k([(a, o) for a, _, o in trip]) - k([(b, o) for _, b, o in trip])
    d = []
    for _ in range(reps):
        s = [trip[rnd.randrange(len(trip))] for _ in trip]
        d.append(k([(a, o) for a, _, o in s]) - k([(b, o) for _, b, o in s]))
    d.sort()
    return round(point, 3), round(d[int(0.025 * reps)], 3), round(d[int(0.975 * reps) - 1], 3)


def labellers():
    out = {}
    for x in umlib.read_jsonl(umlib.CODE / "validation.jsonl"):
        if x["acct"] == "personal":
            out.setdefault(x["model"], {})[(x["s"], x["t"])] = x["label"]
    out["haiku pass-1"] = {(r["s"], r["t"]): r["label"] for r in umlib.read_jsonl(umlib.DATA["personal"] / "labels.jsonl") if r.get("model") == "haiku"}
    return out


def report(owner, labs):
    if not owner:
        print("no owner labels yet: run owner_label.py first")
        return
    print(f"owner-labelled turns: {len(owner)}")
    for name in sorted(labs, key=lambda m: (m not in BASE, m)):
        items = [k for k in owner if k in labs[name]]
        a = lt._agree([(labs[name][k], owner[k]) for k in items])
        print(f"  {name:<16} n={a['n']:<4} kappa={a['kappa']}  raw={a['raw']}")
    base = labs.get("haiku pass-1", {})
    for name in sorted(set(labs) - set(BASE) - {"haiku pass-1"}):
        trip = [(labs[name][k], base[k], owner[k]) for k in owner if k in labs[name] and k in base]
        if len(trip) >= 10:
            p, lo, hi = bootstrap_diff(trip)
            print(f"  {name} minus haiku pass-1 (paired, n={len(trip)}): {p:+.3f}  95% CI [{lo:+.3f}, {hi:+.3f}]")
        else:
            print(f"  {name} minus haiku pass-1: only {len(trip)} common items, no interval")


def _selftest():
    tmp = Path(tempfile.mkdtemp(prefix="owner-selftest-"))
    out = tmp / "o.jsonl"
    keys = [(f"s{i}", i) for i in range(6)]
    ctx = {k: {"assistant": "a", "user": "u", "first": False} for k in keys}
    script = iter(["1", "s", "2", "b", "3", "9", "q"])  # k0 NEW_TASK, skip k1, k2 APPROVE, back, k2 APPROVE_PARTIAL, k3 INFO
    owner = {}
    n = session(keys, ctx, owner, out, getkey=lambda: next(script), display=lambda *a: None)
    ok = [("session labels, skip, back relabels", n == 4 and owner == {keys[0]: "NEW_TASK", keys[2]: "APPROVE_PARTIAL", keys[3]: "INFO"}),
          ("resumable: last row wins", load(out) == owner)]
    rnd = random.Random(3)
    ks = [(f"t{i}", i) for i in range(120)]
    own = {k: rnd.choice(lt.LABELS) for k in ks}
    noisy = lambda p: {k: (v if rnd.random() < p else rnd.choice(lt.LABELS)) for k, v in own.items()}  # noqa: E731
    labs = {"opus": noisy(0.9), "haiku pass-1": noisy(0.6), "x-1": noisy(0.9)}
    p, lo, hi = bootstrap_diff([(labs["x-1"][k], labs["haiku pass-1"][k], own[k]) for k in ks], reps=300)
    ok.append(("bootstrap: better labeller has a positive difference and a sane interval", p > 0.1 and lo < p < hi and lo > -0.2))
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        report(own, labs)
    ok.append(("report lists every labeller and the paired CI", all(m in buf.getvalue() for m in ("opus", "haiku pass-1", "x-1 minus haiku pass-1", "95% CI"))))
    for name, good in ok:
        print(("PASS " if good else "FAIL ") + name)
    return all(g for _, g in ok)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--n", type=int, default=200, help="sample size")
    ap.add_argument("--file", type=Path, default=OUT)
    args = ap.parse_args()
    if args.selftest:
        return 0 if _selftest() else 1
    owner = load(args.file)
    if args.report:
        return report(owner, labellers())
    keys = build_sample(args.n)
    ctx = contexts(set(keys))
    todo = [k for k in keys if k in ctx and k not in owner]
    print(f"sample {len(keys)}, labelled {sum(k in owner for k in keys)}, to do {len(todo)}"
          + (f" ({sum(k not in ctx for k in keys)} turns no longer in the transcripts)" if len(ctx) < len(keys) else ""))
    if not todo:
        return
    try:
        n = session(todo, ctx, owner, args.file)
    except KeyboardInterrupt:
        n = 0
    print(f"\nlabelled {n} this session; {sum(k in owner for k in keys)}/{len(keys)} done. File: {args.file}")


if __name__ == "__main__":
    sys.exit(main())
