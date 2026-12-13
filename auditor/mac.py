"""HMAC-SHA256 seal for what the executor acts on: its state, journal, result records, proofs, spend rows and the fence's record of applies.
Key: 32 random bytes in <data>/executor.key (mode 0600, created on first use, never readable by a sandboxed leaf). A row or file without a valid
seal is corruption, never work. Residual (stated in the README): an unsandboxed process of the same user can read the key. Stdlib only."""
import hashlib
import hmac
import json
import os
import secrets
from pathlib import Path

KEY_NAME = "executor.key"


class Corrupt(ValueError):
    """A sealed artifact failed verification or is unreadable: halt and name it."""


def key_path(data):
    return Path(data) / KEY_NAME


def load_key(data, create=False):
    """The key bytes; None when absent and not `create`. A key that is not exactly 32 bytes, or is a link, is Corrupt."""
    p = key_path(data)
    for _ in range(2):
        try:
            fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW)
        except FileNotFoundError:
            if not create:
                return None
            Path(data).mkdir(parents=True, exist_ok=True)
            try:
                fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            except FileExistsError:
                continue  # another process created it between the two opens
            try:
                os.write(fd, secrets.token_bytes(32))
                os.fsync(fd)
            finally:
                os.close(fd)
            continue
        except OSError as e:
            raise Corrupt(f"{KEY_NAME} unreadable ({type(e).__name__})")
        try:
            b = os.read(fd, 65)
        finally:
            os.close(fd)
        if len(b) != 32:
            raise Corrupt(f"{KEY_NAME} is not 32 bytes")
        return b
    raise Corrupt(f"{KEY_NAME} could not be created")


def _mac(key, kind, obj):
    body = json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hmac.new(key, kind.encode() + b"\0" + body, hashlib.sha256).hexdigest()


def seal(key, kind, obj):
    """A copy of dict `obj` with its `mac`. `kind` separates the artifacts: a journal row cannot be replayed as a ledger row."""
    o = {k: v for k, v in obj.items() if k != "mac"}
    return {**o, "mac": _mac(key, kind, o)}


def valid(key, kind, row):
    try:
        return isinstance(row, dict) and isinstance(row.get("mac"), str) and key is not None and hmac.compare_digest(
            row["mac"], _mac(key, kind, {k: v for k, v in row.items() if k != "mac"}))
    except (ValueError, TypeError):
        return False


def read_rows(path, key, kind):
    """Every row of a sealed JSONL file. A missing file is no rows; any line that is not a valid sealed row (torn, forged, unsealed, edited) raises
    Corrupt naming the file and the line number."""
    p = Path(path)
    try:
        raw = p.read_bytes()
    except FileNotFoundError:
        return []
    except OSError as e:
        raise Corrupt(f"{p.name} unreadable ({type(e).__name__})")
    rows = []
    for i, ln in enumerate(raw.decode("utf-8", "replace").split("\n"), 1):
        if not ln.strip():
            continue
        try:
            r = json.loads(ln)
        except ValueError:
            raise Corrupt(f"{p.name} line {i} is not JSON")
        if not valid(key, kind, r):
            raise Corrupt(f"{p.name} line {i} has no valid seal")
        rows.append(r)
    return rows


def append_row(path, key, kind, row):
    """Seal and append one row with one fsynced write. -> the sealed row."""
    r = seal(key, kind, row)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        os.write(fd, (json.dumps(r, sort_keys=True) + "\n").encode())
        os.fsync(fd)
    finally:
        os.close(fd)
    return r


# ---- chained rows (A2.18): each row's MAC covers its sequence number and the MAC of the row before it -----------------------------------------
GENESIS = "0" * 64


def chain_rows(path, key, kind):
    """Every row of a chained sealed JSONL file, verified: each row carries `seq` (1, 2, 3, ...) and `prev` (the MAC of the row before, GENESIS for the
    first), both covered by its own MAC. A row copied, dropped, reordered or inserted anywhere breaks the chain: Corrupt naming the file and the line."""
    rows, prev = read_rows(path, key, kind), GENESIS
    for i, r in enumerate(rows, 1):
        if r.get("seq") != i or r.get("prev") != prev:
            raise Corrupt(f"{Path(path).name} row {i} is out of the chain (replayed, dropped, reordered or inserted)")
        prev = r["mac"]
    return rows


def head(rows):
    """(count, MAC of the last row) of verified chained rows: (0, GENESIS) when there are none."""
    return (len(rows), rows[-1]["mac"]) if rows else (0, GENESIS)


def append_chained(path, key, kind, row):
    """Append one row chained to the last one: one fsynced write. The file is read first, so a broken chain is Corrupt before anything is added.
    Single writer (the executor holds its lock). -> the sealed row."""
    n, prev = head(chain_rows(path, key, kind))
    return append_row(path, key, kind, {**{k: v for k, v in row.items() if k not in ("seq", "prev")}, "seq": n + 1, "prev": prev})
