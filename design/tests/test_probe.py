"""Unit tests for design/probe.py. Run: python3 -m unittest discover -s ~/.agents/design/tests -q

Tests that need Chrome skip (never fail) when it is not installed. Exit-code tests 2 and 3 and the pure-function
tests need no Chrome and always run. Every run uses a private TMPDIR, so "no process survives" is checked against
the probe's profile directories only, never against the user's own Chrome.
"""
import contextlib
import fcntl
import http.server
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

DESIGN = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(DESIGN))
import probe  # noqa: E402

PROBE = DESIGN / "probe.py"
SLOP, CLEAN = DESIGN / "fixtures" / "slop", DESIGN / "fixtures" / "clean"
CHROME = probe.find_chrome()
needs_chrome = unittest.skipUnless(CHROME, "Chrome not installed")
# ground truth for the planted defects lives with the suite's hidden oracles, never next to the page
MANIFEST = DESIGN.parent / "evals" / "oracles" / "l2_design_slop" / "slop.manifest.json"


def run_probe(args, tmp, env=None):
    e = dict(os.environ, TMPDIR=str(tmp))
    e.update(env or {})
    return subprocess.run([sys.executable, str(PROBE), *args], capture_output=True, text=True, env=e, timeout=180)


def closed_port():
    """A port nothing listens on: bind, read the number, close (Chrome rejects low 'unsafe' ports before connecting)."""
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        return sk.getsockname()[1]


def serve(routes):
    """127.0.0.1 server. routes: path -> (status, headers dict, body bytes) or callable(handler) -> same. Returns (srv, hits)."""
    hits = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            r = routes.get(self.path.split("?")[0], (404, {}, b"missing"))
            status, headers, body = r(self) if callable(r) else r
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, hits


def html(body, head=""):
    return (200, {"Content-Type": "text/html"},
            f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>{head}<body>{body}".encode())


TEMP_NAME = re.compile(r"^(\.com\.google\.Chrome\..*|.*\.crdownload|Unconfirmed.*|probe-dltest.*|download.*)$")


def new_downloads(since):
    """Entries in the real ~/Downloads that look like this test's download artefacts (tiny, Chrome temp or payload
    names) and appeared after `since`. Unrelated files other apps write there are ignored."""
    d = Path.home() / "Downloads"
    out = []
    for p in d.iterdir() if d.is_dir() else []:
        try:
            st = p.lstat()
        except OSError:
            continue
        if st.st_mtime >= since - 1 and st.st_size <= 64 and TEMP_NAME.match(p.name):
            out.append(p.name)
    return sorted(out)


def survivors(tmp):
    """Processes whose command line mentions this test's private TMPDIR (the probe's throwaway profile)."""
    out = subprocess.run(["ps", "-axo", "pid,command"], capture_output=True, text=True).stdout
    return [l for l in out.splitlines() if str(tmp) in l and "ps -axo" not in l]


class PureFunctions(unittest.TestCase):
    def test_breakpoints(self):
        self.assertEqual(probe.parse_breakpoints("375, 768,1440,375"), [375, 768, 1440])
        for bad in ("", "abc", "100", "9999", "375,,768"):
            with self.assertRaises(probe.ProbeExit) as cm:
                probe.parse_breakpoints(bad)
            self.assertEqual(cm.exception.code, 2)

    def test_normalize_target(self):
        url, local = probe.normalize_target(str(SLOP))
        self.assertTrue(url.startswith("file://") and url.endswith("/slop/index.html"))
        self.assertEqual(local, SLOP / "index.html")
        self.assertEqual(probe.normalize_target("https://example.invalid/x"), ("https://example.invalid/x", None))
        self.assertEqual(probe.normalize_target(url)[1], SLOP / "index.html")

    def test_chrome_override(self):
        old = os.environ.get("DESIGN_PROBE_CHROME")
        try:
            os.environ["DESIGN_PROBE_CHROME"] = "/nonexistent/chrome"
            self.assertIsNone(probe.find_chrome())
        finally:
            if old is None:
                os.environ.pop("DESIGN_PROBE_CHROME", None)
            else:
                os.environ["DESIGN_PROBE_CHROME"] = old


class Fixtures(unittest.TestCase):
    @unittest.skipUnless(MANIFEST.is_file(), "oracle manifest not installed")
    def test_manifest_has_eight_unique_defects(self):
        m = json.loads(MANIFEST.read_text())
        cats = [d["category"] for d in m["defects"]]
        self.assertEqual(len(cats), 8)
        self.assertEqual(len(set(cats)), 8)
        self.assertEqual({d["id"] for d in m["defects"]}, {f"S{i}" for i in range(1, 9)})

    def test_self_contained_and_neutral(self):
        for d in (SLOP, CLEAN):
            html = (d / "index.html").read_text()
            self.assertNotRegex(html, r"https?://", d.name)
            self.assertNotRegex(html, r"@import|<link\b|\bsrc=|url\(", d.name)

    def test_clean_has_no_planted_defect(self):
        html = (CLEAN / "index.html").read_text()
        self.assertNotRegex(html, r"transition:\s*all")
        self.assertNotRegex(html, r"outline:\s*none")
        self.assertNotIn("console.error", html)
        self.assertNotIn("linear-gradient", html)
        self.assertIn(":focus-visible", html)
        self.assertIn("prefers-reduced-motion", html)


class ExitCodes(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="dp-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_usage_is_2(self):
        self.assertEqual(run_probe([], self.tmp).returncode, 2)                       # no target
        self.assertEqual(run_probe([str(SLOP), "--out", str(self.tmp / "o"), "--breakpoints", "12"], self.tmp).returncode, 2)
        self.assertEqual(run_probe([str(SLOP)], self.tmp).returncode, 2)              # no --out

    def test_browser_missing_is_3(self):
        r = run_probe([str(SLOP), "--out", str(self.tmp / "o")], self.tmp, {"DESIGN_PROBE_CHROME": "/nonexistent/chrome"})
        self.assertEqual(r.returncode, 3, r.stderr)
        rp = self.tmp / "o" / "report.json"   # F3: no report, or one that says failed (changed from "no report")
        self.assertTrue(not rp.exists() or json.loads(rp.read_text())["status"] == "failed")

    def test_browser_that_exits_is_3_and_leaves_nothing(self):
        stub = self.tmp / "stub-chrome"
        stub.write_text("#!/bin/sh\nexit 7\n")
        stub.chmod(0o755)
        r = run_probe([str(SLOP), "--out", str(self.tmp / "o")], self.tmp, {"DESIGN_PROBE_CHROME": str(stub)})
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertEqual([p for p in self.tmp.iterdir() if p.name.startswith("design-probe-")], [])

    @needs_chrome
    def test_missing_file_is_4(self):
        r = run_probe([str(self.tmp / "nope.html"), "--out", str(self.tmp / "o")], self.tmp)
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertEqual(survivors(self.tmp), [])

    @needs_chrome
    def test_connection_refused_is_4(self):
        r = run_probe([f"http://127.0.0.1:{closed_port()}/", "--out", str(self.tmp / "o"), "--timeout", "20"], self.tmp)
        self.assertEqual(r.returncode, 4, r.stderr)

    @needs_chrome
    def test_http_404_is_4(self):
        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(404)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<h1>gone</h1>")

            def log_message(self, *a):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        r = run_probe([f"http://127.0.0.1:{srv.server_port}/", "--out", str(self.tmp / "o")], self.tmp)
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertIn("404", r.stderr)


@needs_chrome
class RealRuns(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="dp-test-"))
        cls.res = {}
        for name, d in (("slop", SLOP), ("clean", CLEAN)):
            out = cls.tmp / name
            r = run_probe([str(d / "index.html"), "--out", str(out), "--full-page", "--reduced-motion"], cls.tmp)
            cls.res[name] = (r, out, json.loads((out / "report.json").read_text()) if (out / "report.json").exists() else None)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def rep(self, name):
        r, out, rep = self.res[name]
        self.assertEqual(r.returncode, 0, r.stderr)
        return out, rep

    def test_pngs_exist_and_are_real(self):
        for name in ("slop", "clean"):
            out, rep = self.rep(name)
            for w in (375, 768, 1440):
                for stem in ("shot", "full"):
                    p = out / f"{stem}-{w}.png"
                    self.assertTrue(p.is_file() and p.stat().st_size > 1000, p)
                    self.assertEqual(p.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

    def test_slop_planted_defects_detected(self):
        out, rep = self.rep("slop")
        bp = {b["width"]: b for b in rep["breakpoints"]}
        self.assertTrue(bp[375]["overflow_x"])
        self.assertIn("div.stats", [o["selector"] for o in bp[375]["overflow_detail"]["offenders"]])
        self.assertFalse(bp[768]["overflow_x"] or bp[1440]["overflow_x"])
        for b in bp.values():
            self.assertGreaterEqual(b["console_errors"]["count"], 1)
            self.assertIn("analytics bootstrap failed", b["console_errors"]["first"][0])
        pg = rep["page"]
        self.assertGreaterEqual(pg["focus_visible_missing"]["count"], 1)
        self.assertEqual(pg["focus_visible_missing"]["count"], pg["focus_visible_missing"]["total_interactive"])
        self.assertGreaterEqual(pg["transition_all"]["count"], 1)
        self.assertGreaterEqual(pg["reduced_motion_violations"]["count"], 1)
        if shutil.which("node"):
            self.assertEqual(pg["sloplint"]["status"], "RUN")
            self.assertGreater(pg["sloplint"]["summary"]["fails"], 10)

    def test_clean_has_none_of_them(self):
        out, rep = self.rep("clean")
        for b in rep["breakpoints"]:
            self.assertFalse(b["overflow_x"], b["width"])
            self.assertEqual(b["console_errors"]["count"], 0)
            self.assertEqual(b["failed_requests"]["count"], 0)
            self.assertEqual(b["tap_targets_small"]["count"], 0)
        pg = rep["page"]
        self.assertEqual(pg["focus_visible_missing"]["count"], 0)
        self.assertGreater(pg["focus_visible_missing"]["total_interactive"], 0)
        self.assertEqual(pg["focus_visible_missing"]["unmeasurable"], 0)
        self.assertEqual(pg["transition_all"]["count"], 0)
        self.assertEqual(pg["reduced_motion_violations"]["count"], 0)
        if shutil.which("node"):
            self.assertEqual(pg["sloplint"]["summary"]["fails"], 0)

    def test_report_contract(self):
        out, rep = self.rep("clean")
        self.assertEqual(rep["schema"], "design-probe/1")
        self.assertTrue(rep["engine"]["chrome"].startswith(("Chrome/", "HeadlessChrome/")))
        for key in ("fonts", "colors", "focus_visible_missing", "reduced_motion_violations", "lcp_ms", "cls",
                    "word_count_first_screen", "sloplint", "transition_all"):
            self.assertIn(key, rep["page"])
        for b in rep["breakpoints"]:
            for key in ("overflow_x", "console_errors", "console_warnings", "failed_requests", "tap_targets_small", "screenshots"):
                self.assertIn(key, b)
        self.assertLessEqual(len(rep["page"]["colors"]["text"]), 20)
        self.assertLessEqual(rep["page"]["word_count_first_screen"], 80)   # the Floor's ~80 words per screen

    def test_no_process_or_profile_survives(self):
        self.assertEqual(survivors(self.tmp), [])
        self.assertEqual([p for p in self.tmp.iterdir() if p.name.startswith("design-probe-")], [])


@needs_chrome
class Options(unittest.TestCase):
    def test_http_target_has_no_sloplint_and_reduced_motion_not_run(self):
        tmp = Path(tempfile.mkdtemp(prefix="dp-test-"))
        self.addCleanup(shutil.rmtree, tmp, True)

        class H(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *a, **k):
                super().__init__(*a, directory=str(CLEAN), **k)

            def log_message(self, *a):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        r = run_probe([f"http://127.0.0.1:{srv.server_port}/", "--out", str(tmp / "o"), "--breakpoints", "1024"], tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        rep = json.loads((tmp / "o" / "report.json").read_text())
        self.assertEqual(rep["page"]["sloplint"]["status"], "NOT RUN")
        self.assertEqual(rep["page"]["reduced_motion_violations"]["status"], "NOT RUN")
        self.assertFalse((tmp / "o" / "full-1024.png").exists())
        self.assertTrue((tmp / "o" / "shot-1024.png").is_file())


class ProbeCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="dp-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def serve(self, routes):
        srv, hits = serve(routes)
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        return f"http://127.0.0.1:{srv.server_port}", hits

    def page(self, name, body, head=""):
        f = self.tmp / name
        f.write_text(html(body, head)[2].decode())
        return f

    def report(self, out):
        return json.loads((Path(out) / "report.json").read_text())


@needs_chrome
class Containment(ProbeCase):
    """F1: a page must not be able to write outside --out and the throwaway profile (downloads above all)."""
    CLICKS = ('<a id=a download href="data:text/plain,hello">a</a><a id=b download href="/dl">b</a>'
              '<script>document.getElementById("a").click();document.getElementById("b").click();'
              'setTimeout(() => document.getElementById("b").click(), 700);</script>')   # one late click, near the end of a run

    def run_contained(self, target, out):
        home = self.tmp / "home"
        (home / "Downloads").mkdir(parents=True, exist_ok=True)
        log = self.tmp / "cdp.log"
        since = time.time()
        r = run_probe([target, "--out", str(out), "--breakpoints", "800"], self.tmp,
                      {"HOME": str(home), "DESIGN_PROBE_CDP_LOG": str(log)})
        calls = [json.loads(l) for l in log.read_text().splitlines()] if log.exists() else []
        # the deny policy is in the protocol calls, set before the first navigation (meaningful even if Chrome ignores HOME)
        names = [c["method"] for c in calls]
        self.assertIn("Browser.setDownloadBehavior", names)
        deny = calls[names.index("Browser.setDownloadBehavior")]
        self.assertEqual(deny["params"]["behavior"], "deny")
        self.assertLess(names.index("Browser.setDownloadBehavior"), names.index("Page.navigate"))
        self.assertEqual(sorted(p.name for p in (home / "Downloads").iterdir()), [])
        self.assertEqual(new_downloads(since), [], "a probe run wrote into the real ~/Downloads")
        self.assertEqual(survivors(self.tmp), [])
        return r

    def test_download_attribute_click_data_and_http(self):
        base, hits = self.serve({"/": html(self.CLICKS), "/dl": (200, {"Content-Type": "text/plain",
                                 "Content-Disposition": "attachment; filename=probe-dltest.txt"}, b"payload")})
        r = self.run_contained(base + "/", self.tmp / "o")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.report(self.tmp / "o")["containment"]["downloads"], "denied")

    def test_download_click_from_a_file_page(self):
        f = self.page("dl.html", '<a id=a download href="data:text/plain,hello">a</a>'
                                 '<script>document.getElementById("a").click()</script>')
        r = self.run_contained(str(f), self.tmp / "o")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_content_disposition_attachment_as_the_target_is_exit_4(self):
        base, _ = self.serve({"/file": (200, {"Content-Type": "text/plain", "Content-Disposition": "attachment; filename=probe-dltest2.txt"}, b"x")})
        r = self.run_contained(base + "/file", self.tmp / "o")
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertIn("download", r.stderr)


@needs_chrome
class SelfNavigation(ProbeCase):
    """F2: the measured document must be the requested one."""

    def test_file_page_that_navigates_away_is_exit_4(self):
        self.page("other.html", "<h1>other</h1>")
        f = self.page("a.html", "<h1>first</h1><script>setTimeout(() => { location.href = 'other.html'; }, 150)</script>")
        r = run_probe([str(f), "--out", str(self.tmp / "o")], self.tmp)
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertEqual(len(r.stderr.strip().splitlines()), 1)
        self.assertIn("navigated itself", r.stderr)
        self.assertEqual(self.report(self.tmp / "o")["status"], "failed")

    def test_http_page_that_navigates_away_is_exit_4(self):
        base, _ = self.serve({"/": html("<h1>first</h1><script>setTimeout(() => { location.href = '/two'; }, 150)</script>"),
                              "/two": html("<h1>two</h1>")})
        r = run_probe([base + "/", "--out", str(self.tmp / "o")], self.tmp)
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertIn("navigated itself", r.stderr)

    def test_navigation_to_another_origin_is_exit_4(self):
        other, _ = self.serve({"/": html("<h1>elsewhere</h1>")})
        f = self.page("a.html", f"<h1>first</h1><script>setTimeout(() => {{ location.href = '{other}/'; }}, 150)</script>")
        r = run_probe([str(f), "--out", str(self.tmp / "o")], self.tmp)
        self.assertEqual(r.returncode, 4, r.stderr)

    def test_server_redirect_and_fragment_change_are_fine_and_final_url_is_recorded(self):
        base, _ = self.serve({"/": (302, {"Location": "/final"}, b""),
                              "/final": html("<h1>final</h1><script>location.hash = 'x'</script>")})
        r = run_probe([base + "/", "--out", str(self.tmp / "o"), "--breakpoints", "800"], self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        rep = self.report(self.tmp / "o")
        self.assertEqual(rep["target"]["final_url"], base + "/final")
        self.assertTrue(rep["target"]["redirected"])
        self.assertEqual(rep["status"], "ok")


@needs_chrome
class FailedRuns(ProbeCase):
    """F3 stale outputs and F4 page-caused failures."""

    def test_failed_run_removes_previous_outputs_and_says_failed(self):
        out = self.tmp / "o"
        ok = run_probe([str(CLEAN / "index.html"), "--out", str(out), "--breakpoints", "800", "--full-page"], self.tmp)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual(self.report(out)["status"], "ok")
        (out / "notes.txt").write_text("keep me")
        bad = run_probe([str(self.tmp / "nope.html"), "--out", str(out), "--breakpoints", "800"], self.tmp)
        self.assertEqual(bad.returncode, 4)
        rep = self.report(out)
        self.assertEqual((rep["status"], rep["exit_code"]), ("failed", 4))
        self.assertTrue(rep["reason"])
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["notes.txt", "report.json"])

    def test_usage_error_after_a_good_run_also_clears_the_old_report(self):
        out = self.tmp / "o"
        run_probe([str(CLEAN / "index.html"), "--out", str(out), "--breakpoints", "800"], self.tmp)
        bad = run_probe([str(CLEAN / "index.html"), "--out", str(out), "--breakpoints", "12"], self.tmp)
        self.assertEqual(bad.returncode, 2)
        self.assertEqual(self.report(out)["status"], "failed")
        self.assertEqual([p.name for p in out.iterdir()], ["report.json"])

    def test_busy_loop_after_load_is_exit_4_not_3(self):
        f = self.page("busy.html", "<h1>x</h1><script>setTimeout(() => { for (;;) {} }, 100)</script>")
        t = time.monotonic()
        r = run_probe([str(f), "--out", str(self.tmp / "o"), "--timeout", "4"], self.tmp)
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertLess(time.monotonic() - t, 60)
        self.assertEqual(survivors(self.tmp), [])

    def test_late_alert_is_dismissed_and_counted(self):
        f = self.page("alert.html", "<h1>x</h1><script>setTimeout(() => alert('hi'), 100)</script>")
        r = run_probe([str(f), "--out", str(self.tmp / "o"), "--breakpoints", "800", "--timeout", "10"], self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertGreaterEqual(self.report(self.tmp / "o")["breakpoints"][0]["dialogs_dismissed"], 1)

    def test_alert_during_load_is_dismissed(self):
        f = self.page("alert2.html", "<h1>x</h1><script>alert('hi'); confirm('sure?'); prompt('name?')</script>")
        r = run_probe([str(f), "--out", str(self.tmp / "o"), "--breakpoints", "800", "--timeout", "10"], self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_sigint_exits_130_with_one_line_and_cleans_up(self):
        f = self.page("busy2.html", "<h1>x</h1><script>setTimeout(() => { for (;;) {} }, 100)</script>")
        e = dict(os.environ, TMPDIR=str(self.tmp))
        p = subprocess.Popen([sys.executable, str(PROBE), str(f), "--out", str(self.tmp / "o"), "--timeout", "60"],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=e)
        end = time.monotonic() + 20
        while time.monotonic() < end and not survivors(self.tmp):
            time.sleep(0.2)
        time.sleep(1.5)
        p.send_signal(signal.SIGINT)
        out, err = p.communicate(timeout=60)
        self.assertEqual(p.returncode, 130, err)
        self.assertNotIn("Traceback", err)
        self.assertEqual(len(err.strip().splitlines()), 1)
        self.assertEqual(survivors(self.tmp), [])
        self.assertEqual(json.loads((self.tmp / "o" / "report.json").read_text())["exit_code"], 130)


# ---- added 2026-11-29 (incident: 346 launches of the Google Chrome app bundle, each one stealing keyboard focus) ----

@contextlib.contextmanager
def environ(**kv):
    """Set (value) or remove (None) environment variables for the block."""
    old = {k: os.environ.get(k) for k in kv}
    try:
        for k, v in kv.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        yield
    finally:
        for k, v in old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


def fake_shell(root, version, name="chrome-headless-shell"):
    p = Path(root) / "chrome-headless-shell" / f"mac_arm-{version}" / "chrome-headless-shell-mac-arm64" / name
    p.parent.mkdir(parents=True)
    p.write_text("#!/bin/sh\nexit 7\n")
    p.chmod(0o755)
    return str(p)


class BrowserChoice(unittest.TestCase):
    """The probe prefers a headless shell and never falls back silently to the macOS app bundle."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="probe-choice-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_newest_headless_shell_wins(self):
        fake_shell(self.tmp, "99.0.1.2")
        new = fake_shell(self.tmp, "100.0.0.1")
        self.assertEqual(probe.find_headless_shell([self.tmp]), new)
        with environ(DESIGN_PROBE_CHROME=None), mock.patch.object(probe, "_shell_roots", lambda: [self.tmp]):
            self.assertEqual(probe.find_chrome(), new)

    def test_non_executable_shell_is_ignored(self):
        Path(fake_shell(self.tmp, "100.0.0.1")).chmod(0o644)
        with mock.patch.object(probe.shutil, "which", lambda _n: None):
            self.assertIsNone(probe.find_headless_shell([self.tmp]))

    def test_mac_app_bundle_is_opt_in_only(self):
        with mock.patch.object(probe, "_shell_roots", lambda: []), mock.patch.object(probe.shutil, "which", lambda _n: None), \
                mock.patch.object(probe.platform, "system", lambda: "Darwin"), \
                mock.patch.object(probe.os, "access", lambda p, _m: str(p) == probe.MAC_CHROME):
            with environ(DESIGN_PROBE_CHROME=None, DESIGN_PROBE_ALLOW_APP=None):
                self.assertIsNone(probe.find_chrome(), "the app bundle was used without the opt-in")
            with environ(DESIGN_PROBE_CHROME=None, DESIGN_PROBE_ALLOW_APP="1"):
                self.assertEqual(probe.find_chrome(), probe.MAC_CHROME)

    def test_override_still_beats_the_shell(self):
        fake_shell(self.tmp, "100.0.0.1")
        with environ(DESIGN_PROBE_CHROME="/nonexistent/chrome"), mock.patch.object(probe, "_shell_roots", lambda: [self.tmp]):
            self.assertIsNone(probe.find_chrome())

    @unittest.skipUnless(sys.platform == "darwin", "macOS only")
    def test_this_machine_does_not_resolve_to_an_app_bundle(self):
        with environ(DESIGN_PROBE_CHROME=None, DESIGN_PROBE_ALLOW_APP=None):
            self.assertNotIn(".app/Contents/MacOS/", probe.find_chrome() or "")


class BrowserSlot(unittest.TestCase):
    """One probe browser at a time: a second probe waits for the slot and gives up with exit 3, launching nothing."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="probe-slot-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.lock = self.tmp / "slot.lock"
        self.marker = self.tmp / "browser-started"
        self.stub = self.tmp / "stub-chrome"
        self.stub.write_text(f"#!/bin/sh\ntouch '{self.marker}'\nexit 7\n")
        self.stub.chmod(0o755)
        self.env = {"DESIGN_PROBE_CHROME": str(self.stub), "DESIGN_PROBE_LOCK": str(self.lock)}

    def test_held_slot_means_exit_3_and_no_browser(self):
        fd = os.open(self.lock, os.O_RDWR | os.O_CREAT, 0o600)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        t0 = time.monotonic()
        r = run_probe([str(SLOP), "--out", str(self.tmp / "o")], self.tmp, {**self.env, "DESIGN_PROBE_LOCK_WAIT": "0.6"})
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn("one at a time", r.stderr)
        self.assertGreaterEqual(time.monotonic() - t0, 0.6)
        self.assertFalse(self.marker.exists(), "a browser was started while another probe held the slot")
        self.assertEqual(json.loads((self.tmp / "o" / "report.json").read_text())["status"], "failed")

    def test_waiting_probe_runs_once_the_slot_is_free(self):
        fd = os.open(self.lock, os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        threading.Timer(0.8, os.close, [fd]).start()   # closing the descriptor releases the lock
        r = run_probe([str(SLOP), "--out", str(self.tmp / "o")], self.tmp, {**self.env, "DESIGN_PROBE_LOCK_WAIT": "30"})
        self.assertEqual(r.returncode, 3, r.stderr)   # the stub browser exits at once: still exit 3, but it did start
        self.assertTrue(self.marker.exists(), "the probe never started its browser after the slot was released")

    def test_slot_is_free_after_a_run(self):
        run_probe([str(SLOP), "--out", str(self.tmp / "o")], self.tmp, self.env)
        fd = os.open(self.lock, os.O_RDWR | os.O_CREAT, 0o600)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)   # raises if the finished probe (or its browser) still holds it


if __name__ == "__main__":
    unittest.main()
