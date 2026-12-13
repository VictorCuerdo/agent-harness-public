#!/usr/bin/env python3
"""Claude Code status line: model · session cost · today's total · context use.

Reads the status-line JSON on stdin. Keeps the latest cost per session in
<data home>/spend/YYYY-MM-DD-<account>.json (local time; data home from core/hcfg.py,
never inside the repo) so "today" sums every session of this account that showed a
status line. Never fails loudly: on any error it prints what it can.
"""
import datetime as dt
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hcfg  # noqa: E402


def main():
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        data = {}
    model = (data.get("model") or {}).get("display_name") or "?"
    cost = float((data.get("cost") or {}).get("total_cost_usd") or 0)
    ctx = (data.get("context_window") or {}).get("used_percentage")
    sid = data.get("session_id") or "unknown"
    account = hcfg.current_role()
    today = None
    try:
        d = hcfg.data_home() / "spend"
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"{dt.date.today().isoformat()}-{account}.json"
        book = json.loads(f.read_text()) if f.exists() else {}
        book[sid] = max(cost, float(book.get(sid, 0)))
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(book))
        tmp.replace(f)
        today = sum(book.values())
    except (OSError, ValueError):
        pass
    parts = [f"[{model}]", f"session ${cost:.2f}"]
    if today is not None:
        parts.append(f"today ${today:.2f}")
    if ctx is not None:
        parts.append(f"ctx {int(float(ctx))}%")
    print(" · ".join(parts))


if __name__ == "__main__":
    main()
