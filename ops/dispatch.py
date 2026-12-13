#!/usr/bin/env python3
"""Harness job dispatcher: catch-up scheduling, explicit deferrals, watchdog. Stdlib only.

  dispatch.py tick [--dry-run]            run by launchd every 900 s: watchdog, then run each due job (one at a time)
  dispatch.py status [--json]             state of every job, at most 12 lines
  dispatch.py weekly-due NAME --weekday N exit 0 when the weekly mark NAME is due (N: 1=Mon .. 7=Sun), 1 when not, 2 on error
  dispatch.py attempt NAME                record today's attempt of weekly block NAME (before it runs; at most one a day)
  dispatch.py mark NAME                   record the weekly mark NAME (call only after its block succeeded)
  dispatch.py notify MESSAGE...           the one notification function (HARNESS_NOTIFY_CMD, osascript, or no-op)

Job exit codes: 0 success, 75 deferred (not success, not failure), 78 blocked (needs the owner), other = failure.
Code (this file, on_ac.sh, the job scripts, jobs.json, the {ops} placeholder) is found next to this file; OPS_DIR moves
data only (state/, logs/, status files, locks). Env (tests): JOBS_FILE (job table), DISPATCH_NOW (ISO clock; naive = local),
ON_AC_CMD (AC probe override, read by on_ac.sh), HARNESS_BATTERY_GUARD=0 (lifts the AC condition), HARNESS_NOTIFY_CMD (argv prefix, message appended).
See ops/README.md.
"""
import argparse
import datetime as dt
import fcntl
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
JOB_DEFAULTS = {"cadence": "daily", "min_gap_h": 6, "needs_ac": True, "timeout_s": 3600, "retry_after_h": 3,
                "stale_after_h": 36, "max_attempts_per_day": 2, "status_file": None}
LOG_MAX_BYTES, LOG_KEEP_LINES = 1_000_000, 500


# ---- clock, files -------------------------------------------------------------------------------------------
def data():
    """Runtime data (state/, logs/, status files, locks). Code (this file, on_ac.sh, scripts) is found via HERE."""
    return Path(os.environ.get("OPS_DIR") or HERE)


def jobs_file():
    return Path(os.environ.get("JOBS_FILE") or HERE / "jobs.json")


def now():
    v = os.environ.get("DISPATCH_NOW")
    return (dt.datetime.fromisoformat(v) if v else dt.datetime.now(dt.timezone.utc)).astimezone()  # naive = local


def parse(s):
    if not s:
        return None
    try:
        return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00")).astimezone()
    except ValueError:
        return None


def iso(t):
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def hours(a, b):
    return (a - b).total_seconds() / 3600


def read_json(p):
    try:
        return json.loads(Path(p).read_text())
    except (OSError, ValueError):
        return None


def read_map(p):
    """{} when the file does not exist; ValueError/OSError when it exists but is unreadable, unparseable or not an object
    (callers that would rewrite or trust the file must not treat that as empty)."""
    try:
        text = Path(p).read_text()
    except FileNotFoundError:
        return {}
    d = json.loads(text)
    if not isinstance(d, dict):
        raise ValueError("%s: not a JSON object" % p)
    return d


def write_json(p, obj):
    """Atomic: temp file in the same directory, then rename."""
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(".%s.%d.tmp" % (p.name, os.getpid()))
    try:
        with open(tmp, "w") as f:
            json.dump(obj, f, indent=1)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def log(msg):
    """One line per state change, to ops/logs/dispatch.log; past 1 MB keep the last 500 lines. Never raises: a log that
    cannot be written must not stop a job."""
    p = data() / "logs" / "dispatch.log"
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        try:
            if p.stat().st_size > LOG_MAX_BYTES:
                tail = p.read_text(errors="replace").splitlines()[-LOG_KEEP_LINES:]
                tmp = p.with_name(p.name + ".tmp")
                tmp.write_text("\n".join(tail) + "\n")
                os.replace(tmp, p)
        except OSError:
            pass
        with open(p, "a") as f:
            f.write("%s %s\n" % (iso(now()), msg))
    except OSError as e:
        print("dispatch: cannot write the log (%s): %s" % (e, msg), file=sys.stderr)


# ---- jobs, state ----------------------------------------------------------------------------------------------
JOB_NAME = re.compile(r"[A-Za-z0-9._-]+\Z")


def _num(v, lo, strict=False):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and (v > lo if strict else v >= lo)


def validate_job(j, idx, seen):
    """-> (job or None, problem or None, name or None)."""
    if not isinstance(j, dict):
        return None, "entry %d is not an object" % idx, None
    name = j.get("name")
    label = name if isinstance(name, str) and name else "#%d" % idx
    job = dict(JOB_DEFAULTS, **j)
    if not (isinstance(name, str) and JOB_NAME.match(name)):
        err = "needs a name of letters, digits, . _ -"
    elif name in seen:
        err = "duplicate name"
    elif not (isinstance(job.get("cmd"), list) and job["cmd"] and all(isinstance(a, str) for a in job["cmd"])):
        err = "cmd must be a non-empty list of strings"
    elif job["cadence"] != "daily":
        err = "unknown cadence %r" % (job["cadence"],)
    elif not (_num(job["min_gap_h"], 0) and _num(job["retry_after_h"], 0) and _num(job["stale_after_h"], 0) and _num(job["timeout_s"], 0, True)):
        err = "min_gap_h, retry_after_h, stale_after_h must be numbers >= 0 and timeout_s a number > 0"
    elif not (isinstance(job["max_attempts_per_day"], int) and not isinstance(job["max_attempts_per_day"], bool) and job["max_attempts_per_day"] >= 1):
        err = "max_attempts_per_day must be an integer >= 1"
    elif not isinstance(job["needs_ac"], bool):
        err = "needs_ac must be true or false"
    elif not (job["status_file"] is None or isinstance(job["status_file"], str)):
        err = "status_file must be a string"
    else:
        return job, None, name
    return None, "job %s: %s" % (label, err), (name if isinstance(name, str) else None)


def load_job_table():
    """-> (valid jobs, problems). A bad entry is skipped and reported; the other jobs still run. problems: [(detail, job name)]."""
    try:
        d = json.loads(jobs_file().read_text())
    except (OSError, ValueError) as e:
        return [], [("jobs.json unreadable: %s" % type(e).__name__, None)]
    if not isinstance(d, dict) or not isinstance(d.get("jobs"), list):
        return [], [('jobs.json is not {"jobs": [...]}', None)]
    jobs, problems, seen = [], [], set()
    for i, j in enumerate(d["jobs"]):
        job, err, name = validate_job(j, i, seen)
        if job:
            jobs.append(job)
            seen.add(job["name"])
        else:
            problems.append((err, name))
    return jobs, problems


def load_jobs():
    return load_job_table()[0]


def fresh_state():
    return {"last_success_ts": None, "last_attempt_ts": None, "last_failure_ts": None, "last_rc": None,
            "last_outcome": None, "defer_reason": None, "consecutive_failures": 0, "failed_steps": [],
            "blocked_steps": [], "notified": {"failed": [], "blocked": [], "stale_ts": None}, "first_seen_ts": None,
            "attempt_day": None, "attempts_today": 0}


def seed_state(job):
    """History from the job's own status file (nightly-status.json {ts, rc}; canary-status.json {updated, last})."""
    st = fresh_state()
    d = read_json(data() / job["status_file"]) if job.get("status_file") else None
    d = d if isinstance(d, dict) else {}
    ts, rc = parse(d.get("ts") or d.get("updated")), d.get("rc")
    if rc is None and isinstance(d.get("last"), dict):
        cur = [t for t in d["last"].values() if isinstance(t, dict) and parse(t.get("ts")) == ts]  # the latest run's tiers
        rc = 0 if cur and all(t.get("total") for t in cur) else 1  # R16: success = the tier produced rows, not a pass rate
    if ts and rc is not None:
        st.update(first_seen_ts=iso(ts), last_attempt_ts=iso(ts), last_rc=rc, last_outcome="success" if rc == 0 else "failed",
                  attempt_day=ts.date().isoformat(), attempts_today=1)
        if rc == 0:
            st["last_success_ts"] = iso(ts)
        else:
            st.update(last_failure_ts=iso(ts), consecutive_failures=int(d.get("consecutive_failures") or 1))
    return st


def _int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _opt_str(v):
    return v is None or isinstance(v, str)


def _strs(v):
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


STATE_CHECKS = {"last_success_ts": _opt_str, "last_attempt_ts": _opt_str, "last_failure_ts": _opt_str, "first_seen_ts": _opt_str,
                "last_outcome": _opt_str, "defer_reason": _opt_str, "attempt_day": _opt_str,
                "last_rc": lambda v: v is None or _int(v), "consecutive_failures": _int, "attempts_today": _int,
                "failed_steps": _strs, "blocked_steps": _strs}


def load_state_checked(job):
    """-> (state, repairs). Never writes. A missing or unreadable file is seeded in memory; a field of the wrong type is
    reset to its default (and named in repairs) so one bad value cannot block the job."""
    p = data() / "state" / ("%s.json" % job["name"])
    raw, repairs = read_json(p), []
    if not isinstance(raw, dict):
        if p.exists():
            repairs.append("state file unreadable")
        raw = seed_state(job)
    base = fresh_state()
    for k, v in raw.items():
        if k in STATE_CHECKS and not STATE_CHECKS[k](v):
            repairs.append(k)
        elif k == "notified":
            n = dict(base["notified"])
            ok = isinstance(v, dict)
            for nk in n:
                if ok and nk in v and (_strs(v[nk]) if nk != "stale_ts" else _opt_str(v[nk])):
                    n[nk] = v[nk]
                elif ok and nk in v:
                    repairs.append("notified.%s" % nk)
            if not ok:
                repairs.append("notified")
            base["notified"] = n
        else:
            base[k] = v
    if not base["first_seen_ts"]:
        base["first_seen_ts"] = iso(now())
    return base, repairs


def load_state(job):
    return load_state_checked(job)[0]


def save_state(job, st):
    write_json(data() / "state" / ("%s.json" % job["name"]), st)


# ---- due rules ---------------------------------------------------------------------------------------------------
def is_due(job, st, t):
    """Daily: no success on this local calendar day, min gap since the last success, not in backoff."""
    ls = parse(st["last_success_ts"])
    if ls:
        if ls.date() == t.date():
            return False, "succeeded today"
        if hours(t, ls) < job["min_gap_h"]:
            return False, "min gap %sh not reached" % job["min_gap_h"]
    if st["attempt_day"] == t.date().isoformat() and st["attempts_today"] >= job["max_attempts_per_day"]:
        return False, "attempt cap %s a day reached" % job["max_attempts_per_day"]
    lf = parse(st["last_failure_ts"])
    if lf and (not ls or lf > ls) and hours(t, lf) < job["retry_after_h"]:
        return False, "backoff after failure (%sh)" % job["retry_after_h"]
    return True, "no success yet" if not ls else "no success today"


def weekly_due(name, weekday):
    """Due iff the last mark is older than 00:00 local of the most recent weekday N (today counts) and no attempt
    was recorded today. Raises on an unreadable or wrong-shaped marks/attempts file (the CLI exits 2)."""
    stamp = lambda m, n: _entry_ts(m, n, data() / "state")
    a = stamp(read_map(data() / "state" / "attempts.json"), name)
    if a and a.date() == now().date():
        return False  # R18: one attempt per local day, whatever its outcome
    m = stamp(read_map(data() / "state" / "marks.json"), name)
    d = now().date()
    start = dt.datetime.combine(d - dt.timedelta(days=(d.isoweekday() - weekday) % 7), dt.time.min).astimezone()
    return m is None or m < start


def _entry_ts(m, name, where):
    if name not in m:
        return None
    t = parse(m[name]) if isinstance(m[name], str) else None
    if t is None:
        raise ValueError("%s: entry %r is not a timestamp" % (where, name))
    return t


def attempt(name):
    p = data() / "state" / "attempts.json"
    a = read_map(p)  # raises before anything is written: never discard other entries
    a[name] = iso(now())
    write_json(p, a)


def mark(name):
    p = data() / "state" / "marks.json"
    marks = read_map(p)
    marks[name] = iso(now())
    write_json(p, marks)


# ---- notifications (the only place that notifies) -----------------------------------------------------------
def notify(msg):
    try:
        cmd = os.environ.get("HARNESS_NOTIFY_CMD")
        if cmd:
            argv = shlex.split(cmd) + [msg]
        elif shutil.which("osascript"):
            esc = msg.replace("\\", "\\\\").replace('"', '\\"')
            argv = ["osascript", "-e", 'display notification "%s" with title "Harness"' % esc]
        else:
            return
        subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
    except Exception:
        pass


def watchdog(job, st, t):
    """R9b: no success within stale_after_h -> one notification per 24 h. Returns the message when one is due."""
    ref = parse(st["last_success_ts"]) or parse(st["first_seen_ts"])
    if not ref or hours(t, ref) <= job["stale_after_h"]:
        return None
    last = parse(st["notified"]["stale_ts"])
    if last and hours(t, last) < 24:
        return None
    return "harness %s stale: no success within %sh" % (job["name"], job["stale_after_h"])


# ---- running a job -----------------------------------------------------------------------------------------------
def on_ac():
    try:
        return subprocess.run([str(HERE / "on_ac.sh")], stdin=subprocess.DEVNULL, capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False  # unknown: stay off the battery


def kill_group(proc):
    for sig, wait in ((signal.SIGTERM, 5), (signal.SIGKILL, 0)):
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            return
        if wait:
            try:
                proc.wait(wait)
            except subprocess.TimeoutExpired:
                pass


def step_names(v, what, job):
    """Step names from a status file value. A wrong type is treated as absent, with one log line."""
    if v is None:
        return []
    if isinstance(v, str):
        return sorted(set(v.split()))
    if _strs(v):
        return sorted(set(x for x in v if x))
    log("%s: status file: %s has an unusable type (%s), ignored" % (job["name"], what, type(v).__name__))
    return []


def run_job(job):
    """Returns (outcome, rc, failed_steps, blocked_steps, defer_reason). outcome: success|failed|deferred|timeout."""
    argv = [a.replace("{ops}", str(HERE)) for a in job["cmd"]]
    logp = data() / "logs" / ("%s.log" % job["name"])
    start = now()
    try:
        logp.parent.mkdir(parents=True, exist_ok=True)
        start_size = logp.stat().st_size if logp.exists() else 0
        lf = open(logp, "ab")
    except OSError:  # a log that cannot be written must not stop the job
        logp, start_size, lf = None, 0, open(os.devnull, "ab")
    rc, timed_out = None, False
    with lf:
        try:
            proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=lf, stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as e:
            lf.write(("dispatch: cannot start %s: %s\n" % (argv[0], e)).encode())
            proc = None
            rc = 127
        if proc:
            try:
                rc = proc.wait(timeout=job["timeout_s"])
            except subprocess.TimeoutExpired:
                timed_out = True
                kill_group(proc)
            finally:
                if proc.poll() is None:  # dispatcher interrupted (SIGTERM): never leave an orphan
                    kill_group(proc)
    status = read_json(data() / job["status_file"]) if job.get("status_file") else None
    fresh = isinstance(status, dict) and (parse(status.get("ts") or status.get("updated")) or start) >= start.replace(microsecond=0)
    failed = step_names(status.get("failed_steps"), "failed_steps", job) if fresh else []
    blocked = step_names(status.get("blocked_steps"), "blocked_steps", job) if fresh else []
    if timed_out:
        return "timeout", None, failed or [job["name"]], blocked, None
    if rc == 0:
        return "success", 0, [], blocked, None
    if rc == 75:
        lines = []
        if logp:
            with open(logp, "rb") as f:
                f.seek(start_size)
                lines = f.read().decode(errors="replace").strip().splitlines()
        return "deferred", 75, [], [], (lines[-1][:200] if lines else "exit 75")
    if rc == 78:
        return "failed", 78, [], blocked or [job["name"]], None
    return "failed", rc, failed or [job["name"]], blocked, None


def apply_result(job, st, outcome, rc, failed, blocked, reason, started):
    """Records a finished run. Day attribution: a run counts for the local day it STARTED on (success-today, min gap and
    attempts all use `started`); the attempt itself was counted and persisted before the job began."""
    if outcome == "deferred":
        st.update(last_outcome="deferred", defer_reason=reason)
        return False
    st.update(last_attempt_ts=iso(started), last_rc=rc, last_outcome=outcome, defer_reason=None, failed_steps=failed, blocked_steps=blocked)
    if outcome == "success":
        st.update(last_success_ts=iso(started), consecutive_failures=0)
    else:
        st.update(last_failure_ts=iso(now()), consecutive_failures=st["consecutive_failures"] + 1)  # backoff runs from the end
    n, sent = st["notified"], False
    if outcome == "success":
        n["failed"] = []
    elif failed and sorted(failed) != n["failed"]:  # R9a: only a changed set of failed steps
        notify("harness %s failed: %s" % (job["name"], ", ".join(sorted(failed))))
        n["failed"], sent = sorted(failed), True
    if sorted(blocked) != n["blocked"]:  # R9c: once per distinct blocked set
        if blocked:
            notify("harness %s blocked, needs the owner: %s" % (job["name"], ", ".join(sorted(blocked))))
            sent = True
        n["blocked"] = sorted(blocked)
    return sent


# ---- single flight -----------------------------------------------------------------------------------------------
def acquire_lock():
    """Kernel lock (flock, non-blocking) held for the whole tick: it dies with its owner, so no stale state exists and a
    dead owner never blocks the next tick. Returns the fd, or None when another tick holds it. The pid/ts written into the
    file are for `status` only. The file is never unlinked (unlinking would let two ticks lock two different inodes)."""
    p = data() / "state" / "dispatch.lock"
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(p), os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (BlockingIOError, PermissionError):
        os.close(fd)
        return None
    os.ftruncate(fd, 0)
    os.write(fd, json.dumps({"pid": os.getpid(), "ts": iso(now())}).encode())
    return fd


def lock_holder():
    """For `status`: the pid/ts of the tick holding the lock, or None when it is free."""
    p = data() / "state" / "dispatch.lock"
    try:
        fd = os.open(str(p), os.O_RDONLY)
    except OSError:
        return None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except (BlockingIOError, PermissionError):
            d = read_json(p)
            return d if isinstance(d, dict) else {}
        return None
    finally:
        os.close(fd)


# ---- commands ----------------------------------------------------------------------------------------------------
def report_config_problems(problems):
    """A bad jobs.json (or entry) is announced once per distinct problem per 24 h; valid jobs keep running."""
    p, t = data() / "state" / "config-notified.json", now()
    try:
        sent = read_map(p)
    except (OSError, ValueError):
        sent = {}
    changed = False
    for detail, name in problems:
        last = parse(sent.get(detail)) if isinstance(sent.get(detail), str) else None
        if last and hours(t, last) < 24:
            continue
        notify("harness blocked, needs the owner: jobs.json%s" % (" (job %s)" % name if name else ""))
        log("jobs.json: %s" % detail)
        sent[detail], changed = iso(t), True
    if changed:
        try:
            write_json(p, sent)
        except OSError:
            pass


def tick(dry):
    jobs, problems = load_job_table()
    fd = None
    if not dry:
        fd = acquire_lock()
        if fd is None:
            return 0  # another tick is running: nothing to say
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        for detail, _ in problems:
            if dry:
                print("jobs.json: would notify blocked, needs the owner: %s" % detail)
        if problems and not dry:
            report_config_problems(problems)
        for job in jobs:
            try:
                tick_job(job, dry)
            except Exception:
                log("%s: dispatcher error: %s" % (job["name"], traceback.format_exc().strip().splitlines()[-1]))
                if dry:
                    traceback.print_exc()
    finally:
        if fd is not None:
            os.close(fd)  # releases the flock
    return 0


def tick_job(job, dry):
    t = now()
    st, repairs = load_state_checked(job)
    name = job["name"]
    if repairs and not dry:
        log("%s: state repaired, reset to defaults: %s" % (name, ", ".join(repairs)))
        save_state(job, st)
    sent = would_run = False  # sent: a failure or blocked notice went out for this tick's run
    due, why = is_due(job, st, t)
    if not due:
        if dry:
            print("%s: skip (%s)" % (name, why))
    elif job["needs_ac"] and os.environ.get("HARNESS_BATTERY_GUARD") != "0" and not on_ac():
        if dry:
            print("%s: would defer (on battery)" % name)
        elif st["defer_reason"] != "on battery":  # one line per change, not per idle tick
            apply_result(job, st, "deferred", 75, [], [], "on battery", t)
            save_state(job, st)
            log("%s: deferred: on battery" % name)
    elif dry:
        would_run = True
        print("%s: would run %s (%s)" % (name, " ".join(a.replace("{ops}", str(HERE)) for a in job["cmd"]), why))
    else:
        log("%s: run start (%s)" % (name, why))
        # The attempt is counted against its day, and persisted, before the job starts: nothing after this can lose it.
        before = (st["attempt_day"], st["attempts_today"], st["last_attempt_ts"])
        day = t.date().isoformat()
        st.update(attempt_day=day, attempts_today=(st["attempts_today"] + 1) if st["attempt_day"] == day else 1, last_attempt_ts=iso(t))
        save_state(job, st)
        t0 = time.monotonic()
        prev_reason = st["defer_reason"]
        try:
            outcome, rc, failed, blocked, reason = run_job(job)
            if outcome == "deferred":  # a deferral is not an attempt
                st.update(attempt_day=before[0], attempts_today=before[1], last_attempt_ts=before[2])
            sent = apply_result(job, st, outcome, rc, failed, blocked, reason, t)
        except Exception:
            log("%s: error after the run, recorded as failed: %s" % (name, traceback.format_exc().strip().splitlines()[-1]))
            outcome, rc, failed, blocked, reason = "failed", None, [name], [], None
            st.update(last_attempt_ts=iso(t), last_rc=None, last_outcome="failed", defer_reason=None, failed_steps=[name], blocked_steps=[],
                      last_failure_ts=iso(now()), consecutive_failures=st["consecutive_failures"] + 1)
        save_state(job, st)
        if outcome == "deferred":
            if reason != prev_reason:
                log("%s: deferred: %s" % (name, reason))
        else:
            log("%s: run end outcome=%s rc=%s %ds failed=%s blocked=%s" % (
                name, outcome, rc, time.monotonic() - t0, ",".join(failed) or "-", ",".join(blocked) or "-"))
    # R20: the watchdog looks after the attempt of this tick, so a catch-up that cures staleness does not announce it.
    if sent:
        return
    stale = watchdog(job, st, t if dry else now())
    if not stale:
        return
    if dry:
        print("%s: would notify: %s%s" % (name, stale, " (unless this tick's run succeeds)" if would_run else ""))
    else:
        notify(stale)
        st["notified"]["stale_ts"] = iso(now())
        save_state(job, st)
        log("%s: %s" % (name, stale))


def status(as_json):
    jobs, problems = load_job_table()
    t = now()
    states = {j["name"]: load_state(j) for j in jobs}
    try:
        marks = read_map(data() / "state" / "marks.json")
    except (OSError, ValueError):
        marks = {"?": "unreadable"}
    holder = lock_holder()
    if as_json:
        print(json.dumps({"jobs": states, "marks": marks, "lock": holder, "config_problems": [d for d, _ in problems]}, sort_keys=True))
        return 0
    for j in jobs[:8]:
        s = states[j["name"]]
        print("%s: %s rc=%s fails=%s last_success=%s last_attempt=%s defer=%s stale=%s" % (
            j["name"], s["last_outcome"] or "never run", s["last_rc"], s["consecutive_failures"], s["last_success_ts"] or "never",
            s["last_attempt_ts"] or "never", s["defer_reason"] or "-", "yes" if watchdog_age_exceeded(j, s, t) else "no"))
    if len(jobs) > 8:
        print("... %d more jobs" % (len(jobs) - 8))
    if problems:
        print("jobs.json: %d problem(s): %s" % (len(problems), "; ".join(d for d, _ in problems[:2])[:200]))
    print("marks: " + (", ".join("%s=%s" % kv for kv in sorted(marks.items())) or "none"))
    print("lock: " + ("held by pid %s since %s" % (holder.get("pid"), holder.get("ts")) if holder is not None else "free"))
    return 0


def watchdog_age_exceeded(job, st, t):
    ref = parse(st["last_success_ts"]) or parse(st["first_seen_ts"])
    return bool(ref) and hours(t, ref) > job["stale_after_h"]


def main(argv=None):
    ap = argparse.ArgumentParser(prog="dispatch.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("tick").add_argument("--dry-run", action="store_true")
    sub.add_parser("status").add_argument("--json", action="store_true")
    w = sub.add_parser("weekly-due")
    w.add_argument("name")
    w.add_argument("--weekday", type=int, required=True, choices=range(1, 8))
    sub.add_parser("attempt").add_argument("name")
    sub.add_parser("mark").add_argument("name")
    sub.add_parser("notify").add_argument("message", nargs="+")
    a = ap.parse_args(argv)
    if a.cmd == "tick":
        return tick(a.dry_run)
    if a.cmd == "status":
        return status(a.json)
    if a.cmd == "weekly-due":
        try:
            return 0 if weekly_due(a.name, a.weekday) else 1
        except Exception as e:  # 2 = internal error (unreadable file, wrong shape...), never read as "not due" (1)
            print("dispatch: weekly-due failed: %s: %s" % (type(e).__name__, e), file=sys.stderr)
            return 2
    if a.cmd in ("attempt", "mark"):
        try:
            (attempt if a.cmd == "attempt" else mark)(a.name)
        except (OSError, ValueError) as e:  # unreadable marks/attempts file: refuse, file untouched
            print("dispatch: %s refused, nothing written: %s: %s" % (a.cmd, type(e).__name__, e), file=sys.stderr)
            return 2
        return 0
    notify(" ".join(a.message))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        sys.exit(2)
