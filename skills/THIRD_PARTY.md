# Third-party skills (manifest, not copies)

Machine-readable twin: `third_party.json`. Nothing below is vendored in this repo.

| Skill | Source | Pinned commit | Licence | Note |
|---|---|---|---|---|
| impeccable | https://github.com/pbakaus/impeccable | 620ba1f | Apache-2.0 | anti-slop frontend design; lean docs install |
| motion-craft | https://github.com/emilkowalski/skills | da80201 | MIT | UI animation craft; 6 of 8 sub-skills merged |
| web-interface-guidelines | https://github.com/vercel-labs/web-interface-guidelines | 4e799d4 | MIT | rule-per-line web UI checklist |
| taste-study | https://github.com/senlindesign/taste-skill | 6dce223 | none upstream | personal use only; do not redistribute; needs Playwright MCP |
| hallmark | https://github.com/Nutlope/hallmark (confirm) | aeb42fb | MIT | URL was not recorded at install time |
| gpt-taste | https://github.com/Leonxlnx/taste-skill (confirm) | e988add | MIT | GPT/Codex variant of the taste skill |

Install one by hand (transparent clone, no third-party installer):

    git clone <source> /tmp/x && git -C /tmp/x checkout <commit>
    cp -R /tmp/x/<skill folder> ~/.agents/skills/<name>     # keep its LICENSE file
    ln -s ~/.agents/skills/<name> <config_dir>/skills/<name> # only when a task needs it: each one adds a line to every session's skill listing

`ui-stack` and `brand-systems` mention these as optional lenses; they work without them.
Tool dependency: `graph/cg` wraps `codebase-memory-mcp` (MIT). Install it separately and set `CG_BIN`.
`lazy-ladder` is our own distillation of ponytail (DietrichGebert/ponytail, MIT); attribution is kept in the skill.
