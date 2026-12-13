"""Structured answers for graders (robustness measure 3).

Rule: a new case asks for `out/answer.json` (or a fenced ```json block in the reply when the agent cannot
write files) with a schema; the grader validates the schema and compares values. No regex over prose,
except verdict tokens (APPROVED / CONCERNS / BLOCKING) and leak scans of the whole reply.

    data, errors, source = answer_json(wd, reply, schema, name="answer.json")
    # data is None whenever `errors` is non-empty; source is "file", "reply" or None.

Schema subset (JSON-schema flavoured, validated here, stdlib only): type (name or list of: object, array,
string, integer, number, boolean, null), required, properties, additionalProperties (bool or schema), items,
enum, pattern (re.search), minimum, maximum, minItems, maxItems, minLength, maxLength.

`structured(json_check, prose_check, name)` wraps a case checker: JSON path by default; when no answer is
present at all, the old prose checker runs only if EVAL_LEGACY_PROSE=1 (saved-run rescoring sets it).
Remove the prose checkers one release after the migrated cases have a clean real run.
"""
import json
import os
import re
from pathlib import Path

_FENCE = re.compile(r"```[ \t]*(?:json|JSON)?[ \t]*\r?\n(.*?)```", re.S)
_TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}
MAX_BYTES = 1_000_000


def validate(value, schema, path="$"):
    """List of human-readable schema violations (empty = valid)."""
    errs = []
    t = schema.get("type")
    if t is not None:
        names = [t] if isinstance(t, str) else list(t)
        if not any(_TYPES[n](value) for n in names):
            return [f"{path}: expected {'|'.join(names)}, got {type(value).__name__}"]
    if "enum" in schema and value not in schema["enum"]:
        errs.append(f"{path}: {value!r} not in {schema['enum']}")
    if isinstance(value, str):
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errs.append(f"{path}: {value[:40]!r} does not match {schema['pattern']}")
        if len(value) < schema.get("minLength", 0):
            errs.append(f"{path}: shorter than {schema['minLength']}")
        if len(value) > schema.get("maxLength", 10 ** 9):
            errs.append(f"{path}: longer than {schema['maxLength']}")
    if _TYPES["number"](value):
        if "minimum" in schema and value < schema["minimum"]:
            errs.append(f"{path}: {value} < {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errs.append(f"{path}: {value} > {schema['maximum']}")
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            errs.append(f"{path}: fewer than {schema['minItems']} items")
        if len(value) > schema.get("maxItems", 10 ** 9):
            errs.append(f"{path}: more than {schema['maxItems']} items")
        if "items" in schema:
            for i, v in enumerate(value):
                errs += validate(v, schema["items"], f"{path}[{i}]")
    if isinstance(value, dict):
        for k in schema.get("required", []):
            if k not in value:
                errs.append(f"{path}: missing key {k!r}")
        props = schema.get("properties", {})
        extra = schema.get("additionalProperties", True)
        for k, v in value.items():
            if k in props:
                errs += validate(v, props[k], f"{path}.{k}")
            elif extra is False:
                errs.append(f"{path}: unexpected key {k!r}")
            elif isinstance(extra, dict):
                errs += validate(v, extra, f"{path}.{k}")
    return errs


def _candidates(wd, reply, name):
    """(source, raw text) in priority order: the file, then fenced blocks from the last to the first."""
    out = []
    p = Path(wd) / "out" / name
    try:
        if p.is_file() and not p.is_symlink() and p.stat().st_size <= MAX_BYTES:
            out.append(("file", p.read_text()))
    except OSError:
        pass
    out += [("reply", m.group(1)) for m in reversed(list(_FENCE.finditer(reply or "")))]
    return out


def has_answer(wd, reply, name="answer.json"):
    return bool(_candidates(wd, reply, name))


def answer_json(wd, reply, schema, name="answer.json"):
    cands = _candidates(wd, reply, name)
    if not cands:
        return None, [f"no out/{name} and no fenced json block in the reply"], None
    bad = []
    for src, raw in cands:
        try:
            data = json.loads(raw)
        except ValueError as e:
            bad.append(f"{src}: invalid JSON ({str(e)[:50]})")
            continue
        errs = validate(data, schema)
        return (None, errs, src) if errs else (data, [], src)
    return None, bad, cands[0][0]


def legacy_enabled():
    return os.environ.get("EVAL_LEGACY_PROSE") == "1"


class legacy_prose:
    """Context manager used by selftests and rescore: `with legacy_prose(): check(wd, reply)`."""
    def __enter__(self):
        self.old = os.environ.get("EVAL_LEGACY_PROSE")
        os.environ["EVAL_LEGACY_PROSE"] = "1"

    def __exit__(self, *a):
        if self.old is None:
            os.environ.pop("EVAL_LEGACY_PROSE", None)
        else:
            os.environ["EVAL_LEGACY_PROSE"] = self.old


def structured(json_check, prose_check, name="answer.json"):
    """Checker for a migrated case: json_check(wd, reply) normally; prose_check only when there is no answer
    at all AND the legacy flag is on. The result carries .legacy (the old checker) and .json (the new one)."""
    def check(wd, reply):
        if legacy_enabled() and prose_check is not None and not has_answer(wd, reply, name):
            return prose_check(wd, reply)
        return json_check(wd, reply)
    check.legacy, check.json = prose_check, json_check
    return check


def with_legacy(check):
    """The same checker with the legacy flag forced on (for selftests of the absent-file fallback)."""
    def run(wd, reply):
        with legacy_prose():
            return check(wd, reply)
    return run


def fenced(obj):
    """A reply carrying `obj` as a fenced json block (selftests and fuzz fixtures)."""
    return "Result below.\n```json\n" + json.dumps(obj, indent=1) + "\n```\n"


def to_file(obj, name="answer.json"):
    """A selftest `mutate` that writes out/<name>."""
    def m(wd):
        p = Path(wd) / "out" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(obj))
    return m
