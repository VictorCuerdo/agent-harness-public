#!/usr/bin/env python3
"""OPTIONAL: keep the personal and corporate accounts on one knowledge base. Off by default (HARNESS_SHARE_MEMORY=1
in nightly.sh turns it on); never use it when one account is employer-owned, because it copies memory across the line.

Every project memory dir in <personal config>/projects and <corporate config>/projects becomes a symlink to
<data home>/memory/projects/<project>. Idempotent; never deletes a file (same-name conflicts are kept as
<name>.<account>.md; MEMORY.md lines are merged)."""
import filecmp, os, shutil, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))
import hcfg  # noqa: E402

S = str(hcfg.data_home() / "memory" / "projects")
ROOTS = tuple((str(d / "projects"), role) for role, d in hcfg.account_dirs().items())
os.makedirs(S, exist_ok=True)
names = {p for r, _ in ROOTS if os.path.isdir(r) for p in os.listdir(r)
         if not p.startswith("-private") and os.path.isdir(f"{r}/{p}/memory")
         and (os.path.islink(f"{r}/{p}/memory") or os.listdir(f"{r}/{p}/memory"))}
linked = 0
for p in sorted(names):
    dst = f"{S}/{p}"; os.makedirs(dst, exist_ok=True)
    for r, tag in ROOTS:
        src = f"{r}/{p}/memory"
        if os.path.isdir(src) and not os.path.islink(src):
            for f in os.listdir(src):
                s, d = f"{src}/{f}", f"{dst}/{f}"
                if not os.path.exists(d): shutil.copy2(s, d)
                elif filecmp.cmp(s, d, shallow=False): pass
                elif f == "MEMORY.md":
                    have = open(d, encoding="utf-8").read().splitlines()
                    add = [l for l in open(s, encoding="utf-8").read().splitlines() if l.strip() and l not in have]
                    if add: open(d, "a", encoding="utf-8").write("\n" + "\n".join(add) + "\n")
                else:
                    b, e = os.path.splitext(f); shutil.copy2(s, f"{dst}/{b}.{tag}{e}")
            shutil.rmtree(src)
        if os.path.isdir(r) and not os.path.islink(src):
            os.makedirs(f"{r}/{p}", exist_ok=True); os.symlink(dst, src); linked += 1
print(f"shared memory: {len(names)} projects, {linked} new links")
