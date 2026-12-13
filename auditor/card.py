"""The inbox card: the only file interactive sessions load. Hard cap (config card_max_chars, default 900), generated, never edited."""
import datetime as dt

import gates
from core import iso, oneline, parse_ts, pct, read_json

CMD = "python3 ~/.agents/auditor/auditor.py"


def _label(p):
    fp = p.get("fingerprint") or p["target"]
    body = fp.split(":", 1)[-1]
    return body.split("|")[0] if fp.startswith(("retry:", "loop:")) else fp


def _names(skills, k=3):
    return ", ".join(skills[:k]) + (f", +{len(skills) - k}" if len(skills) > k else "")


def line(p):
    n, k = p.get("numbers") or {}, p["kind"]
    rate = f"rate {pct(n['p'])}% [{pct(n['lo'])}–{pct(n['hi'])}]" if "lo" in n else ""
    if k == "RETIRE":
        s = p.get("skills") or []
        if "unreferenced" in n:
            body = (f"RETIRE {n['count']} skills idle: {n['unreferenced']} unreferenced (rec park: {_names(s)}), "
                    f"{n['referenced']} referenced (rec keep/review)")
        else:
            body = f"RETIRE {len(s)} skills: 0 uses in {n.get('idle_days_min')} d / {n.get('eligible_cycles_min')} cycles ({_names(s)})"
    elif k == "PATTERN":
        body = f"PATTERN {p['code']} on {_label(p)}: {n.get('sessions')} sessions / {n.get('days')} days, {rate}"
    elif k == "UPDATE":
        body = f"UPDATE {p['target']}: {p['code']} {n.get('sessions')} sessions / {n.get('days')} days, {rate}"
    elif k == "PAPERCUT":
        body = f"PAPERCUT {p['target']}: {n.get('reports')} reports / {n.get('sessions')} sessions / {n.get('days')} days"
    elif k in ("SEAT", "ABLATE", "GRADER"):
        body = n.get("text") or f"{k} {p['target']}"
    elif k == "OVER_CAP":
        low = [x["name"] for x in n.get("lowest_use", [])]
        body = f"OVER_CAP {n.get('count')}/{n.get('skill_cap')} skills, {n.get('desc_bytes')}/{n.get('desc_bytes_cap')} B (lowest use: {_names(low)})"
    elif k == "VERIFY_FAIL":
        a, b = n.get("before") or {}, n.get("after") or {}
        body = f"VERIFY_FAIL of {p['target']}: " + (f"no measured effect [{pct(a.get('lo', 0))}–{pct(a.get('hi', 0))}] vs [{pct(b.get('lo', 0))}–{pct(b.get('hi', 0))}]"
                                                     if a else n.get("reason", ""))
    else:
        body = f"HEALTH {n.get('text', p['target'])}"
    if p["state"] == "accepted":
        body += " (accepted, not applied)"
    return oneline(f"{p['id']} {body}. Rec: {p.get('rec') or 'see show'}. → show {p['id']}")


def eligible(ctx, proposals):
    cfg, now, out = ctx.cfg, ctx.now, []
    for p in proposals.values():
        if p.get("route") == "auto":  # the auto route never asks: it is summarised by the AUTO line and `digest`
            continue
        if p["state"] == "pending":
            a, s = parse_ts(p.get("asked_ts")), parse_ts(p.get("snooze_until"))
            if (a and now - a < dt.timedelta(hours=cfg["ask_cooldown_h"])) or (s and s > now):
                continue
            out.append(p)
        elif p["state"] == "accepted" and (parse_ts(p.get("decided_ts")) or now) <= now - dt.timedelta(hours=cfg["accepted_nag_h"]):
            out.append(p)
    out.sort(key=lambda p: (p["kind"] != "HEALTH", p["created"], p["id"]))
    return out


def auto_line(ctx, proposals):
    """At most one line about the auto route, only when something happened in the last 7 days."""
    a, r, x = gates.week_counts(ctx, proposals)
    return f"AUTO {a} applied, {r} reverted, {x} rejected this week -> auditor.py digest" if a or r or x else ""


def build(ctx, proposals, queue=None, paused=None, health=None):
    cap = ctx.cfg["card_max_chars"]
    head = f"# Auditor inbox (generated {iso(ctx.now)}; generated file, do not edit)"
    if paused:
        return (head + f"\nPAUSED since {oneline(paused, 40)} (python3 ~/.agents/auditor/auditor.py resume)\n")[:cap]
    items = [line(p) for p in eligible(ctx, proposals)]
    h = health or {}
    synth = []
    if h.get("last_error"):
        synth.append(oneline(f"HEALTH run failed ({h.get('consecutive_failures', 1)} in a row): {str(h['last_error'])[:60]}. Rec: check. → status"))
    if h.get("selftest_failed") and not str(h["selftest_failed"]).startswith("fill below floor"):  # fill drift is a HEALTH proposal
        synth.append(oneline(f"HEALTH selftest failed: {str(h['selftest_failed'])[:60]}. Rec: check. → selftest"))
    items = synth + items
    auto = auto_line(ctx, proposals)
    if not items:
        return head + "\nPENDING 0\n" + (auto + "\n" if auto else "")
    queued = len(queue or [])
    hidden = max(0, len(items) - 3)
    shown = items[:3]
    for width in (None, 200, 160, 130, 100, 80, 60):
        txt = _render(head, len(items), shown, hidden + queued, width, auto)
        if len(txt) <= cap:
            return txt
    while shown:  # still too long: move trailing items into "+N queued"
        shown = shown[:-1]
        txt = _render(head, len(items), shown, len(items) - len(shown) + queued, 60, auto)
        if len(txt) <= cap:
            return txt
    return txt[:cap]


def _render(head, n, shown, queued, width, auto=""):
    lines = [head, f"PENDING {n} (run: {CMD} show|asked|decide P-N)"]
    for i, it in enumerate(shown, 1):
        if width and len(it) > width:
            body, sep, tail = it.rpartition(" → ")
            it = body[:max(10, width - len(tail) - 4)] + "…" + sep + tail
        lines.append(f"{i}. {it}")
    if queued:
        lines.append(f"+{queued} queued")
    if auto:
        lines.append(auto)
    return "\n".join(lines) + "\n"
