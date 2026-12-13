#!/usr/bin/env python3
"""With/without comparison for researcher.graph from results/graph_metrics.jsonl: python3 graph_report.py [--case SUBSTR]"""
import argparse
import json
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--case", default="researcher.graph")
a = ap.parse_args()
src = __import__("evals_paths").RESULTS / "graph_metrics.jsonl"
rows = [json.loads(l) for l in src.read_text().splitlines() if l.strip()] if src.exists() else []
groups = {}
for r in rows:
    if a.case in r["case"]:
        k = (r["case"].rsplit(".", 1)[0], r["variant"])
        groups.setdefault(k, []).append(r)
m = lambda xs: round(sum(x or 0 for x in xs) / max(len(xs), 1), 3)
print("| case | variant | runs | pass | mean cost $ | mean turns | mean tools | mean grep-like | mean cg calls |\n|---|---|---|---|---|---|---|---|---|")
for (c, v), rs in sorted(groups.items()):
    print(f"| {c} | {v} | {len(rs)} | {sum(bool(r['ok']) for r in rs)}/{len(rs)} | {m([r.get('cost') for r in rs])} | {m([r.get('turns') for r in rs])} | "
          f"{m([r.get('tools') for r in rs])} | {m([r.get('grep') for r in rs])} | {m([r.get('needle') for r in rs])} |")
