#!/usr/bin/env python3
"""Keep this machine on the newest RELEASED harness (a harness-v* tag), never on main. macOS, Linux and Windows.

    python3 scripts/harness_update.py run [--dry-run]        update now (what the daily job runs)
    python3 scripts/harness_update.py schedule [--at 09:41]   install the daily job for this OS (launchd, cron or
                                                              a systemd user timer, Task Scheduler); --dry-run prints it
    python3 scripts/harness_update.py unschedule              remove that job
    python3 scripts/harness_update.py status                  installed tag, newest tag, job present or not

`run`, step by step; any failure stops it and the machine keeps what it had:
  1. git fetch --tags; pick the newest harness-v* tag (HARNESS_REQUIRE_SIGNED=1: only one `git verify-tag` accepts).
  2. Already on it: nothing else happens (no snapshot, no install).
  3. The checkout has local edits to tracked files: stop (a person decides; nothing from main is ever installed).
  4. ops/machine_merge.py snapshot: backup of the agent config dirs and an inventory of what is local to this machine.
  5. Check out the tag, then install and doctor (python, so Windows needs no bash).
  6. ops/machine_merge.py verify against that snapshot: exit 1 if any local item is missing or changed.
Every run appends one line per step to <data_home>/logs/harness-update.log.

Config: harness.yaml in this checkout (git-ignored), or --config. --prefix DIR treats DIR as $HOME (tests).
"""
import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
TAG_RE = re.compile(r"^harness-v(\d+(?:\.\d+)*)$")
LABEL = "com.agent-harness.update"
TASK = "agent-harness-update"
MARK = "# agent-harness-update"


class Stop(Exception):
    pass


# ----------------------------------------------------------------------------------------------- helpers
def git(*args, check=True):
    r = subprocess.run(["git", "-C", str(HERE), *args], capture_output=True, text=True)
    if check and r.returncode:
        raise Stop(f"git {' '.join(args)}: {(r.stderr or r.stdout).strip()[-300:]}")
    return r.stdout.strip()


def version_key(tag):
    m = TAG_RE.match(tag)
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def newest_tag(tags):
    ok = [t for t in tags if version_key(t)]
    return max(ok, key=version_key) if ok else None


def data_home(prefix):
    if os.environ.get("HARNESS_DATA"):
        return Path(os.environ["HARNESS_DATA"]).expanduser()
    home = Path(prefix) if prefix else Path.home()
    return home / ".local" / "share" / "agent-harness"


class Log:
    def __init__(self, prefix):
        self.path = data_home(prefix) / "logs" / "harness-update.log"

    def __call__(self, msg):
        line = f"{dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')} {msg}"
        print(line)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass


def py(*args, prefix=None, log=None, what=""):
    cmd = [sys.executable, *map(str, args)] + (["--prefix", str(prefix)] if prefix else [])
    r = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True)
    out = (r.stdout + r.stderr).strip()
    if log and out:
        log(f"{what}: " + out.splitlines()[-1][:300])
    return r.returncode, out


# ----------------------------------------------------------------------------------------------- run
def cmd_run(a):
    log = Log(a.prefix)
    cfg = Path(a.config).expanduser() if a.config else HERE / "harness.yaml"
    if not cfg.is_file():
        raise Stop(f"no config at {cfg}: copy harness.example.yaml to harness.yaml and fill it in first")
    if git("remote", check=False):
        r = subprocess.run(["git", "-C", str(HERE), "fetch", "--quiet", "--tags", "--force", "origin"], capture_output=True, text=True)
        if r.returncode:
            raise Stop("fetch failed (offline?): nothing changed")
    tag = newest_tag(git("tag", "--list", "harness-v*").split())
    if not tag:
        raise Stop("no harness-v* tag yet: nothing installed (main is never installed)")
    if os.environ.get("HARNESS_REQUIRE_SIGNED") == "1" and subprocess.run(
            ["git", "-C", str(HERE), "verify-tag", tag], capture_output=True).returncode:
        raise Stop(f"{tag} is not signed by a trusted key: nothing installed")
    want, have = git("rev-parse", f"{tag}^{{commit}}"), git("rev-parse", "HEAD")
    installed = (data_home(a.prefix) / "harness-update.json")
    state = json.loads(installed.read_text()) if installed.is_file() else {}
    if want == have and state.get("commit") == want and not a.force:
        log(f"up to date at {tag}")
        return 0
    log(f"newest release {tag} ({want[:12]}); checkout at {have[:12]}")
    if a.dry_run:
        return 0
    if git("status", "--porcelain", "--untracked-files=no"):
        raise Stop("the checkout has local edits to tracked files: nothing installed")
    snap_dir = data_home(a.prefix) / "machine-merge" / ("update-" + dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ"))
    mm = HERE / "ops" / "machine_merge.py"
    snapshot = None
    if mm.is_file():
        rc, out = py(mm, "snapshot", "--config", cfg, "--out", snap_dir, prefix=a.prefix, log=log, what="snapshot")
        if rc:
            raise Stop("snapshot failed: nothing installed\n" + out[-600:])
        snapshot = snap_dir / "inventory.json"
    else:
        log("this checkout has no ops/machine_merge.py: no snapshot before install")
    if want != have:
        git("-c", "advice.detachedHead=false", "checkout", "--quiet", tag)
        log(f"checked out {tag}")
    rc, out = py(HERE / "lib" / "harness.py", "install", "--config", cfg, prefix=a.prefix, log=log, what="install")
    if rc:
        raise Stop("install failed; the previous files are backed up as .bak-* next to each one\n" + out[-800:])
    rc, out = py(HERE / "lib" / "harness.py", "doctor", "--config", cfg, prefix=a.prefix, log=log, what="doctor")
    if rc:
        raise Stop("doctor reports failures after install\n" + out[-800:])
    if snapshot and (HERE / "ops" / "machine_merge.py").is_file():
        rc, out = py(HERE / "ops" / "machine_merge.py", "verify", snapshot, "--config", cfg, prefix=a.prefix, log=log, what="verify")
        if rc:
            raise Stop(f"verify: something local changed or went missing; backups: {snap_dir} and the .bak-* files\n" + out[-800:])
    installed.parent.mkdir(parents=True, exist_ok=True)
    installed.write_text(json.dumps({"tag": tag, "commit": want, "at": dt.datetime.now(dt.timezone.utc).isoformat(),
                                     "snapshot": str(snap_dir) if snapshot else None}) + "\n")
    log(f"installed {tag}")
    return 0


# ----------------------------------------------------------------------------------------------- schedule
def job_args(cfg, prefix):
    args = [sys.executable, str(HERE / "scripts" / "harness_update.py"), "run", "--config", str(cfg)]
    return args + (["--prefix", str(prefix)] if prefix else [])


def plan(system, at, cfg, prefix, home):
    """What `schedule` writes and runs on this OS: (files {path: text}, commands [[argv]])."""
    hh, mm = (int(x) for x in at.split(":"))
    args = job_args(cfg, prefix)
    log = data_home(prefix) / "logs" / "harness-update.log"
    if system == "darwin":
        p = home / "Library" / "LaunchAgents" / f"{LABEL}.plist"
        arr = "".join(f"\n    <string>{x}</string>" for x in args)
        text = (f'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
                f'"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n<plist version="1.0">\n<dict>\n'
                f"  <key>Label</key><string>{LABEL}</string>\n  <key>ProgramArguments</key>\n  <array>{arr}\n  </array>\n"
                f"  <key>StartCalendarInterval</key>\n  <dict><key>Hour</key><integer>{hh}</integer>"
                f"<key>Minute</key><integer>{mm}</integer></dict>\n"
                f"  <key>StandardOutPath</key><string>{log}</string>\n  <key>StandardErrorPath</key><string>{log}</string>\n"
                f"</dict>\n</plist>\n")
        uid = os.getuid() if hasattr(os, "getuid") else 0
        return {p: text}, [["launchctl", "bootout", f"gui/{uid}", str(p)], ["launchctl", "bootstrap", f"gui/{uid}", str(p)]]
    if system == "linux-cron":
        line = f"{mm} {hh} * * * " + " ".join(_sh(x) for x in args) + f" >> {_sh(str(log))} 2>&1 {MARK}"
        return {}, [["crontab", "<add>", line]]
    if system == "linux-systemd":
        d = home / ".config" / "systemd" / "user"
        svc = f"[Unit]\nDescription=agent-harness update to the newest release tag\n\n[Service]\nType=oneshot\nExecStart={' '.join(_sh(x) for x in args)}\n"
        tmr = f"[Unit]\nDescription=daily agent-harness update\n\n[Timer]\nOnCalendar=*-*-* {hh:02d}:{mm:02d}:00\nPersistent=true\n\n[Install]\nWantedBy=timers.target\n"
        return ({d / f"{TASK}.service": svc, d / f"{TASK}.timer": tmr},
                [["systemctl", "--user", "daemon-reload"], ["systemctl", "--user", "enable", "--now", f"{TASK}.timer"]])
    if system == "windows":
        tr = subprocess.list2cmdline(args)
        return {}, [["schtasks", "/Create", "/F", "/SC", "DAILY", "/ST", f"{hh:02d}:{mm:02d}", "/TN", TASK, "/TR", tr]]
    raise Stop(f"unsupported system {system}")


def _sh(s):
    return s if re.fullmatch(r"[A-Za-z0-9_./:=@%+-]+", s) else "'" + s.replace("'", "'\\''") + "'"


def detect():
    if sys.platform == "darwin":
        return "darwin"
    if sys.platform.startswith("win"):
        return "windows"
    if shutil.which("crontab"):
        return "linux-cron"
    if shutil.which("systemctl"):
        return "linux-systemd"
    raise Stop("no crontab and no systemctl here: run `harness_update.py run` from your own scheduler")


def crontab_lines():
    r = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    return [l for l in r.stdout.splitlines()] if r.returncode == 0 else []


def cmd_schedule(a):
    system = a.system or detect()
    cfg = Path(a.config).expanduser() if a.config else HERE / "harness.yaml"
    home = Path(a.prefix) if a.prefix else Path.home()
    files, cmds = plan(system, a.at, cfg, a.prefix, home)
    for p, text in files.items():
        print(f"{'[dry-run] ' if a.dry_run else ''}write {p}")
        if a.dry_run:
            print(text)
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
    for c in cmds:
        if c[:2] == ["crontab", "<add>"]:
            print(f"{'[dry-run] ' if a.dry_run else ''}crontab line: {c[2]}")
            if not a.dry_run:
                keep = [l for l in crontab_lines() if MARK not in l]
                subprocess.run(["crontab", "-"], input="\n".join(keep + [c[2]]) + "\n", text=True, check=True)
            continue
        print(f"{'[dry-run] ' if a.dry_run else ''}run {' '.join(c)}")
        if not a.dry_run:
            r = subprocess.run(c, capture_output=True, text=True)
            if r.returncode and c[1] not in ("bootout",):
                raise Stop(f"{' '.join(c)} failed: {(r.stderr or r.stdout).strip()[-300:]}")
    print(f"daily update at {a.at} ({system}); it installs only harness-v* tags. Log: {data_home(a.prefix) / 'logs' / 'harness-update.log'}")
    return 0


def cmd_unschedule(a):
    system = a.system or detect()
    home = Path(a.prefix) if a.prefix else Path.home()
    if system == "darwin":
        p = home / "Library" / "LaunchAgents" / f"{LABEL}.plist"
        uid = os.getuid() if hasattr(os, "getuid") else 0
        subprocess.run(["launchctl", "bootout", f"gui/{uid}", str(p)], capture_output=True)
        if p.exists():
            p.unlink()
    elif system == "linux-cron":
        keep = [l for l in crontab_lines() if MARK not in l]
        subprocess.run(["crontab", "-"], input="\n".join(keep) + ("\n" if keep else ""), text=True, check=True)
    elif system == "linux-systemd":
        subprocess.run(["systemctl", "--user", "disable", "--now", f"{TASK}.timer"], capture_output=True)
        for ext in ("service", "timer"):
            q = home / ".config" / "systemd" / "user" / f"{TASK}.{ext}"
            if q.exists():
                q.unlink()
    elif system == "windows":
        subprocess.run(["schtasks", "/Delete", "/F", "/TN", TASK], capture_output=True)
    print(f"daily update removed ({system})")
    return 0


def cmd_status(a):
    state = data_home(a.prefix) / "harness-update.json"
    s = json.loads(state.read_text()) if state.is_file() else {}
    print(f"installed: {s.get('tag', '(never by this script)')} at {s.get('at', '-')}")
    print(f"newest local tag: {newest_tag(git('tag', '--list', 'harness-v*').split()) or '(none)'}")
    print(f"checkout: {git('describe', '--tags', '--always', check=False)}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="harness_update.py", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("run", "schedule", "unschedule", "status"):
        s = sub.add_parser(name)
        s.add_argument("--config")
        s.add_argument("--prefix", help="treat this directory as $HOME (tests)")
        if name == "run":
            s.add_argument("--dry-run", action="store_true")
            s.add_argument("--force", action="store_true", help="reinstall even when already on the newest tag")
        if name in ("schedule", "unschedule"):
            s.add_argument("--system", choices=["darwin", "linux-cron", "linux-systemd", "windows"])
        if name == "schedule":
            s.add_argument("--at", default="09:41", help="local time HH:MM (default 09:41)")
            s.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    if getattr(a, "at", None) and not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", a.at):
        ap.error("--at needs HH:MM")
    try:
        return {"run": cmd_run, "schedule": cmd_schedule, "unschedule": cmd_unschedule, "status": cmd_status}[a.cmd](a)
    except Stop as e:
        Log(getattr(a, "prefix", None))(f"stop: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
