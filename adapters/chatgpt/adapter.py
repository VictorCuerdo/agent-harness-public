"""ChatGPT adapter: a portable instructions pack, size-checked against ChatGPT's text boxes.

Output {file name: text}, written by the installer to <data home>/dist/chatgpt/ (NOT into the repo: it carries your name):
  custom-instructions-1-about-you.txt       <= 1500 chars  (Settings > Personalization > Custom instructions, box 1)
  custom-instructions-2-how-to-respond.txt  <= 1500 chars  (box 2)
  project-instructions.md                   <= 8000 chars  (a Project's or Custom GPT's instruction field: core + profile)
  user-card.template.md                     your standing preferences, to paste into Memory or a Project file
Limits are ChatGPT's published ones at the time of writing; the build fails loudly if a text exceeds them.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))
from render import render  # noqa: E402

LIMITS = {"custom-instructions-1-about-you.txt": 1500, "custom-instructions-2-how-to-respond.txt": 1500, "project-instructions.md": 8000}


def build(repo, profile, ctx):
    here = Path(__file__).resolve().parent
    repo = Path(repo)
    files = {}
    for name in ("custom-instructions-1-about-you.txt", "custom-instructions-2-how-to-respond.txt", "user-card.template.md"):
        files[name] = render((here / (name + ".tmpl")).read_text(encoding="utf-8"), ctx, name).strip() + "\n"
    summary = render((repo / "profiles" / profile / "chatgpt-summary.md").read_text(encoding="utf-8"), ctx, f"{profile}/chatgpt-summary.md").strip()
    core = (repo / "core" / "engineering-core.md").read_text(encoding="utf-8").strip()
    files["project-instructions.md"] = f"# Instructions for {ctx['user_name']}'s assistant\n\n{summary}\n\n{core}\n"
    for name, limit in LIMITS.items():
        if len(files[name]) > limit:
            raise ValueError(f"{name} is {len(files[name])} chars, limit {limit}")
    return files
