"""auditor/mac.py: the HMAC seal on everything the executor acts on (A2.3). Temp dirs only.
  python3 -B -m unittest ~/.agents/auditor/tests/test_mac.py"""
import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import mac  # noqa: E402


class Mac(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="mac-"))
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        self.key = mac.load_key(self.d, create=True)

    def test_key_is_random_32_bytes_0600_and_stable(self):
        self.assertEqual(len(self.key), 32)
        self.assertEqual(stat.S_IMODE(os.stat(self.d / "executor.key").st_mode), 0o600)
        self.assertEqual(mac.load_key(self.d), self.key)
        other = Path(tempfile.mkdtemp(prefix="mac-"))
        self.addCleanup(shutil.rmtree, other, ignore_errors=True)
        self.assertNotEqual(mac.load_key(other, create=True), self.key)

    def test_a_missing_key_is_none_unless_created_and_a_bad_one_is_corrupt(self):
        e = Path(tempfile.mkdtemp(prefix="mac-"))
        self.addCleanup(shutil.rmtree, e, ignore_errors=True)
        self.assertIsNone(mac.load_key(e))
        (e / "executor.key").write_bytes(b"x" * 31)
        with self.assertRaises(mac.Corrupt):
            mac.load_key(e)
        (e / "executor.key").write_bytes(b"x" * 33)
        with self.assertRaises(mac.Corrupt):
            mac.load_key(e)
        (e / "executor.key").unlink()
        os.symlink(self.d / "executor.key", e / "executor.key")
        with self.assertRaises(mac.Corrupt):
            mac.load_key(e)

    def test_seal_binds_every_field_and_the_kind(self):
        r = mac.seal(self.key, "ledger", {"a": 1, "b": [1, 2], "c": {"d": None}})
        self.assertTrue(mac.valid(self.key, "ledger", r))
        self.assertFalse(mac.valid(self.key, "journal", r))
        for edit in ({"a": 2}, {"b": [1, 3]}, {"c": {"d": 1}}, {"extra": 1}):
            self.assertFalse(mac.valid(self.key, "ledger", {**r, **edit}), edit)
        self.assertFalse(mac.valid(self.key, "ledger", {k: v for k, v in r.items() if k != "b"}))
        self.assertFalse(mac.valid(b"k" * 32, "ledger", r))
        self.assertFalse(mac.valid(None, "ledger", r))

    def test_seal_replaces_an_existing_mac_and_key_order_does_not_matter(self):
        a = mac.seal(self.key, "k", {"x": 1, "y": 2, "mac": "stale"})
        b = mac.seal(self.key, "k", {"y": 2, "x": 1})
        self.assertEqual(a, b)

    def test_malformed_rows_are_never_valid(self):
        for bad in (None, [], "x", {}, {"mac": 5}, {"mac": None, "a": 1}, {"mac": "zz", "a": float("nan")}):
            self.assertFalse(mac.valid(self.key, "k", bad), bad)
        with self.assertRaises(ValueError):
            mac.seal(self.key, "k", {"a": float("nan")})

    def test_rows_roundtrip_and_every_damage_is_corrupt_naming_the_line(self):
        f = self.d / "rows.jsonl"
        self.assertEqual(mac.read_rows(f, self.key, "k"), [])
        mac.append_row(f, self.key, "k", {"n": 1})
        mac.append_row(f, self.key, "k", {"n": 2})
        self.assertEqual([r["n"] for r in mac.read_rows(f, self.key, "k")], [1, 2])
        good = f.read_text()
        for name, text in (("torn", good[:-5]), ("unsealed", good + '{"n": 3}\n'), ("not json", good + "garbage\n"),
                           ("edited", good.replace('"n": 1', '"n": 9')), ("other kind", good)):
            f.write_text(text)
            kind = "other" if name == "other kind" else "k"
            with self.assertRaises(mac.Corrupt, msg=name) as c:
                mac.read_rows(f, self.key, kind)
            self.assertIn("rows.jsonl", str(c.exception))
        f.write_text(good + "\n\n")  # blank lines are not rows
        self.assertEqual(len(mac.read_rows(f, self.key, "k")), 2)

    def test_append_row_mode_and_no_symlink_following(self):
        f = self.d / "r.jsonl"
        mac.append_row(f, self.key, "k", {"n": 1})
        self.assertEqual(stat.S_IMODE(os.stat(f).st_mode), 0o600)
        victim = self.d / "victim"
        victim.write_text("v")
        link = self.d / "l.jsonl"
        os.symlink(victim, link)
        with self.assertRaises(OSError):
            mac.append_row(link, self.key, "k", {"n": 1})
        self.assertEqual(victim.read_text(), "v")

    def test_an_unreadable_file_is_corrupt(self):
        f = self.d / "r.jsonl"
        f.mkdir()
        with self.assertRaises(mac.Corrupt):
            mac.read_rows(f, self.key, "k")


if __name__ == "__main__":
    unittest.main()
