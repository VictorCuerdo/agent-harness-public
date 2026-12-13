#!/usr/bin/env python3
"""Build the public copy of this harness from one committed ref: no history, no eval answers, no private notes.

    python3 ops/public_export.py --ref harness-v1 --out ~/agent-harness-public
    python3 ops/public_export.py --ref harness-v2 --into ~/agent-harness-public

--out DIR   a new directory: the export is written there and committed as the first commit of a fresh local repo.
--into DIR  an existing clone of the public repo: its tracked files are replaced by the new export (files the export no
            longer has are removed from it) and the change is committed there as one commit. Its history stays its own.

Only what is committed at --ref is read (git archive), so untracked files, local data and the private history never
reach the copy. Then: the rules in ops/public_export.rules drop paths, the ref's LICENSE stays (--license-file
replaces it), and the copy is checked; any
check that fails stops before the commit (the files stay in DIR for you to look at, nothing is committed):
  - nothing a rule drops is left;
  - the credential scan of ops/scan_tracked.py (same patterns and allowlist) is clean;
  - no term of --deny-file (yours, kept outside the repo: employer, client and personal names) appears in a path or line;
  - no home path other than the synthetic ones (/Users/demo, /home/user, ...);
  - the eval runner still imports (python3 evals/run.py --list).
Hits are printed as path:line and kind, never the matched text.

Nothing is pushed and no remote is added: creating the public repo and pushing is a step you take yourself.
"""
import argparse
import fnmatch
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "ops"))
import scan_tracked  # noqa: E402

RULES = REPO / "ops" / "public_export.rules"
HOME_OK = {"demo", "user", "runner", "x", "jdoe", "you", "me", "name", "USER", "$USER"}
HOME_RE = re.compile(r"(?:/Users/|/home/)([A-Za-z0-9._$-]+)")
CANARY_ANY = re.compile(r"eval canary GUID [0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")  # ops/canary.py
CANARY_FILE = "evals/oracles/CANARY.txt"
AUTHOR = ("agent-harness", "agent-harness@users.noreply.github.com")


class Stop(Exception):
    pass


def git(*args, cwd=REPO, **kw):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, check=True, **kw)


def newest_tag():
    tags = git("tag", "--list", "harness-v*", "--sort=-version:refname", text=True).stdout.split()
    return tags[0] if tags else None


def load_rules(path=RULES):
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            out.append(line)
    return out


def dropped(rel, rules):
    """The first rule that drops rel, or None. `!pattern` lines keep a path whatever the other lines say."""
    if any(fnmatch.fnmatchcase(rel, r[1:]) for r in rules if r.startswith("!")):
        return None
    for r in rules:
        if r.startswith("!"):
            continue
        if r.endswith("/"):
            if rel.startswith(r) or fnmatch.fnmatchcase(rel.split("/")[0] + "/", r) or any(
                    fnmatch.fnmatchcase("/".join(rel.split("/")[:i]) + "/", r) for i in range(1, rel.count("/") + 1)):
                return r
        elif fnmatch.fnmatchcase(rel, r):
            return r
    return None


def extract(ref, dst):
    data = git("archive", "--format=tar", ref).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as tf:
        tf.extractall(dst, filter="tar") if sys.version_info >= (3, 12) else tf.extractall(dst)


def files(root):
    for dp, dns, fns in os.walk(root):
        dns[:] = sorted(d for d in dns if d != ".git")
        for fn in sorted(fns):
            p = Path(dp) / fn
            yield p, p.relative_to(root).as_posix()


def prune(root, rules):
    used, removed = {r: 0 for r in rules}, 0
    for p, rel in list(files(root)):
        for k in rules:
            if k.startswith("!") and fnmatch.fnmatchcase(rel, k[1:]):
                used[k] += 1
        r = dropped(rel, rules)
        if r:
            p.unlink()
            used[r] += 1
            removed += 1
    for dp, dns, fns in sorted(os.walk(root, topdown=False)):        # empty dirs left by the rules
        if Path(dp) != root and not os.listdir(dp):
            os.rmdir(dp)
    return removed, [r for r, n in used.items() if n == 0]


def deny_terms(path):
    if not path:
        return []
    return [t.strip().lower() for t in Path(path).read_text(encoding="utf-8").splitlines() if t.strip() and not t.startswith("#")]


def canary_guid(ref):
    """The GUID stamped into the hidden eval files at `ref` (ops/canary.py), or None if that ref has none."""
    try:
        m = re.search(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", git("show", f"{ref}:{CANARY_FILE}", text=True).stdout)
    except subprocess.CalledProcessError:
        return None
    return m.group(0) if m else None


def check(root, rules, terms, guid=None):
    """[(path, line, kind)]; kind never carries the matched text."""
    hits = []
    allow = scan_tracked.allow_rules(root / "ops" / "scan_allow.txt")
    for p, rel in files(root):
        if dropped(rel, rules):
            hits.append((rel, 0, "dropped path still present"))
        low = rel.lower()
        hits += [(rel, 0, f"deny term #{i + 1} in path") for i, t in enumerate(terms) if t in low]
        if guid and not p.is_symlink():            # any file type: a copied oracle can hide in an archive-like suffix too
            try:
                if guid.encode() in p.read_bytes():
                    hits.append((rel, 0, "eval canary GUID: hidden eval material in the copy"))
            except OSError:
                pass
        if p.suffix.lower() in scan_tracked.SKIP_SUFFIX or p.is_symlink():
            continue
        try:
            text = p.read_bytes().decode("utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if scan_tracked.MARKER not in line:
                hits += [(rel, n, k) for k in scan_tracked.umlib.find_creds(line) if not scan_tracked.allowed(rel, k, allow)]
            if CANARY_ANY.search(line) and not (guid and guid in line):
                hits.append((rel, n, "an eval canary line: hidden eval material in the copy"))
            low = line.lower()
            hits += [(rel, n, f"deny term #{i + 1}") for i, t in enumerate(terms) if t in low]
            hits += [(rel, n, "home path of a real user?") for u in HOME_RE.findall(line) if u not in HOME_OK and not u.startswith(("$", "."))]
    return hits


def runner_loads(root):
    with tempfile.TemporaryDirectory() as h:
        r = subprocess.run([sys.executable, "-B", "evals/run.py", "--list"], cwd=root, capture_output=True, text=True,
                           env=dict(os.environ, HOME=h, HARNESS_DATA=h), timeout=600)
    return r.returncode == 0, (r.stdout + r.stderr)[-600:]


def commit(root, message, init):
    if init:
        git("init", "-q", "-b", "main", cwd=root)
    env = dict(os.environ, GIT_AUTHOR_NAME=AUTHOR[0], GIT_AUTHOR_EMAIL=AUTHOR[1], GIT_COMMITTER_NAME=AUTHOR[0], GIT_COMMITTER_EMAIL=AUTHOR[1])
    git("add", "-A", cwd=root)
    if not git("status", "--porcelain", cwd=root, text=True).stdout.strip():
        return False
    subprocess.run(["git", "commit", "-q", "-m", message], cwd=root, env=env, check=True)
    return True


def build(a):
    ref = a.ref or newest_tag()
    if not ref:
        raise Stop("no harness-v* tag yet: pass --ref (a tag is better than a branch: the public copy should be a release)")
    try:
        git("rev-parse", "--verify", f"{ref}^{{commit}}")
    except subprocess.CalledProcessError:
        raise Stop(f"unknown ref {ref}")
    target = Path(a.out or a.into).expanduser().resolve()
    if target == REPO or REPO in target.parents:
        raise Stop("the public copy must live outside this repo")
    if a.out and target.exists() and any(target.iterdir()):
        raise Stop(f"{target} exists and is not empty (use --into for an existing public clone)")
    if a.into and not (target / ".git").is_dir():
        raise Stop(f"{target} is not a git clone")
    rules = load_rules(a.rules)
    terms = deny_terms(a.deny_file)

    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp) / "stage"
        stage.mkdir()
        extract(ref, stage)
        removed, stale = prune(stage, rules)
        if a.license_file:
            shutil.copyfile(Path(a.license_file).expanduser(), stage / "LICENSE")
        elif not (stage / "LICENSE").is_file() and not a.no_license:
            raise Stop(f"{ref} has no LICENSE: pass --license-file, or --no-license on purpose")
        print(f"export {ref}: {removed} files dropped by {len(rules)} rules")
        for r in stale:
            print(f"  note: rule matches nothing at {ref}: {r}")
        guid = canary_guid(ref)
        if not guid:
            print(f"  note: {ref} has no {CANARY_FILE}: only the generic canary pattern is checked")
        hits = check(stage, rules, terms, guid)
        ok, tail = runner_loads(stage) if (stage / "evals" / "run.py").is_file() else (True, "")
        if not ok:
            hits.append(("evals/run.py", 0, "runner does not load without the dropped files: " + tail.strip().splitlines()[-1] if tail.strip() else "runner does not load"))
        if a.into:
            for p, rel in list(files(target)):          # tracked files the export no longer has go; .git stays
                if not (stage / rel).exists():
                    p.unlink()
        else:
            target.mkdir(parents=True, exist_ok=True)
        for p, rel in files(stage):
            d = target / rel
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, d)
    for rel, n, kind in hits:
        print(f"FAIL {rel}{':' + str(n) if n else ''}: {kind}")
    if hits:
        print(f"{len(hits)} problem(s): nothing committed; the files are in {target} to look at")
        return 2
    if a.no_commit:
        print(f"checks passed; files in {target}, not committed (--no-commit)")
        return 0
    made = commit(target, f"agent-harness {ref}", init=bool(a.out))
    print(f"checks passed; {'committed' if made else 'no change since the last export'} in {target}")
    if re.fullmatch(r"harness-v\d+(?:\.\d+)*", ref):            # machines update from the public repo's release tags
        if git("tag", "--list", ref, cwd=target, text=True).stdout.strip():
            print(f"tag {ref} already exists in {target}: left as it is")
        else:
            subprocess.run(["git", "tag", *(["-s", "-m", ref] if a.sign else []), ref], cwd=target, check=True,
                           env=dict(os.environ, GIT_COMMITTER_NAME=AUTHOR[0], GIT_COMMITTER_EMAIL=AUTHOR[1]))
            print(f"tagged {ref} in {target}{' (signed)' if a.sign else ''}")
    print("Nothing is pushed. To publish: create the repo yourself, add it as origin, then `git push origin main --tags`.")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="public_export.py", description=__doc__.split("\n")[0])
    where = ap.add_mutually_exclusive_group(required=True)
    where.add_argument("--out", help="new directory for a fresh public repo")
    where.add_argument("--into", help="existing clone of the public repo to update")
    ap.add_argument("--ref", help="tag or commit to export (default: newest harness-v* tag)")
    ap.add_argument("--license-file")
    ap.add_argument("--no-license", action="store_true")
    ap.add_argument("--deny-file", help="private list of terms that must not appear (one per line; keep it out of the repo)")
    ap.add_argument("--rules", default=str(RULES))
    ap.add_argument("--no-commit", action="store_true")
    ap.add_argument("--sign", action="store_true", help="sign the release tag in the public copy (git tag -s)")
    a = ap.parse_args(argv)
    try:
        return build(a)
    except Stop as e:
        print(f"public_export: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
