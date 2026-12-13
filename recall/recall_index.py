#!/usr/bin/env python3
"""SQLite FTS5 index of Claude Code session transcripts, one DB per account. Python 3 stdlib only.

  recall_index.py [--root HOME] [--account personal|corporate|all] [--full] [--stats]

Sources: <personal config dir>/projects and <corporate config dir>/projects (core/hcfg.py; for a --root fixture the
defaults .claude and .config/claude-corporate under that root; <root>/accounts.json, when present, replaces the account map).
Routing: anything under the corporate config, and any project that the account map (user-model/accounts.json) classifies as
corporate, goes to the corporate DB; the rest to the personal DB. DBs live in <account config dir>/recall/recall.db.
Indexed: user and assistant text only (no tool payloads, thinking, sidechains, <system-reminder> blocks),
secrets redacted at index time with user-model/bin/umlib.redact. Incremental: per file (mtime, size, byte offset);
appended transcripts are read from the stored offset only.
"""
import argparse
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "user-model" / "bin"))
import umlib  # noqa: E402  (redact, classify, project_path)
hcfg = umlib.hcfg

MAX_CHARS = 20000  # ponytail: per-message cap keeps the DB small; chunk long messages if tail recall matters
REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
SCHEMA = """
CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, mtime REAL, size INTEGER, off INTEGER);
CREATE TABLE IF NOT EXISTS msgs(id INTEGER PRIMARY KEY, file TEXT, sid TEXT, ts TEXT, project TEXT, role TEXT, text TEXT);
CREATE INDEX IF NOT EXISTS msgs_file ON msgs(file);
CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(text, content='msgs', content_rowid='id', tokenize='unicode61 remove_diacritics 2');
"""


def layout(root):
    """-> {account: (config_dir, db_path)} for a HOME-like root."""
    return {a: (d, d / "recall" / "recall.db") for a, d in hcfg.account_dirs(root).items()}


def connect(db, create=True):
    db = Path(db)
    if create:
        db.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(db.parent, 0o700)
    con = sqlite3.connect(db)
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    if create:
        os.chmod(db, 0o600)
    return con


def message_text(d):
    """user/assistant entry -> (role, text) or None."""
    t = d.get("type")
    if t not in ("user", "assistant") or d.get("isSidechain") or d.get("isMeta"):
        return None
    c = (d.get("message") or {}).get("content")
    if isinstance(c, list):
        c = "\n".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text")
    if not isinstance(c, str):
        return None
    c = REMINDER.sub("", c).strip()
    return (t, c[:MAX_CHARS]) if c else None


def index_file(con, path, project, st, full=False):
    """Index new bytes of one transcript. Returns number of messages added."""
    row = con.execute("SELECT mtime,size,off FROM files WHERE path=?", (str(path),)).fetchone()
    off = 0
    if row and not full:
        if row[0] == st.st_mtime and row[1] == st.st_size:
            return 0
        off = row[2] if st.st_size >= row[1] else 0  # shrunk or rewritten: start over
    if (row and off == 0) or full:
        for i, text in con.execute("SELECT id,text FROM msgs WHERE file=?", (str(path),)).fetchall():
            con.execute("INSERT INTO fts(fts,rowid,text) VALUES('delete',?,?)", (i, text))
        con.execute("DELETE FROM msgs WHERE file=?", (str(path),))
    added = 0
    with open(path, "rb") as f:
        f.seek(off)
        data = f.read()
    end = data.rfind(b"\n") + 1  # only complete lines; a half-written tail is picked up next run
    for line in data[:end].split(b"\n"):
        if b"user" not in line and b"assistant" not in line:  # cheap prefilter before json.loads
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        mt = message_text(d)
        if not mt:
            continue
        text = umlib.redact(mt[1])
        cur = con.execute("INSERT INTO msgs(file,sid,ts,project,role,text) VALUES(?,?,?,?,?,?)",
                          (str(path), d.get("sessionId") or Path(path).stem, d.get("timestamp") or "", project, mt[0], text))
        con.execute("INSERT INTO fts(rowid,text) VALUES(?,?)", (cur.lastrowid, text))
        added += 1
    con.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?)", (str(path), st.st_mtime, st.st_size, off + end))
    return added


def sources(root):
    """Yield (target_account, jsonl_path, project_label) for every top-level transcript under root."""
    for cfg_acct, (cdir, _db) in layout(root).items():
        base = cdir / "projects"
        if not base.is_dir():
            continue
        for d in sorted(p for p in base.iterdir() if p.is_dir()):
            cls = umlib.classify(d.name)
            if cls is None:
                continue
            acct = "corporate" if (cfg_acct == "corporate" or cls == "corporate") else "personal"
            for p in sorted(d.glob("*.jsonl")):
                yield acct, p, umlib.project_path(d.name)


def use_root_accounts(root):
    """A --root fixture may ship its own account map (<root>/accounts.json); the real home never does."""
    p = Path(root) / "accounts.json"
    if Path(root).resolve() != hcfg.home().resolve() and p.is_file():
        umlib._ACC = json.loads(p.read_text())


def build(root, accounts=("personal", "corporate"), full=False):
    use_root_accounts(root)
    lay = layout(root)
    if full:  # a rebuild starts from an empty file: no dead pages
        for a in accounts:
            for sfx in ("", "-wal", "-shm"):
                Path(str(lay[a][1]) + sfx).unlink(missing_ok=True)
    cons = {a: connect(lay[a][1]) for a in accounts}
    stats = {a: {"files": 0, "changed": 0, "msgs": 0} for a in accounts}
    for acct, p, project in sources(root):
        if acct not in cons:
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        stats[acct]["files"] += 1
        n = index_file(cons[acct], p, project, st, full)
        stats[acct]["msgs"] += n
        stats[acct]["changed"] += 1 if n else 0
        cons[acct].commit()
    for a, con in cons.items():
        con.commit()
        con.close()
    return stats


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=str(Path.home()), help="HOME-like root holding the config dirs (default: the real home)")
    ap.add_argument("--account", default="all", choices=["all", "personal", "corporate"])
    ap.add_argument("--full", action="store_true", help="rebuild every file from scratch")
    ap.add_argument("--stats", action="store_true", help="print sizes, do not index")
    a = ap.parse_args()
    accts = ("personal", "corporate") if a.account == "all" else (a.account,)
    lay = layout(a.root)
    if not a.stats:
        t = time.time()
        stats = build(a.root, accts, a.full)
        for k, v in stats.items():
            print(f"{k}: files={v['files']} changed={v['changed']} new_msgs={v['msgs']}")
        print(f"index secs={time.time() - t:.1f}")
    for k in accts:
        db = lay[k][1]
        if db.exists():
            con = sqlite3.connect(db)
            n = con.execute("SELECT count(*) FROM msgs").fetchone()[0]
            print(f"{k}: {db} {db.stat().st_size / 1e6:.1f} MB msgs={n}")
            con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
