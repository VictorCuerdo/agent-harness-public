"""A small YAML-subset reader so install.sh needs nothing beyond the Python standard library.

Supported (enough for harness.yaml): nested mappings by indentation, lists of scalars or mappings
("- item", "- key: value" followed by indented keys), inline lists "[a, b]" and "{}", comments ("# ..."
at line start or after whitespace), quoted strings, true/false/null/~, ints, floats.
Not supported: anchors, tags, multi-line scalars, flow mappings with content, tabs for indentation.
Anything outside the subset raises ValueError with the line number instead of guessing.
"""
import re


def _scalar(s, n):
    s = s.strip()
    if s in ("", "~", "null"):
        return None
    if s in ("true", "false"):
        return s == "true"
    if s == "[]":
        return []
    if s == "{}":
        return {}
    if s[0] in "\"'":
        if len(s) < 2 or s[-1] != s[0]:
            raise ValueError(f"line {n}: unterminated string")
        body = s[1:-1]
        return body.replace('\\"', '"').replace("\\\\", "\\") if s[0] == '"' else body.replace("''", "'")
    if s[0] == "[":
        if s[-1] != "]":
            raise ValueError(f"line {n}: unterminated list")
        inner = s[1:-1].strip()
        return [_scalar(x, n) for x in _split_flow(inner, n)] if inner else []
    if s[0] in "{&*!|>":
        raise ValueError(f"line {n}: unsupported YAML construct {s[0]!r}")
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    if re.fullmatch(r"-?\d+\.\d+", s):
        return float(s)
    return s


def _split_flow(s, n):
    out, cur, q = [], "", None
    for ch in s:
        if q:
            cur += ch
            q = None if ch == q else q
        elif ch in "\"'":
            cur += ch
            q = ch
        elif ch == ",":
            out.append(cur)
            cur = ""
        else:
            cur += ch
    if q:
        raise ValueError(f"line {n}: unterminated string in list")
    out.append(cur)
    return [x for x in out if x.strip()]


def _strip_comment(line):
    q = None
    for i, ch in enumerate(line):
        if q:
            q = None if ch == q else q
        elif ch in "\"'":
            q = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i]
    return line


def _tokens(text):
    out = []
    for n, raw in enumerate(text.splitlines(), 1):
        line = _strip_comment(raw).rstrip()
        if not line.strip():
            continue
        if "\t" in line[: len(line) - len(line.lstrip())]:
            raise ValueError(f"line {n}: tab indentation is not supported")
        out.append((n, len(line) - len(line.lstrip(" ")), line.strip()))
    return out


def _key_value(body, n):
    m = re.match(r"""((?:"[^"]*"|'[^']*'|[^:#\s"'][^:#]*?))\s*:(?:\s+(.*))?$""", body)
    if not m:
        raise ValueError(f"line {n}: expected 'key: value', got {body!r}")
    return _scalar(m.group(1), n) if m.group(1)[0] in "\"'" else m.group(1).strip(), m.group(2)


def _block(toks, i, indent):
    """Parse the block starting at toks[i] (indent == `indent`). Returns (value, next index)."""
    if toks[i][2].startswith("- ") or toks[i][2] == "-":
        out = []
        while i < len(toks) and toks[i][1] == indent and (toks[i][2].startswith("- ") or toks[i][2] == "-"):
            n, _, body = toks[i]
            rest = body[1:].strip()
            if not rest:
                if i + 1 < len(toks) and toks[i + 1][1] > indent:
                    v, i = _block(toks, i + 1, toks[i + 1][1])
                    out.append(v)
                else:
                    out.append(None)
                    i += 1
            elif re.match(r"""(?:"[^"]*"|'[^']*'|[^\s:"'\[{][^:]*?)\s*:(\s|$)""", rest) and rest[0] not in "\"'[{":
                # "- key: value" opens a mapping whose further keys sit at indent + 2
                sub = [(n, indent + 2, rest)]
                j = i + 1
                while j < len(toks) and toks[j][1] > indent:
                    sub.append(toks[j])
                    j += 1
                v, _ = _block(sub, 0, indent + 2)
                out.append(v)
                i = j
            else:
                out.append(_scalar(rest, n))
                i += 1
        return out, i
    out = {}
    while i < len(toks) and toks[i][1] == indent:
        n, _, body = toks[i]
        if body.startswith("- "):
            raise ValueError(f"line {n}: list item where a mapping key was expected")
        k, v = _key_value(body, n)
        i += 1
        if v is None or v == "":
            if i < len(toks) and toks[i][1] > indent:
                out[k], i = _block(toks, i, toks[i][1])
            elif i < len(toks) and toks[i][1] == indent and toks[i][2].startswith("- "):
                out[k], i = _block(toks, i, indent)  # "key:" followed by a list at the same indent
            else:
                out[k] = None
        else:
            out[k] = _scalar(v, n)
    if i < len(toks) and toks[i][1] > indent:
        raise ValueError(f"line {toks[i][0]}: unexpected indentation")
    return out, i


def loads(text):
    toks = _tokens(text)
    if not toks:
        return {}
    v, i = _block(toks, 0, toks[0][1])
    if i != len(toks):
        raise ValueError(f"line {toks[i][0]}: unexpected content")
    return v


def load(path):
    with open(path, encoding="utf-8") as f:
        return loads(f.read())
