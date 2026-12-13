# chatgpt adapter

`adapter.py` builds a paste-ready pack in `<data home>/dist/chatgpt/` (never in the repo: it contains your name):
two Custom-instructions boxes (<= 1500 chars each), `project-instructions.md` (<= 8000 chars: profile summary + engineering core) and a
`user-card.template.md`. Sizes are checked at build time. ChatGPT cannot run the skills, evals or ops: this pack carries the doctrine only.
