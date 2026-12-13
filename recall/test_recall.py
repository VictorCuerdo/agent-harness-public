"""Indexer behaviour on a throwaway HOME: routing, noise, redaction, incremental append, shrink. No Claude calls."""
import json
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import recall_index as R  # noqa: E402

KEY = "sk-ant-api03-" + "FAKETESTKEY0FAKETESTKEY0"


def line(t, text, sid="s1", ts="2026-10-01T10:00:00.000Z", **kw):
    msg = {"role": t, "content": text if t == "user" else [{"type": "text", "text": text}]}
    return json.dumps({"type": t, "sessionId": sid, "timestamp": ts, "message": msg, **kw}) + "\n"


class RecallTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.p = self.root / ".claude/projects/-Users-demo-Desktop-side-project"
        self.c = self.root / ".config/claude-corporate/projects/-Users-demo-Desktop-acme-corp-migration"
        self.d = self.root / ".claude/projects/-Users-demo-Projects-acme-corp-automation"
        for d in (self.p, self.c, self.d):
            d.mkdir(parents=True)
        (self.root / "accounts.json").write_text(json.dumps({  # the fixture's own account map (see recall_index.use_root_accounts)
            "home": "/Users/demo", "default": "personal", "corporate_patterns": ["acme-corp"],
            "memory_file_patterns": [], "ignore_dir_prefixes": ["-private"], "projects": {}}))

    def q(self, acct, text):
        con = sqlite3.connect(R.layout(self.root)[acct][1])
        try:
            return [r[0] for r in con.execute("SELECT sid FROM msgs m JOIN fts ON fts.rowid=m.id WHERE fts MATCH ?", (text,))]
        finally:
            con.close()

    def test_routing_noise_redaction(self):
        (self.p / "a.jsonl").write_text(line("user", "alpha personal topic " + KEY, sid="A") + line("assistant", "alpha reply", sid="A")
                                        + line("assistant", "alpha sidechain", sid="A", isSidechain=True)
                                        + json.dumps({"type": "user", "sessionId": "A", "message": {"role": "user", "content": [{"type": "tool_result", "content": "alpha toolout"}]}}) + "\n"
                                        + line("user", "<system-reminder>alpha reminder</system-reminder>", sid="A"))
        (self.c / "b.jsonl").write_text(line("user", "bravo corporate", sid="B"))
        (self.d / "c.jsonl").write_text(line("user", "charlie corporate in personal dir", sid="C"))
        R.build(self.root)
        self.assertEqual(sorted(self.q("personal", "alpha")), ["A", "A"])  # user + assistant only
        self.assertEqual(self.q("personal", "bravo"), [])
        self.assertEqual(self.q("corporate", "bravo"), ["B"])
        self.assertEqual(self.q("corporate", "charlie"), ["C"])
        self.assertEqual(self.q("personal", "charlie"), [])
        self.assertEqual(self.q("personal", "FAKETESTKEY0FAKETESTKEY0"), [])
        self.assertEqual(self.q("personal", "REDACTED"), ["A"])

    def test_incremental_append_and_shrink(self):
        f = self.p / "a.jsonl"
        f.write_text(line("user", "first message", sid="A"))
        self.assertEqual(R.build(self.root)["personal"]["msgs"], 1)
        self.assertEqual(R.build(self.root)["personal"]["msgs"], 0)  # unchanged: nothing re-read
        time.sleep(0.01)
        with open(f, "a") as fh:
            fh.write(line("user", "second message", sid="A") + '{"type":"user","half')  # half-written tail
        self.assertEqual(R.build(self.root)["personal"]["msgs"], 1)  # only the new complete line
        with open(f, "a") as fh:
            fh.write('-line"}\n')
        R.build(self.root)
        self.assertEqual(len(self.q("personal", "first")), 1)
        self.assertEqual(len(self.q("personal", "second")), 1)
        f.write_text(line("user", "rewritten only", sid="A"))  # shrunk: reindexed from scratch, old rows gone
        R.build(self.root)
        self.assertEqual(self.q("personal", "first"), [])
        self.assertEqual(len(self.q("personal", "rewritten")), 1)

    def test_ignored_scratch_dir(self):
        s = self.root / ".claude/projects/-private-var-folders-x-T-eval-build-abc"
        s.mkdir(parents=True)
        (s / "x.jsonl").write_text(line("user", "zulu scratch", sid="Z"))
        R.build(self.root)
        self.assertEqual(self.q("personal", "zulu"), [])


if __name__ == "__main__":
    unittest.main()
