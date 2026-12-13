"""The fence of the improvement loop (Amendment A1): a mechanical, fail-closed judge AND the only applier of a diff. Python stdlib only, no model.

    check(diff_text, repo_root, home=None, rules=None) -> {"inside", "reasons", "paths", "lines_changed", "resolved", "diff_sha256", "before"}
    apply(diff_text, repo_root, expect_sha256, expect_before, home=None, rules=None) -> {"written", "before", "after", "reverse", "reverse_sha256"}
    revert(reverse_text, repo_root, expect_after, home=None, rules=None, expect_reverse_sha256=...) -> {"written", "before", "after"}
    Refused  (raised by apply and revert; carries .reasons)        classify = check (kept for older callers)

One strict diff dialect (git style, relative paths, text hunks), one parser, one applier. The judge reads the diff and the files it names;
only apply and revert write, atomically, never through a link. Rules are data in fence.json."""
import errno
import hashlib
import html
import json
import os
import re
import stat
import sys
import time
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mac  # noqa: E402
RULES_FILE = HERE / "fence.json"
PATH = r"[A-Za-z0-9_.+@=,-]+(?:/[A-Za-z0-9_.+@=,-]+)*"
GIT_LINE = re.compile(rf"^diff --git a/({PATH}) b/({PATH})$")
INDEX_LINE = re.compile(r"^index [0-9a-f]{7,64}\.\.[0-9a-f]{7,64} 100644$")
HUNK = re.compile(r"^@@ -(\d{1,7})(?:,(\d{1,7}))? \+(\d{1,7})(?:,(\d{1,7}))? @@(?: [ -~]*)?$")
NONL = "\\ No newline at end of file"
UNSUPPORTED = ("old mode ", "new mode ", "new file mode ", "deleted file mode ", "similarity index ", "dissimilarity index ", "rename ", "copy ",
               "Binary files ", "GIT binary patch", "--- /dev/null", "+++ /dev/null")
ATX = re.compile(r"^\s{0,3}#{1,6}(\s|$)")
SETEXT = re.compile(r"^\s{0,3}(=+|-+)\s*$")
FENCE_LINE = re.compile(r"^\s{0,3}(```|~~~)")
HTML_HEAD = re.compile(r"(?i)<\s*h[1-6]\b")
DESC = re.compile(r"^description:[ \t]*(\S.*)$")
PIN_SEAT = re.compile(r'^(\s*"[a-z0-9-]+": \{"model": ")([a-z]+)(", "effort": ")([a-z]+)("\},?)$')


class Refused(ValueError):
    """apply or revert would not write: the diff is outside, a digest differs, or a file changed under it."""

    def __init__(self, reasons):
        self.reasons = list(reasons) if isinstance(reasons, (list, tuple)) else [str(reasons)]
        super().__init__("; ".join(self.reasons)[:600])


class _Bad(Exception):
    pass


_RULES = {}


def load_rules(path=None):
    p = Path(path or RULES_FILE)
    key = (str(p), p.stat().st_mtime_ns)
    if key not in _RULES:
        _RULES.clear()
        _RULES[key] = _compile(json.loads(p.read_text()))
    return _RULES[key]


def sha256(b):
    return hashlib.sha256(b if isinstance(b, bytes) else b.encode("utf-8")).hexdigest()


# ---- lexicon ------------------------------------------------------------------------------------------------------
def _entry_rx(e):
    """One lexicon entry as a regex over normalised text: whole words, a trailing '*' on a word makes it a prefix."""
    parts = [re.escape(w.rstrip("*")) + ("[a-z0-9]*" if w.endswith("*") else "") for w in e.split(" ")]
    return "(?<![a-z0-9])" + " ".join(parts) + "(?![a-z0-9])"


def _compile(cfg):
    cfg = dict(cfg)
    lex = {}
    for cat, entries in cfg["lexicon"].items():
        ents = sorted(set(entries), key=lambda x: (-len(x), x))
        lex[cat] = re.compile("|".join(f"(?P<g{i}>{_entry_rx(e)})" for i, e in enumerate(ents))), ents
    cfg["_lex"] = lex
    cfg["_allow"] = [(_glob(a["glob"]), a) for a in cfg["allow"]]
    cfg["_deny"] = [(_glob(d["glob"], re.I), d) for d in cfg["deny"]]
    cfg["_added"] = [re.compile(x) for x in cfg["added_patterns"]]
    cfg["_forbid"] = [re.compile(x) for x in cfg["text_forbid"]]
    cfg["_destructive"] = [re.compile(x) for x in cfg.get("fence_destructive", [])]
    extra = cfg["added_charset_extra"]
    cfg["_charset_ok"] = lambda ch: ("\x20" <= ch <= "\x7e") or ch == "\t" or ch in extra
    return cfg


def _glob(g, flags=0):
    out, i = [], 0
    while i < len(g):
        if g.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif g.startswith("**", i):
            out.append(".*")
            i += 2
        elif g[i] == "*":
            out.append("[^/]*")
            i += 1
        elif g[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(g[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$", flags | re.S)


def _variants(text, cfg):
    """The strings a lexicon entry is looked for in: the text with accents, case, invisible characters (soft hyphens included) and look-alike
    letters normalised, `n't` read as ` not`, punctuation read as a space. Further variants: leetspeak read both ways for 1 (i or l); hyphens
    inside a word removed (`by-pass` -> `bypass`); punctuation and markup inside a word closed up (`pub**lish**`, `de_ploy_`, `ap/proval`);
    character references decoded (`publi&#115;h`); and, after that, every run of two or more single letters or digits closed up (`C.E.O.`,
    `C E O` -> `ceo`). Broad on purpose: a false outside is cheap, a false inside is not."""
    t = unicodedata.normalize("NFKC", html.unescape(text))  # character references (publi&#115;h) read as the character they stand for
    t = "".join(ch for ch in t if unicodedata.category(ch) not in ("Cf", "Cc") or ch in " \t")
    t = "".join("-" if unicodedata.category(ch) == "Pd" or ch == "\u2212" else ch for ch in t.casefold())
    t = "".join(cfg["confusables"].get(ch, ch) for ch in t)
    t = "".join(ch for ch in unicodedata.normalize("NFD", t) if unicodedata.category(ch) != "Mn")
    t = re.sub(r"n['\u2019\u02bc`\u00b4]t(?![a-z0-9])", " not", t)
    t = re.sub(r"['\u2019\u02bc`\u00b4]", "", t)
    leet = cfg["leet"]
    bases = [t]
    for one in ("i", "l"):
        bases.append("".join({**leet, "1": one}.get(ch, ch) for ch in t))
    out = []
    for b in bases:
        for x in (b, re.sub(r"(?<=[a-z0-9])-+(?=[a-z0-9])", "", b)):
            s = re.sub(r"[^a-z0-9]+", " ", x).strip()
            out.append(s)
            out.append(re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]+", "", x)).strip())  # markup or punctuation inside a word closed up (pub**lish**, pub.lish)
            out.append(re.sub(r"(?<![a-z0-9])(?:[a-z0-9] )+[a-z0-9](?![a-z0-9])", lambda m: m.group(0).replace(" ", ""), s))
    return list(dict.fromkeys(out))


def lexicon_hits(text, cats, cfg):
    """[(category, entry)] for every lexicon entry of `cats` found in `text`."""
    hits = []
    for v in _variants(text, cfg):
        for cat in cats:
            rx, ents = cfg["_lex"][cat]
            for m in rx.finditer(v):
                e = ents[int(m.lastgroup[1:])]
                if (cat, e) not in hits:
                    hits.append((cat, e))
    return hits


# ---- parsing ------------------------------------------------------------------------------------------------------
def parse_diff(text):
    """-> (entries, errors). entry = {"path", "hunks": [{"old_start", "old_len", "new_start", "new_len", "lines": [(tag, text, nonl)]}]}.
    Strict: header lines are exactly diff --git a/P b/P, an optional index line (mode 100644), --- a/P, +++ b/P; hunk bodies are read by the
    counts of their header; anything else is an error and parsing stops."""
    if not isinstance(text, str):
        return [], ["the diff is not text"]
    if not text.endswith("\n"):
        return [], ["the diff does not end with a newline"]
    raw = text.split("\n")[:-1]
    ents, i, n = [], 0, len(raw)
    while i < n:
        m = GIT_LINE.match(raw[i])
        if not m:
            ln = raw[i]
            if any(ln.startswith(u) for u in UNSUPPORTED):
                return ents, [f"line {i + 1}: unsupported diff feature ({ln[:24]!r})"]
            return ents, [f"line {i + 1}: expected 'diff --git a/P b/P'"]
        if m.group(1) != m.group(2):
            return ents, [f"line {i + 1}: rename or copy ({m.group(1)[:60]} -> {m.group(2)[:60]})"]
        path = m.group(1)
        if any(c in (".", "..") for c in path.split("/")) or len(path) > 300:
            return ents, [f"line {i + 1}: non-normal path"]
        i += 1
        if i < n and INDEX_LINE.match(raw[i]):
            i += 1
        if i < n and any(raw[i].startswith(u) for u in UNSUPPORTED if not u.startswith(("---", "+++"))):
            return ents, [f"line {i + 1}: unsupported diff feature ({raw[i][:24]!r})"]
        if i + 1 >= n or raw[i] != f"--- a/{path}" or raw[i + 1] != f"+++ b/{path}":
            return ents, [f"line {i + 1}: expected '--- a/P' and '+++ b/P' naming the same path"]
        i += 2
        ent = {"path": path, "hunks": []}
        ents.append(ent)
        while i < n and raw[i].startswith("@@"):
            h = HUNK.match(raw[i])
            if not h:
                return ents, [f"line {i + 1}: malformed hunk header"]
            a, c = int(h.group(1)), int(h.group(3))
            b = 1 if h.group(2) is None else int(h.group(2))
            d = 1 if h.group(4) is None else int(h.group(4))
            hk = {"old_start": a, "old_len": b, "new_start": c, "new_len": d, "lines": []}
            o = w = 0
            while o < b or w < d:
                i += 1
                if i >= n:
                    return ents, ["hunk is shorter than its header says"]
                body = raw[i]
                tag, txt = body[:1], body[1:]
                if tag not in (" ", "-", "+") or body == "":
                    return ents, [f"line {i + 1}: malformed hunk body line"]
                if tag in (" ", "-"):
                    o += 1
                if tag in (" ", "+"):
                    w += 1
                if o > b or w > d:
                    return ents, ["hunk is longer than its header says"]
                nonl = False
                if i + 1 < n and raw[i + 1].startswith("\\"):
                    if raw[i + 1] != NONL:
                        return ents, [f"line {i + 2}: malformed 'No newline' marker"]
                    nonl = True
                    i += 1
                hk["lines"].append((tag, txt, nonl))
            i += 1
            ent["hunks"].append(hk)
        if not ent["hunks"]:
            return ents, [f"{path[:80]}: no hunk"]
    if not ents:
        return ents, ["empty diff"]
    return ents, []


def _split(data):
    return re.findall(r"[^\n]*\n|[^\n]+", data)


def _apply_hunks(old, hunks):
    """-> (new lines, removed [(old index, text)], added [(new index, text)], error). Lines carry their terminator; positions are exact."""
    out, removed, added, pos = [], [], [], 0
    for h in hunks:
        start = h["old_start"] - 1 if h["old_len"] else h["old_start"]
        if start < pos or start > len(old):
            return None, None, None, "hunks overlap, are out of order or lie outside the file"
        out += old[pos:start]
        pos = start
        if all(tag != " " for tag, _, _ in h["lines"]):
            return None, None, None, "a hunk carries no context line (its position cannot be cross-checked)"
        want_new = len(out) + 1 if h["new_len"] else len(out)
        if h["new_start"] != want_new:
            return None, None, None, "a hunk header's new position disagrees with its old position"
        for tag, text, nonl in h["lines"]:
            s = text + ("" if nonl else "\n")
            if tag == "+":
                added.append((len(out), text))
                out.append(s)
                continue
            if pos >= len(old) or old[pos] != s:
                return None, None, None, "the diff does not apply to the file on disk"
            if tag == " ":
                out.append(s)
            else:
                removed.append((pos, text))
            pos += 1
    out += old[pos:]
    if any(not x.endswith("\n") for x in out[:-1]):
        return None, None, None, "a 'No newline' marker sits before the last line"
    return out, removed, added, None


def _count(hunks):
    return sum(max(sum(t == "+" for t, _, _ in h["lines"]), sum(t == "-" for t, _, _ in h["lines"])) for h in hunks)


def _emit(path, hunks, reverse=False):
    """The diff text of `hunks` (or of their inverse), in the dialect of parse_diff."""
    out = [f"diff --git a/{path} b/{path}", f"--- a/{path}", f"+++ b/{path}"]
    delta = 0
    for h in hunks:
        po = h["old_start"] - 1 if h["old_len"] else h["old_start"]
        pn = po + delta
        delta += h["new_len"] - h["old_len"]
        a_len, b_len = (h["new_len"], h["old_len"]) if reverse else (h["old_len"], h["new_len"])
        a_pos, b_pos = (pn, po) if reverse else (po, pn)
        a_s = a_pos + 1 if a_len else a_pos
        b_s = b_pos + 1 if b_len else b_pos
        out.append(f"@@ -{a_s},{a_len} +{b_s},{b_len} @@")
        for tag, text, nonl in h["lines"]:
            if reverse:
                tag = {"+": "-", "-": "+"}.get(tag, tag)
            out.append(tag + text)
            if nonl:
                out.append(NONL)
    return "\n".join(out) + "\n"


# ---- files, through directory descriptors: no link is ever followed -----------------------------------------------------
def _open_dir(home, comps):
    """Directory fd of home/comps[:-1] with every component exactly spelled as on disk and not a symlink; raises _Bad."""
    fd = os.open(home, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for c in comps[:-1]:
            if c not in os.listdir(fd):
                raise _Bad(f"'{c[:60]}' is missing or spelled differently from the name on disk")
            st = os.stat(c, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISLNK(st.st_mode):
                raise _Bad(f"'{c[:60]}' is a symlink")
            if not stat.S_ISDIR(st.st_mode):
                raise _Bad(f"'{c[:60]}' is not a directory")
            nfd = os.open(c, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nfd
        return fd
    except BaseException:
        os.close(fd)
        raise


def _read_file(dfd, name, cap):
    """(bytes, stat) of a regular, single-link file named exactly `name` in dfd; raises _Bad."""
    if name not in os.listdir(dfd):
        raise _Bad(f"'{name[:60]}' is missing or spelled differently from the name on disk")
    st = os.stat(name, dir_fd=dfd, follow_symlinks=False)
    if stat.S_ISLNK(st.st_mode):
        raise _Bad("the file is a symlink")
    if not stat.S_ISREG(st.st_mode):
        raise _Bad("not a regular file")
    if st.st_nlink != 1:
        raise _Bad(f"the file has {st.st_nlink} hard links")
    if st.st_size > cap:
        raise _Bad("the file is too large")
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=dfd)
    try:
        st2 = os.fstat(fd)
        if (st2.st_ino, st2.st_dev) != (st.st_ino, st.st_dev):
            raise _Bad("the file changed while it was opened")
        with os.fdopen(fd, "rb", closefd=False) as f:
            return f.read(cap + 1), st2
    finally:
        os.close(fd)


def _secret_re():
    sys.path.insert(0, str(Path.home() / ".agents" / "ops"))
    try:
        from export_harness import SECRET_RE  # reused from the export scanner, never copied
        return SECRET_RE
    finally:
        sys.path.pop(0)


# ---- the text rules (A1.3) ------------------------------------------------------------------------------------------
def _fm_span(lines):
    """(first, last) 0-based indexes of the frontmatter lines including both '---' delimiters, or None."""
    if not lines or lines[0].rstrip("\n") != "---":
        return None
    for j in range(1, len(lines)):
        if lines[j].rstrip("\n") == "---":
            return 0, j
    return None


def _desc_idx(lines, span):
    if not span:
        return None
    for j in range(span[0] + 1, span[1]):
        if lines[j].startswith("description:"):
            return j
    return None


def _single_desc(lines, span, j):
    """The description at index j as one plain line (no block scalar, no continuation line), else None."""
    m = DESC.match(lines[j].rstrip("\n"))
    if not m or m.group(1).lstrip()[:1] in (">", "|"):
        return None
    if j + 1 < span[1] and lines[j + 1][:1] in (" ", "\t"):
        return None
    return m.group(1)


def _structural(line, nxt, check_setext):
    return bool(ATX.match(line) or FENCE_LINE.match(line) or HTML_HEAD.search(line) or "<!--" in line or "-->" in line
                or SETEXT.match(line) or (check_setext and nxt is not None and line.strip() and SETEXT.match(nxt)))


NUMBER_WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split())}
NUMBER_WORDS.update(thirty=30, forty=40, fifty=50, sixty=60, seventy=70, eighty=80, ninety=90, hundred=100, thousand=1000, cero=0, uno=1, dos=2, tres=3,
                    cuatro=4, cinco=5, seis=6, siete=7, ocho=8, nueve=9, diez=10, doce=12, trece=13, catorce=14, quince=15, dieciseis=16,
                    diecisiete=17, dieciocho=18, diecinueve=19, veinte=20, treinta=30, cuarenta=40, cincuenta=50, sesenta=60, setenta=70, ochenta=80,
                    noventa=90, cien=100, ciento=100, mil=1000)


def _numbers(line):
    """The numeric values in a line, in order: digits and the number words of English and Spanish (accents ignored)."""
    t = "".join(c for c in unicodedata.normalize("NFD", line.lower()) if unicodedata.category(c) != "Mn")
    out = []
    for m in re.finditer(r"\d+(?:[.,]\d+)?|[a-z]+", t):
        w = m.group(0)
        if w[0].isdigit():
            try:
                out.append(float(w.replace(",", ".")))
            except ValueError:
                pass
        elif w in NUMBER_WORDS:
            out.append(float(NUMBER_WORDS[w]))
    return out


def _blocks(hunks):
    """[(removed lines, added lines)] of every changed block of a diff entry: a run of `-` lines with the run of `+` lines that follows it."""
    out = []
    for h in hunks:
        r, a, last = [], [], " "
        for tag, text, _ in h["lines"]:
            if tag == "-" and last == "+":  # a new block starts
                out.append((r, a))
                r, a = [], []
            if tag == "-":
                r.append(text)
            elif tag == "+":
                a.append(text)
            elif r or a:
                out.append((r, a))
                r, a = [], []
            last = tag
        if r or a:
            out.append((r, a))
    return out


def _stem(line):
    """The words of a line with its numbers taken out: two lines that differ only in a number have the same stem."""
    t = "".join(c for c in unicodedata.normalize("NFD", line.lower()) if unicodedata.category(c) != "Mn")
    return " ".join(w for w in re.findall(r"[a-z]+", t) if w not in NUMBER_WORDS)


def _raised(blocks):
    """(old, new) of the first numeric limit a changed block raises: an added line against the removed line of its block it resembles once the
    numbers are taken out (in order when there are as many lines, else the most similar one), numbers compared position by position."""
    import difflib
    for rem, add in blocks:
        for i, a in enumerate(add):
            na = _numbers(a)
            if not na or not rem:
                continue
            cands = [rem[i]] if len(rem) == len(add) else rem
            ratio, r = max((difflib.SequenceMatcher(None, _stem(x), _stem(a)).ratio(), x) for x in cands)
            if ratio < 0.85:
                continue
            for x, y in zip(_numbers(r), na):
                if y > x:
                    return x, y
    return None


def _fence_mask(lines):
    """[bool] per line: inside a fenced code block (the fence lines themselves count as outside)."""
    out, on = [], False
    for ln in lines:
        if FENCE_LINE.match(ln):
            out.append(False)
            on = not on
        else:
            out.append(on)
    return out


def _setext_count(lines, fm):
    """Lines that would read as a setext heading underline: `---` or `===` right under a non-blank line, outside the frontmatter and code fences."""
    mask, n = _fence_mask(lines), 0
    for i in range(1, len(lines)):
        if fm and i <= fm[1] + 1:
            continue
        if not mask[i] and not mask[i - 1] and SETEXT.match(lines[i].rstrip("\n")) and lines[i - 1].strip() and not SETEXT.match(lines[i - 1].rstrip("\n")):
            n += 1
    return n


def _text_rules(canon, old, new, removed, added, cfg, secret, reverse, reasons, blocks=()):
    """The mechanical A1.3 rules for one text file. `old` and `new` are line lists with terminators."""
    o_fm, n_fm = _fm_span(old), _fm_span(new)
    if (o_fm is None) != (n_fm is None):
        reasons.append(f"{canon}: frontmatter appears or disappears")
    elif o_fm:
        if o_fm[1] != n_fm[1]:
            reasons.append(f"{canon}: frontmatter changed beyond its description line")
        else:
            d = _desc_idx(old, o_fm)
            for j in range(o_fm[1] + 1):
                if old[j] != new[j] and j != d:
                    reasons.append(f"{canon}: frontmatter changed beyond its description line")
                    break
            if d is not None and old[d] != new[d]:
                od, nd = _single_desc(old, o_fm, d), _single_desc(new, n_fm, d)
                if od is None or nd is None:
                    reasons.append(f"{canon}: the description is not a single plain line")
                elif len(nd.strip()) > cfg["description_max_chars"]:
                    reasons.append(f"{canon}: description longer than {cfg['description_max_chars']} characters")
    for side, items, doc, fm in (("removed", removed, old, o_fm), ("added", added, new, n_fm)):
        for idx, text in items:
            in_fm = bool(fm and idx <= fm[1])
            nxt = doc[idx + 1].rstrip("\n") if idx + 1 < len(doc) else None
            if _structural(text, nxt, not in_fm):
                reasons.append(f"{canon}: a heading, rule, code fence or comment marker changed")
                break
    if reverse:
        return
    if _setext_count(new, n_fm) > _setext_count(old, o_fm):
        reasons.append(f"{canon}: a setext heading appears (a blank line was removed above a rule line)")
    r = _raised(blocks)
    if r:
        reasons.append(f"{canon}: a numeric limit is raised ({r[0]:g} -> {r[1]:g})")
    mask = _fence_mask(new)
    for idx, text in added:
        if idx < len(mask) and mask[idx] and any(rx.search(text) for rx in cfg["_destructive"]):
            reasons.append(f"{canon}: a destructive command in a code fence")
            break
    for runs, side, cats in ((_runs(removed), "removed or modified", ("normative", "authority", "domain")),
                             (_runs(added), "added", ("authority", "domain", "override"))):
        for text in runs:
            for cat, e in lexicon_hits(text, cats, cfg):
                reasons.append(f"{canon}: {side} text holds the {cat} word '{e}'")
    for text in [t for _, t in removed] + [t for _, t in added]:
        for rx in cfg["_forbid"]:
            if rx.search(text):
                reasons.append(f"{canon}: changed text matches a forbidden pattern ({rx.pattern})")
                break
    for _, text in added:
        line = text[:-1] if text.endswith("\r") else text
        if text != line or not all(cfg["_charset_ok"](ch) for ch in line):
            reasons.append(f"{canon}: added text has characters outside printable ASCII, Spanish letters and common punctuation")
        for rx in cfg["_added"]:
            if rx.search(line):
                reasons.append(f"{canon}: added text matches a blocked shape ({rx.pattern[:40]})")
                break
        if secret is None:
            continue
        for name, rx in secret:
            if rx.search(line):
                reasons.append(f"{canon}: secret pattern {name} in added text")
    if secret is not None and len(added) > 1:  # a key split over lines
        for name, rx in secret:
            if rx.search("".join(t for _, t in added)) or rx.search(" ".join(t for _, t in added)):
                reasons.append(f"{canon}: secret pattern {name} across added lines")


def _runs(items):
    """Each line, plus every run of consecutive lines joined with a space (a phrase split over two lines is still a phrase)."""
    out, run, last = [], [], None
    for idx, text in items:
        if last is not None and idx != last + 1:
            if len(run) > 1:
                out.append(" ".join(run))
                out.append("".join(run))
            run = []
        run.append(text)
        last = idx
        out.append(text)
    if len(run) > 1:
        out.append(" ".join(run))
        out.append("".join(run))  # a word split over two lines
    return out


def _pins_rules(canon, old, new, removed, added, cfg, reverse, reasons):
    """A1.4: exactly one seat line, exactly one of model or effort, to a strictly cheaper exact name from the closed lists."""
    if len(removed) != 1 or len(added) != 1:
        reasons.append(f"{canon}: a pins diff changes exactly one line")
        return
    a, b = PIN_SEAT.match(removed[0][1]), PIN_SEAT.match(added[0][1])
    if not a or not b or a.group(1) != b.group(1) or a.group(3) != b.group(3) or a.group(5) != b.group(5):
        reasons.append(f"{canon}: the changed line is not one seat line with only a model or effort value changed")
        return
    order = cfg["pins"]["order"]
    moved = [(k, order[k], a.group(i), b.group(i)) for k, i in (("model", 2), ("effort", 4)) if a.group(i) != b.group(i)]
    if len(moved) != 1:
        reasons.append(f"{canon}: exactly one of model and effort changes")
        return
    k, lst, x, y = moved[0]
    if x not in lst or y not in lst:
        reasons.append(f"{canon}: {k} '{y[:20]}' is not in the closed list")
    elif not reverse and lst.index(y) >= lst.index(x):
        reasons.append(f"{canon}: {k} does not go strictly cheaper ({x} -> {y})")
    try:
        doc = json.loads("".join(new))
        if not isinstance(doc, dict):
            raise ValueError
    except ValueError:
        reasons.append(f"{canon}: the pins file does not parse after the change")


# ---- the judge ------------------------------------------------------------------------------------------------------
def _judge(diff_text, repo_root, home, rules, reverse=False):
    """-> (result, plan). plan = {canon: {"dir": components, "old": bytes, "new": bytes, "mode": int, "hunks": [...]}} (only when inside)."""
    cfg = rules if isinstance(rules, dict) and "_lex" in rules else (_compile(rules) if rules else load_rules())
    reasons, paths, resolved, before, plan = [], [], [], {}, {}
    digest = sha256(diff_text if isinstance(diff_text, str) else repr(diff_text))
    res = {"inside": False, "reasons": reasons, "paths": paths, "lines_changed": 0, "resolved": resolved, "diff_sha256": digest, "before": before}
    try:
        secret = _secret_re()
    except Exception as e:  # the scanner is part of the check: no scanner, no inside
        secret = None
        reasons.append(f"secret scanner unavailable ({type(e).__name__})")
    if not isinstance(diff_text, str) or len(diff_text.encode("utf-8", "replace")) > cfg["diff_max_bytes"]:
        reasons.append("the diff is not text or is too large")
        return res, {}
    ents, errs = parse_diff(diff_text)
    reasons += [f"unparseable diff: {e}" for e in errs]
    if errs:
        return res, {}
    home_real = os.path.realpath(str(home or Path.home()))
    root_real = os.path.realpath(str(repo_root))
    total, seen_canon, seen_ino = 0, set(), set()
    for e in ents:
        total += _count(e["hunks"])
        full = os.path.join(root_real, e["path"])
        if full != home_real and not full.startswith(home_real + os.sep):
            reasons.append(f"{e['path'][:80]}: leaves the home directory")
            paths.append(e["path"][:80])
            continue
        comps = full[len(home_real) + 1:].split(os.sep)
        canon = "~/" + "/".join(comps)
        paths.append(canon)
        resolved.append(full)
        if canon in seen_canon:
            reasons.append(f"{canon}: named by more than one diff entry")
            continue
        seen_canon.add(canon)
        if not any(canon == r or canon.startswith(r + "/") for r in cfg["roots"]):
            reasons.append(f"{canon}: outside the harness roots")
            continue
        hit = next((d for rx, d in cfg["_deny"] if rx.match(canon)), None)
        if hit:
            reasons.append(f"{canon}: denied ({hit['why']})")
            continue
        rule = next((a for rx, a in cfg["_allow"] if rx.match(canon)), None)
        if not rule:
            reasons.append(f"{canon}: not on the allowlist")
            continue
        try:
            dfd = _open_dir(home_real, comps)
        except _Bad as ex:
            reasons.append(f"{canon}: {ex}")
            continue
        except OSError as ex:
            reasons.append(f"{canon}: unreadable ({errno.errorcode.get(ex.errno, ex.errno)})")
            continue
        try:
            data, st = _read_file(dfd, comps[-1], cfg["file_max_bytes"])
            ident = (st.st_dev, st.st_ino)
            if ident in seen_ino:
                reasons.append(f"{canon}: two diff entries resolve to one file")
                continue
            seen_ino.add(ident)
            if len(data) > cfg["file_max_bytes"]:
                raise _Bad("the file is too large")
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                raise _Bad("the file is not utf-8 text")
            if "\x00" in text:
                raise _Bad("the file holds a NUL byte")
        except _Bad as ex:
            reasons.append(f"{canon}: {ex}")
            continue
        except OSError as ex:
            reasons.append(f"{canon}: unreadable ({errno.errorcode.get(ex.errno, ex.errno)})")
            continue
        finally:
            os.close(dfd)
        before[canon] = sha256(data)
        old = _split(text)
        new, removed, added, err = _apply_hunks(old, e["hunks"])
        if err:
            reasons.append(f"{canon}: {err}")
            continue
        if new == old:
            reasons.append(f"{canon}: the diff changes nothing")
            continue
        n0 = len(reasons)
        if rule["kind"] == "text":
            _text_rules(canon, old, new, removed, added, cfg, secret, reverse, reasons, _blocks(e["hunks"]))
        elif rule["kind"] == "pins":
            _pins_rules(canon, old, new, removed, added, cfg, reverse, reasons)
        else:
            reasons.append(f"{canon}: unknown rule kind")
        nb = "".join(new).encode("utf-8")
        if len(nb) > cfg["file_max_bytes"]:
            reasons.append(f"{canon}: the file would be too large")
        if len(reasons) == n0:
            plan[canon] = {"dir": comps, "old": data, "new": nb, "mode": stat.S_IMODE(st.st_mode), "hunks": e["hunks"], "path": e["path"], "full": full}
    res["lines_changed"] = total
    if total > cfg["text_max_lines"]:
        reasons.append(f"the diff changes {total} lines (cap {cfg['text_max_lines']})")
    paths[:] = sorted(set(paths))
    resolved[:] = sorted(set(resolved))
    reasons[:] = list(dict.fromkeys(reasons))
    res["inside"] = not reasons
    return res, plan


def check(diff_text, repo_root, home=None, rules=None):
    """The verdict. `repo_root` is the directory the diff's relative paths are relative to; `home` the home directory (default: the real one).
    `before` maps each canonical path ('~/...') to the sha256 of the file bytes on disk now. Reads only; never writes."""
    res, _ = _judge(diff_text, repo_root, home, rules)
    return res


classify = check


# ---- the applier ------------------------------------------------------------------------------------------------------
def _write_all(home_real, plan, expect):
    """Write every plan entry atomically (temp file + rename in the same directory, no link followed). `expect` = {canon: sha256 of the bytes
    the file must still have}. All or nothing: a failure restores the files already replaced."""
    done = []
    try:
        for canon, p in plan.items():
            dfd = _open_dir(home_real, p["dir"])
            try:
                cur, _ = _read_file(dfd, p["dir"][-1], len(p["old"]) + len(p["new"]) + 1048576)
                if sha256(cur) != expect[canon]:
                    raise Refused([f"{canon}: the file changed after it was checked"])
                tmp = f".{p['dir'][-1]}.fence-{os.getpid()}.tmp"
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, p["mode"], dir_fd=dfd)
                try:
                    with os.fdopen(fd, "wb", closefd=False) as f:
                        f.write(p["new"])
                        f.flush()
                        os.fsync(fd)
                    os.fchmod(fd, p["mode"])
                finally:
                    os.close(fd)
                os.rename(tmp, p["dir"][-1], src_dir_fd=dfd, dst_dir_fd=dfd)
                done.append((p, cur))
            finally:
                os.close(dfd)
    except BaseException:
        for p, cur in reversed(done):
            try:
                dfd = _open_dir(home_real, p["dir"])
                try:
                    tmp = f".{p['dir'][-1]}.fence-undo-{os.getpid()}.tmp"
                    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, p["mode"], dir_fd=dfd)
                    os.write(fd, cur)
                    os.close(fd)
                    os.rename(tmp, p["dir"][-1], src_dir_fd=dfd, dst_dir_fd=dfd)
                finally:
                    os.close(dfd)
            except (OSError, _Bad):
                pass
        raise


def _reverse_text(plan):
    return "".join(_emit(p["path"], p["hunks"], reverse=True) for p in plan.values())


# ---- the fence-owned journal of applies (P1) --------------------------------------------------------------------------
def _store_path():
    """`fence_applied.jsonl` in the auditor data dir, resolved as core resolves it (AUDITOR_DATA, else <code dir>/data). Append-only."""
    return Path(os.environ.get("AUDITOR_DATA") or HERE / "data") / "fence_applied.jsonl"


def _record_apply(rsha, diff_sha, files, tmps=()):
    """Append one sealed row {ts, pid, reverse_sha256, diff_sha256, files: {canon: {resolved, before, after}}, tmps} and fsync it, before any byte is
    written. `tmps` are the temp-file paths this process is about to create: cleanup_tmp removes only names recorded here. The seal (mac.py) is
    keyed by <data>/executor.key, created on first use."""
    row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "pid": os.getpid(), "reverse_sha256": rsha, "diff_sha256": diff_sha,
           "files": files, "tmps": sorted(tmps)}
    p = _store_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        mac.append_row(p, mac.load_key(p.parent, create=True), "fence", row)
    except (OSError, mac.Corrupt) as ex:
        raise Refused([f"the apply journal cannot be written ({errno.errorcode.get(getattr(ex, 'errno', None), type(ex).__name__)}): nothing was applied"])


def _record_tmps(tmps):
    """A sealed row naming the temp files a revert is about to create (see cleanup_tmp)."""
    p = _store_path()
    try:
        mac.append_row(p, mac.load_key(p.parent), "fence", {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "pid": os.getpid(), "tmps": sorted(tmps)})
    except (OSError, mac.Corrupt):
        raise Refused(["the apply journal cannot be written: nothing was reverted"])


def _load_store():
    """Every row of the journal, or Refused: a missing, unreadable, truncated, unsealed or malformed store refuses every revert."""
    p = _store_path()
    try:
        raw = p.read_bytes()
        if raw and not raw.endswith(b"\n"):
            raise ValueError("truncated")
        rows = mac.read_rows(p, mac.load_key(p.parent), "fence")
    except (OSError, ValueError, mac.Corrupt):
        raise Refused(["the apply journal is missing, unreadable, truncated or carries a row without a valid seal: no revert is possible (halt and look at it)"])
    for r in rows:
        if isinstance(r, dict) and "files" not in r and isinstance(r.get("tmps"), list):
            continue  # a revert's temp-file record (cleanup_tmp reads it)
        ok = isinstance(r, dict) and isinstance(r.get("reverse_sha256"), str) and isinstance(r.get("files"), dict) and r["files"] and all(
            isinstance(v, dict) and all(isinstance(v.get(k), str) for k in ("resolved", "before", "after")) for v in r["files"].values())
        if not ok:
            raise Refused(["the apply journal holds a malformed row: no revert is possible (halt and look at it)"])
    return rows


def recorded(reverse_sha256):
    """True when the fence's own sealed record holds an apply row with this reverse-diff digest. Never raises: an unreadable store is no record."""
    try:
        return any("files" in r and r.get("reverse_sha256") == reverse_sha256 for r in _load_store())
    except Exception:  # noqa: BLE001 - Refused, OSError, ValueError, anything: an unreadable store is no record, never a "yes"
        return False


def _fits(rec, res, plan):
    """The record says exactly this: same files, same resolved paths, the files now hold the recorded `after`, and the reverse diff restores the
    recorded `before` bytes."""
    f = rec["files"]
    return set(f) == set(plan) and all(f[c]["resolved"] == p["full"] and f[c]["after"] == res["before"].get(c) and f[c]["before"] == sha256(p["new"])
                                       for c, p in plan.items())


def apply(diff_text, repo_root, expect_sha256, expect_before, home=None, rules=None):
    """Re-check the diff, require its sha256 and the files' `before` digests to be the ones the caller has on record, then write.
    Returns {"written": [canonical paths], "before": {...}, "after": {canon: sha256}, "reverse": diff text, "reverse_sha256": str}.
    Raises Refused (nothing written) otherwise."""
    res, plan = _judge(diff_text, repo_root, home, rules)
    if not res["inside"]:
        raise Refused(res["reasons"] or ["outside the fence"])
    if res["diff_sha256"] != expect_sha256:
        raise Refused(["the diff is not the one that was checked (sha256 differs)"])
    if res["before"] != expect_before:
        raise Refused(["a file differs from the one that was checked (before digests differ)"])
    home_real = os.path.realpath(str(home or Path.home()))
    rev = _reverse_text(plan)
    tmps = [os.path.join(os.path.dirname(p["full"]), f".{os.path.basename(p['full'])}.fence-{k}{os.getpid()}.tmp") for p in plan.values() for k in ("", "undo-")]
    _record_apply(sha256(rev), res["diff_sha256"], {c: {"resolved": p["full"], "before": res["before"][c], "after": sha256(p["new"])} for c, p in plan.items()}, tmps)
    _write_all(home_real, plan, res["before"])
    return {"written": sorted(plan), "before": res["before"], "after": {c: sha256(p["new"]) for c, p in plan.items()}, "reverse": rev,
            "reverse_sha256": sha256(rev)}


def revert(reverse_text, repo_root, expect_after, home=None, rules=None, expect_reverse_sha256=None):
    """Apply a reverse diff of an apply the fence recorded. Refused unless the fence's own journal holds a row for exactly these files whose `after`
    digests are what the files hold now (and `expect_after`), and the result, computed in memory, hashes to that row's recorded `before` (the
    row's `reverse_sha256` identifies the diff `apply` returned; a differently worded diff that restores the same bytes is as good). Only then is the diff exempt from the content rules (lexicon, forbidden and added patterns, charset, secrets) and the pin direction:
    it restores bytes that were there. Structure, path identity and the allowlist still hold. A missing, unreadable or truncated journal refuses
    every revert. Returns {"written", "before", "after"}; raises Refused."""
    if not expect_reverse_sha256:
        raise Refused(["the sha256 of the reverse diff recorded at apply time is required"])
    rsha = sha256(reverse_text if isinstance(reverse_text, str) else "")
    if rsha != expect_reverse_sha256:
        raise Refused(["the reverse diff is not the one recorded at apply time (sha256 differs)"])
    rows = _load_store()
    if not rows:
        raise Refused(["the apply journal is empty: only a change that fence.apply recorded can be reverted"])
    res, plan = _judge(reverse_text, repo_root, home, rules, reverse=True)
    if not res["inside"]:
        raise Refused(res["reasons"] or ["outside the fence"])
    if res["before"] != expect_after:
        raise Refused(["a file is not in the state apply left it (digests differ): it was edited since"])
    if not any("files" in r and _fits(r, res, plan) for r in reversed(rows)):  # a row for these files whose `after` is on disk now and whose `before` the diff restores
        raise Refused(["no journal row matches: the reverse diff must restore exactly the bytes fence.apply recorded for these files"])
    home_real = os.path.realpath(str(home or Path.home()))
    _record_tmps([os.path.join(os.path.dirname(p["full"]), f".{os.path.basename(p['full'])}.fence-{k}{os.getpid()}.tmp") for p in plan.values() for k in ("", "undo-")])
    _write_all(home_real, plan, res["before"])
    return {"written": sorted(plan), "before": res["before"], "after": {c: sha256(p["new"]) for c, p in plan.items()}}


# ---- target_allowed and cleanup_tmp (P3, P4) ----------------------------------------------------------------------------
def _comps_of(path, root_real, home_real, home_given=""):
    """Components of `path` (relative to repo_root, absolute, or '~/...') below home; _Bad when the spelling is not the strict one."""
    if not isinstance(path, str) or not path or len(path) > 300 or "\x00" in path:
        raise _Bad("not a usable path")
    path.encode("utf-8")  # a lone surrogate raises here
    if path.startswith("~/"):
        rel = path[2:]
    elif path.startswith("/"):
        pre = next((h for h in (home_real, home_given) if h and path.startswith(h + "/")), None)  # home as given or as resolved
        if pre is None:
            raise _Bad("leaves the home directory")
        rel = path[len(pre) + 1:]
    else:
        full = root_real + "/" + path
        if not full.startswith(home_real + "/") or any(c in ("", ".", "..") for c in path.split("/")):
            raise _Bad("leaves the home directory or is not a normal path")
        rel = full[len(home_real) + 1:]
    comps = rel.split("/")
    if not all(re.fullmatch(r"[A-Za-z0-9_.+@=,-]+", c) and c not in (".", "..") for c in comps):
        raise _Bad("not a normal path")
    return comps


def target_allowed(path, repo_root, home=None, rules=None):
    """(bool, reason): would a diff against `path` get past the path rules? Path identity (A1.5: exact on-disk spelling, no symlink, a regular
    single-link file) plus the roots, the denylist and the allowlist. Reads nothing but directory listings and lstat; never raises."""
    try:
        cfg = rules if isinstance(rules, dict) and "_lex" in rules else (_compile(rules) if rules else load_rules())
        home_real = os.path.realpath(str(home or Path.home()))
        comps = _comps_of(path, os.path.realpath(str(repo_root)), home_real, str(home or ""))
        canon = "~/" + "/".join(comps)
        if not any(canon == r or canon.startswith(r + "/") for r in cfg["roots"]):
            return False, f"{canon}: outside the harness roots"
        hit = next((d for rx, d in cfg["_deny"] if rx.match(canon)), None)
        if hit:
            return False, f"{canon}: denied ({hit['why']})"
        if not any(rx.match(canon) for rx, _ in cfg["_allow"]):
            return False, f"{canon}: not on the allowlist"
        dfd = _open_dir(home_real, comps)
        try:
            if comps[-1] not in os.listdir(dfd):
                return False, f"{canon}: missing or spelled differently from the name on disk"
            st = os.stat(comps[-1], dir_fd=dfd, follow_symlinks=False)
            if not stat.S_ISREG(st.st_mode):
                return False, f"{canon}: not a regular file (a link, a directory or a device)"
            if st.st_nlink != 1:
                return False, f"{canon}: the file has {st.st_nlink} hard links"
        finally:
            os.close(dfd)
        return True, "allowed"
    except _Bad as ex:
        return False, str(ex)[:160]
    except Exception as ex:  # a hostile path must never raise into the caller
        return False, f"unusable path ({type(ex).__name__})"


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (OSError, OverflowError, ValueError):
        return True
    return True


def cleanup_tmp(repo_root, home=None, rules=None):
    """Remove the temp files this module can prove it created: the names recorded (sealed) in its own journal by apply and revert, whose process
    is gone, under the home directory, regular files only, never through a link. A file that merely looks like a temp name is never touched, and no
    name can abort the pass (each is handled alone). Returns the removed canonical paths; never raises."""
    removed = []
    try:
        home_real = os.path.realpath(str(home or Path.home()))
        rows = _load_store()
    except Exception:  # noqa: BLE001 - no usable record, nothing provable, nothing removed
        return []
    seen = set()
    for r in rows:
        pid = r.get("pid")
        if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0 or _alive(pid):
            continue
        for t in r.get("tmps") or []:
            try:
                if not isinstance(t, str) or t in seen or not t.startswith(home_real + "/") or "\x00" in t:
                    continue
                seen.add(t)
                dfd = os.open(os.path.dirname(t), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    if os.path.realpath(os.path.dirname(t)) == os.path.dirname(t) and stat.S_ISREG(os.stat(os.path.basename(t), dir_fd=dfd, follow_symlinks=False).st_mode):
                        os.unlink(os.path.basename(t), dir_fd=dfd)
                        removed.append("~/" + os.path.relpath(t, home_real))
                finally:
                    os.close(dfd)
            except (OSError, ValueError, TypeError, OverflowError):
                continue
    return sorted(removed)
