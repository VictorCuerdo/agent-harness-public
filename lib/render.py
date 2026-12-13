"""Template rendering: {{name}} substitution, {{#if key}}...{{/if}} blocks (no nesting), typed JSON templates."""
import json
import re

LANG = {"en": "English", "es": "Spanish", "fr": "French", "de": "German", "it": "Italian", "pt": "Portuguese",
        "nl": "Dutch", "ca": "Catalan", "pl": "Polish", "sv": "Swedish", "ja": "Japanese", "zh": "Chinese"}
_LINE_IF = re.compile(r"^[ \t]*\{\{#if (\w+)\}\}[ \t]*\n(.*?)^[ \t]*\{\{/if\}\}[ \t]*\n", re.S | re.M)
_INLINE_IF = re.compile(r"\{\{#if (\w+)\}\}(.*?)\{\{/if\}\}", re.S)
_VAR = re.compile(r"\{\{\s*(\w+)\s*\}\}")


class RenderError(Exception):
    pass


def render(text, ctx, name="template"):
    def blk(m):
        return m.group(2) if ctx.get(m.group(1)) else ""
    text = _LINE_IF.sub(blk, text)
    text = _INLINE_IF.sub(blk, text)
    missing = sorted({k for k in _VAR.findall(text) if k not in ctx})
    if missing:
        raise RenderError(f"{name}: unknown placeholder(s) {missing}")
    text = _VAR.sub(lambda m: "" if ctx[m.group(1)] is None else str(ctx[m.group(1)]), text)
    return re.sub(r"\n{3,}", "\n\n", text)


def render_json(text, ctx, name="template"):
    """JSON template: a string that is exactly one placeholder takes the typed value; None or "" drops the key/item."""
    def walk(v):
        if isinstance(v, dict):
            out = {}
            for k, x in v.items():
                r = walk(x)
                if r is not _DROP:
                    out[k] = r
            return out
        if isinstance(v, list):
            return [r for r in (walk(x) for x in v) if r is not _DROP]
        if isinstance(v, str):
            m = _VAR.fullmatch(v.strip())
            if m:
                if m.group(1) not in ctx:
                    raise RenderError(f"{name}: unknown placeholder {m.group(1)!r}")
                val = ctx[m.group(1)]
                return _DROP if val in (None, "") else val
            return render(v, ctx, name)
        return v
    return walk(json.loads(text))


_DROP = object()
