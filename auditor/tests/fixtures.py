"""Synthetic transcript and data builders for the auditor tests. Nothing here is real transcript content."""
import datetime as dt
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import core  # noqa: E402

T0 = dt.datetime(2026, 11, 1, 10, 0, 0, tzinfo=dt.timezone.utc)


def ts(sec):
    return (T0 + dt.timedelta(seconds=sec)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class Tx:
    """Builds one session transcript row by row; `lines` index + 1 is the line number."""

    def __init__(self, session="sess-1", cwd="/synthetic/proj", start=0, version="9.9.9"):
        self.session, self.cwd, self.t, self.rows, self.version, self.n = session, cwd, start, [], version, 0

    def _base(self, typ, dt_s=1, **kw):
        self.t += dt_s
        self.n += 1
        r = {"parentUuid": None, "isSidechain": False, "type": typ, "uuid": f"{self.session}-u{self.n}", "timestamp": ts(self.t),
             "sessionId": self.session, "cwd": self.cwd, "version": self.version}
        r.update(kw)
        return r

    def add(self, row):
        self.rows.append(row)
        return len(self.rows)

    def human(self, text="please do the thing", origin="human", dt_s=30, **kw):
        r = self._base("user", dt_s, message={"role": "user", "content": [{"type": "text", "text": text}]}, **kw)
        if origin:
            r["origin"] = {"kind": origin}
        self.add(r)
        return r["uuid"]

    def assistant(self, tools=(), msg_id=None, usage=None, skill=None, model="model-x", text="ok", dt_s=2, **kw):
        """tools: [(name, input)] -> tool ids. One row per call (as the real format splits content blocks)."""
        self.n += 1
        mid = msg_id or f"msg-{self.session}-{self.n}"
        ids = []
        blocks = [{"type": "text", "text": text}] + [{"type": "tool_use", "id": f"tu-{self.session}-{self.n}-{i}", "name": n, "input": inp}
                                                     for i, (n, inp) in enumerate(tools)]
        ids = [b["id"] for b in blocks if b["type"] == "tool_use"]
        r = self._base("assistant", dt_s, message={"id": mid, "role": "assistant", "model": model, "content": blocks,
                                                   "usage": usage or {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 100,
                                                                      "cache_creation_input_tokens": 20}}, **kw)
        if skill:
            r["attributionSkill"] = skill
        self.add(r)
        return ids

    def result(self, tool_id, error=False, text="fine", **kw):
        r = self._base("user", 1, message={"role": "user", "content": [{"type": "tool_result", "tool_use_id": tool_id, "content": text,
                                                                         "is_error": error}]}, toolUseResult={"x": 1},
                       sourceToolAssistantUUID="a", **kw)
        self.add(r)

    def call(self, name, inp, error=False, text=None, **kw):
        (tid,) = self.assistant([(name, inp)], **kw)
        self.result(tid, error, text or ("boom 123 /x/y/z" if error else "fine"))
        return tid

    def system(self, subtype, **kw):
        self.add(self._base("system", 1, subtype=subtype, **kw))

    def raw(self, obj):
        self.rows.append(obj)

    def write(self, path, lines_extra=(), now=None):
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w") as f:
            for r in self.rows:
                f.write((r if isinstance(r, str) else json.dumps(r, separators=(",", ":"))) + "\n")
            for x in lines_extra:
                f.write(x + "\n")
        # age relative to the context clock (not the wall clock): a test with a fixed `now` must see a quiescent file
        old = ((now or core.utcnow()) - dt.timedelta(days=3)).timestamp()
        os.utime(p, (old, old))
        return p


def make_ctx(cfg=None, now=None):
    d = Path(tempfile.mkdtemp(prefix="aud-test-"))
    base = {"transcript_root": str(d / "tx"), "labels_path": str(d / "labels.jsonl"), "skill_roots": [], "agent_roots": [],
            "project_skill_days": 0,
            "autonomy": "fence"}  # the loop tests exercise fence mode; a fresh install defaults to "propose" (test_safe_defaults.py)
    base.update(cfg or {})
    ctx = core.Ctx(d / "data", now=now, cfg=base)
    ctx.cfg["hash_salt"] = "test-salt"
    ctx.notify = lambda n: None
    ctx.tmp = d
    os.environ["AUDITOR_DATA"] = str(ctx.data)  # the fence journal (fence_applied.jsonl) follows the data dir: a test never writes the live one
    return ctx


def put(ctx, tx, slug="proj-a"):
    return tx.write(Path(ctx.cfg["transcript_root"]) / slug / f"{tx.session}.jsonl", now=ctx.now)


def jl(path):
    return core.read_jsonl(path)
