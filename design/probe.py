#!/usr/bin/env python3
"""Design probe: render a URL or local file in headless Chrome at several widths and emit evidence.

    python3 probe.py <url-or-file> --out DIR [--breakpoints 375,768,1440] [--full-page] [--reduced-motion] [--timeout 60]

Writes DIR/shot-<width>.png (above the fold), DIR/full-<width>.png (--full-page) and DIR/report.json.
Exit codes: 0 ok, 2 usage, 3 browser or engine not available or cannot start (caller reports NOT RUN), 4 anything the
page causes (load failure, download target, hang, dialog storm, self-navigation), 1 unexpected, 130/143 signals.
Findings never change the exit code. --out holds only this run's outputs: report.json says status ok or failed.

Engine: Chrome's own DevTools protocol over --remote-debugging-pipe, driven from the Python stdlib. Throwaway
profile directory, no extensions, no window, no network port, no daemon; every process started is stopped in a
finally block. See README.md for why this is not the chrome-devtools-mcp CLI. Stdlib only, Python 3.11+.
"""
import argparse
import base64
import contextlib
import fcntl
import json
import os
import platform
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

SCHEMA = "design-probe/1"
HOME = Path.home()
SLOPLINT = next((p for p in (Path(__file__).resolve().parent.parent / "skills" / "hallmark" / "scripts" / "sloplint.mjs",
                             HOME / ".agents" / "skills" / "hallmark" / "scripts" / "sloplint.mjs") if p.is_file()),
                HOME / ".agents" / "skills" / "hallmark" / "scripts" / "sloplint.mjs")
MAC_CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
# The app bundle is opt-in on macOS: every launch registers with LaunchServices as "Google Chrome" and, where a managed
# policy sets DefaultBrowserSettingEnabled, asks to become the default browser, which hands keyboard focus to
# CoreServicesUIAgent (measured 2026-11-29: 345 launches, one request each). The headless shell does neither.
ALLOW_APP_ENV = "DESIGN_PROBE_ALLOW_APP"
SHELL_NAMES = ("chrome-headless-shell", "headless_shell")
SHELL_INSTALL = "npx -y @puppeteer/browsers install chrome-headless-shell@stable --path ~/.cache/puppeteer"
LOCK_WAIT = float(os.environ.get("DESIGN_PROBE_LOCK_WAIT", "600"))   # seconds a probe waits for the browser slot
LAUNCH_TIMEOUT = float(os.environ.get("DESIGN_PROBE_LAUNCH_TIMEOUT", "20"))
SETTLE_S = 0.35          # after load: let fonts, transitions and late scripts run
IDLE_WAIT_S = 3.0        # at most this long for in-flight requests to finish after load
MAX_FULL_HEIGHT = 16000  # full-page screenshots are capped here (Chrome's texture limit is 16384)
EXIT = {"usage": 2, "browser": 3, "load": 4, "other": 1}


class ProbeExit(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code, self.msg = code, msg


class CdpError(Exception):
    pass


# ------------------------------------------------------------------ arguments and targets

def parse_breakpoints(text):
    """'375,768,1440' -> [375, 768, 1440] (order kept, duplicates dropped). Raises ProbeExit(usage)."""
    out = []
    for part in str(text).split(","):
        part = part.strip()
        if not re.fullmatch(r"\d{3,4}", part) or not 200 <= int(part) <= 3840:
            raise ProbeExit(EXIT["usage"], f"--breakpoints: {part!r} is not a width between 200 and 3840")
        if int(part) not in out:
            out.append(int(part))
    if not out:
        raise ProbeExit(EXIT["usage"], "--breakpoints: empty")
    return out


def viewport_height(width):
    return 812 if width <= 480 else 1024 if width <= 1024 else 900


def normalize_target(arg):
    """Return (url, local_path or None). A bare path becomes a file:// URL; a directory means its index.html."""
    if re.match(r"^(https?|file|data|about):", arg, re.I):
        if arg.lower().startswith("file:"):
            return arg, Path(urllib.request.url2pathname(urllib.parse.urlparse(arg).path))
        return arg, None
    p = Path(arg).expanduser().resolve()
    if p.is_dir() and (p / "index.html").is_file():
        p = p / "index.html"
    return p.as_uri(), p


def _shell_roots():
    """Cache directories where a headless shell may be installed (Puppeteer's and Playwright's), real home included."""
    homes = [HOME]
    try:
        import pwd
        homes.append(Path(pwd.getpwuid(os.getuid()).pw_dir))   # $HOME may point at a sandbox
    except (ImportError, KeyError):
        pass
    roots = [Path(os.environ["PUPPETEER_CACHE_DIR"])] if os.environ.get("PUPPETEER_CACHE_DIR") else []
    for h in dict.fromkeys(homes):
        roots += [h / ".cache" / "puppeteer", h / "Library" / "Caches" / "ms-playwright", h / ".cache" / "ms-playwright"]
    return roots


def find_headless_shell(roots=None):
    """Newest chrome-headless-shell under the cache roots (at most three levels down), else one on PATH, else None."""
    hits = []
    for root in (_shell_roots() if roots is None else roots):
        for name in SHELL_NAMES:
            for depth in ("*/", "*/*/", "*/*/*/"):
                hits += [p for p in Path(root).glob(depth + name) if p.is_file() and os.access(p, os.X_OK)]
    if hits:
        def version(p):
            m = re.search(r"(\d+(?:\.\d+)+)", p.parent.parent.name)
            return tuple(int(x) for x in m.group(1).split(".")) if m else ()
        return str(max(hits, key=lambda p: (version(p), p.stat().st_mtime)))
    return next((f for f in map(shutil.which, SHELL_NAMES) if f), None)


def find_chrome():
    """Browser executable or None. DESIGN_PROBE_CHROME overrides (tests point it at a stub or a missing path).

    A headless shell is preferred everywhere. On macOS the Google Chrome app bundle is used only with
    DESIGN_PROBE_ALLOW_APP=1 (see ALLOW_APP_ENV above); it is never a silent fallback.
    """
    env = os.environ.get("DESIGN_PROBE_CHROME")
    if env is not None:
        return env if os.access(env, os.X_OK) else None
    shell = find_headless_shell()
    if shell:
        return shell
    if platform.system() == "Darwin":
        return MAC_CHROME if os.environ.get(ALLOW_APP_ENV) == "1" and os.access(MAC_CHROME, os.X_OK) else None
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome"):
        found = shutil.which(name)
        if found:
            return found
    return None


@contextlib.contextmanager
def browser_slot(wait=None):
    """One probe browser per user at a time: a second probe waits here, then gives up with exit 3.

    flock on a per-user file; the kernel drops the lock when this process dies, so a killed probe never blocks the next.
    """
    wait = LOCK_WAIT if wait is None else wait
    override = os.environ.get("DESIGN_PROBE_LOCK")
    paths = [override] if override else [f"/tmp/design-probe-{os.getuid()}.lock",
                                         os.path.join(tempfile.gettempdir(), f"design-probe-{os.getuid()}.lock")]
    fd, err = None, None
    for p in paths:
        try:
            fd = os.open(p, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)   # not inheritable: Chrome never holds it
            break
        except OSError as e:
            err = e
    if fd is None:
        raise ProbeExit(EXIT["browser"], f"cannot open the probe lock ({paths[-1]}): {err}")
    try:
        end = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= end:
                    raise ProbeExit(EXIT["browser"], f"another design probe held the browser slot for {wait:g}s; "
                                                     "probes run one at a time, retry later")
                time.sleep(0.2)
        yield
    finally:
        os.close(fd)


# ------------------------------------------------------------------ CDP over a pipe

def _high_fd(fd):
    return fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 10)


class Browser:
    """One headless Chrome with a throwaway profile, spoken to over fds 3 (in) and 4 (out), NUL-framed JSON."""

    def __init__(self, exe, profile):
        # Containment: Chrome's download folder and HOME both live inside the throwaway profile (the CDP deny policy
        # set in probe() is the real guard; macOS Chrome resolves ~/Downloads from the passwd entry, not $HOME).
        home = Path(profile) / "home"
        (Path(profile) / "Default").mkdir(parents=True, exist_ok=True)
        (home / "Downloads").mkdir(parents=True, exist_ok=True)
        (Path(profile) / "Default" / "Preferences").write_text(json.dumps({
            "download": {"default_directory": str(home / "Downloads"), "prompt_for_download": False},
            "savefile": {"default_directory": str(home / "Downloads")}}))
        self.cdp_log = os.environ.get("DESIGN_PROBE_CDP_LOG")   # tests: one JSON line per protocol call sent
        c2b_r, c2b_w = os.pipe()   # we write -> chrome fd 3
        b2c_r, b2c_w = os.pipe()   # chrome fd 4 -> we read
        c2b_r, c2b_w, b2c_r, b2c_w = (_high_fd(f) for f in (c2b_r, c2b_w, b2c_r, b2c_w))

        def child():
            os.dup2(c2b_r, 3)
            os.dup2(b2c_w, 4)
            os.set_inheritable(3, True)
            os.set_inheritable(4, True)

        args = [exe, "--headless=new", "--remote-debugging-pipe", f"--user-data-dir={profile}",
                "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-sync",
                "--disable-background-networking", "--disable-component-update", "--disable-default-apps",
                "--disable-client-side-phishing-detection", "--disable-breakpad", "--mute-audio",
                "--hide-scrollbars", "--force-color-profile=srgb", "--password-store=basic", "--use-mock-keychain",
                "--metrics-recording-only", "--disable-features=Translate,MediaRouter", "about:blank"]
        try:
            self.proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL, close_fds=False, preexec_fn=child,
                                         start_new_session=True, env=dict(os.environ, HOME=str(home)))
        except OSError as e:
            for f in (c2b_r, c2b_w, b2c_r, b2c_w):
                os.close(f)
            raise ProbeExit(EXIT["browser"], f"cannot start Chrome ({exe}): {e}")
        os.close(c2b_r)
        os.close(b2c_w)
        self.wfd, self.rfd = c2b_w, b2c_r
        self.pgid = self.proc.pid
        self.buf = b""
        self.next_id = 0
        self.handlers = {None: self._browser_event}   # sessionId -> callable(method, params); None = browser level
        self.gone = False
        self.downloads = {}   # guid -> state of each download a page tried to start (all denied)

    # -- transport
    def _send(self, method, params=None, session=None):
        self.next_id += 1
        msg = {"id": self.next_id, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        if self.cdp_log:
            with open(self.cdp_log, "a") as f:
                f.write(json.dumps({"method": method, "params": params if method != "Runtime.evaluate" else {},
                                    "session": bool(session)}) + "\n")
        try:
            os.write(self.wfd, json.dumps(msg).encode() + b"\0")
        except OSError:
            self.gone = True
            raise ProbeExit(EXIT["browser"], "Chrome closed the DevTools pipe")
        return self.next_id

    def _read_msg(self, timeout):
        """One decoded message, or None on timeout. Raises ProbeExit(browser) on EOF."""
        end = time.monotonic() + timeout
        while b"\0" not in self.buf:
            left = end - time.monotonic()
            if left <= 0:
                return None
            ready, _, _ = select.select([self.rfd], [], [], min(left, 0.25))
            if not ready:
                if self.proc.poll() is not None and not select.select([self.rfd], [], [], 0)[0]:
                    self.gone = True
                    raise ProbeExit(EXIT["browser"], f"Chrome exited early (code {self.proc.returncode})")
                continue
            chunk = os.read(self.rfd, 1 << 20)
            if not chunk:
                self.gone = True
                raise ProbeExit(EXIT["browser"], "Chrome closed the DevTools pipe")
            self.buf += chunk
        raw, _, self.buf = self.buf.partition(b"\0")
        return json.loads(raw)

    def _dispatch(self, msg):
        if "method" in msg:
            h = self.handlers.get(msg.get("sessionId"))
            if h:
                h(msg["method"], msg.get("params", {}))

    def _browser_event(self, method, p):
        if method == "Browser.downloadWillBegin":
            self.downloads[p.get("guid")] = "started"
        elif method == "Browser.downloadProgress" and p.get("guid") in self.downloads:
            self.downloads[p["guid"]] = p.get("state", "inProgress")

    def drain_downloads(self, seconds=3.0):
        """Let denied downloads finish cancelling so Chrome removes its intermediate files before we stop it."""
        if not self.downloads or self.gone:
            return
        self.wait_until(lambda: all(v in ("canceled", "completed") for v in self.downloads.values()), seconds)
        self.pump(0.3)

    def pump(self, seconds):
        """Dispatch events for up to `seconds`."""
        end = time.monotonic() + seconds
        while True:
            left = end - time.monotonic()
            if left <= 0:
                return
            msg = self._read_msg(left)
            if msg is None:
                return
            self._dispatch(msg)

    def wait_until(self, cond, timeout):
        end = time.monotonic() + timeout
        while not cond():
            left = end - time.monotonic()
            if left <= 0:
                return False
            msg = self._read_msg(left)
            if msg is not None:
                self._dispatch(msg)
        return True

    def call(self, method, params=None, session=None, timeout=30):
        want = self._send(method, params, session)
        end = time.monotonic() + timeout
        while True:
            left = end - time.monotonic()
            if left <= 0:
                raise ProbeExit(EXIT["load"] if session else EXIT["browser"],
                                f"timeout after {timeout}s in {method}" + (" (page hung?)" if session else ""))
            msg = self._read_msg(left)
            if msg is None:
                continue
            if msg.get("id") == want:
                if "error" in msg:
                    raise CdpError(f"{method}: {msg['error'].get('message')}")
                return msg.get("result", {})
            self._dispatch(msg)

    def eval(self, session, js, timeout=30):
        r = self.call("Runtime.evaluate", {"expression": js, "awaitPromise": True, "returnByValue": True},
                      session, timeout)
        if "exceptionDetails" in r:
            d = r["exceptionDetails"]
            raise CdpError("page script failed: " + (d.get("exception", {}).get("description") or d.get("text", "?")))
        return r["result"].get("value")

    # -- shutdown
    def close(self):
        """Ask Chrome to quit, then make sure the whole process group is gone."""
        if not self.gone and self.proc.poll() is None:
            try:
                self._send("Browser.close")
                self.proc.wait(timeout=5)
            except Exception:
                pass
        for sig, wait in ((signal.SIGTERM, 3), (signal.SIGKILL, 3)):
            try:
                os.killpg(self.pgid, sig)
            except (ProcessLookupError, PermissionError):
                break
            try:
                self.proc.wait(timeout=wait)
            except subprocess.TimeoutExpired:
                pass
        try:
            self.proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            pass
        for fd in (self.wfd, self.rfd):
            try:
                os.close(fd)
            except OSError:
                pass


# ------------------------------------------------------------------ page measurements (run inside the page)

JS_HELPERS = r"""
const sel = (el) => {
  if (!el || el.nodeType !== 1) return '';
  let s = el.tagName.toLowerCase();
  if (el.id) s += '#' + el.id;
  const c = (el.getAttribute('class') || '').trim().split(/\s+/).filter(Boolean).slice(0, 2);
  if (c.length) s += '.' + c.join('.');
  return s;
};
const vis = (el) => {
  const cs = getComputedStyle(el);
  if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity) === 0) return false;
  const r = el.getBoundingClientRect();
  return r.width > 0 && r.height > 0;
};
const INTERACTIVE = 'a[href], button, input:not([type=hidden]), select, textarea, summary, [role=button], [role=link], [tabindex]:not([tabindex="-1"]), [contenteditable=""], [contenteditable=true]';
const ownText = (el) => [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim());
"""

JS_BREAKPOINT = "(() => {" + JS_HELPERS + r"""
const de = document.documentElement, b = document.body;
const sw = Math.max(de.scrollWidth, b ? b.scrollWidth : 0), cw = de.clientWidth;
const offenders = [];
if (sw > cw) {
  for (const el of document.querySelectorAll('body *')) {
    const r = el.getBoundingClientRect();
    if (r.width > 0 && r.right > cw + 1 && el.parentElement.getBoundingClientRect().right <= cw + 1) {
      offenders.push({selector: sel(el), right: Math.round(r.right), width: Math.round(r.width)});
      if (offenders.length >= 5) break;
    }
  }
}
const small = [];
let tapTotal = 0;
for (const el of document.querySelectorAll(INTERACTIVE)) {
  if (el.disabled || !vis(el)) continue;
  const cs = getComputedStyle(el);
  if (el.tagName === 'A' && cs.display === 'inline' && ownText(el.parentElement)) continue; // WCAG 2.2 inline-text exception
  tapTotal++;
  const r = el.getBoundingClientRect();
  if (Math.min(r.width, r.height) < 24) small.push({selector: sel(el), width: Math.round(r.width), height: Math.round(r.height)});
}
return {href: location.href, scroll_width: sw, client_width: cw, offenders,
        tap_total: tapTotal, tap_small: small.length, tap_first: small.slice(0, 5)};
})()"""

JS_PAGE = "(async () => {" + JS_HELPERS + r"""
const out = {};
const all = [...document.querySelectorAll('body, body *')].slice(0, 6000).filter((el) => vis(el));

// fonts: distinct primary families of elements that carry text
const fam = {};
const tc = {}, bc = {};
for (const el of all) {
  const cs = getComputedStyle(el);
  if (ownText(el)) {
    const f = cs.fontFamily.split(',')[0].trim().replace(/^["']|["']$/g, '');
    fam[f] = (fam[f] || 0) + 1;
    tc[cs.color] = (tc[cs.color] || 0) + 1;
  }
  const bg = cs.backgroundColor;
  if (bg && bg !== 'transparent' && !/^rgba\(.*,\s*0\)$/.test(bg)) bc[bg] = (bc[bg] || 0) + 1;
}
const top = (m, key) => Object.entries(m).sort((a, b) => b[1] - a[1]).slice(0, 20).map(([v, n]) => ({[key]: v, count: n}));
out.fonts = {distinct: Object.keys(fam).length, families: top(fam, 'family')};
out.colors = {distinct_text: Object.keys(tc).length, distinct_background: Object.keys(bc).length,
              text: top(tc, 'color'), background: top(bc, 'color')};

// words on the first screen
let words = 0;
const tw = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
for (let n = tw.nextNode(); n; n = tw.nextNode()) {
  const p = n.parentElement;
  if (!p || /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE)$/.test(p.tagName) || !n.textContent.trim() || !vis(p)) continue;
  const r = p.getBoundingClientRect();
  if (r.top < innerHeight && r.bottom > 0 && r.left < innerWidth && r.right > 0) words += n.textContent.trim().split(/\s+/).length;
}
out.word_count_first_screen = words;

// transition: all (with a non-zero duration; 'all' at 0s is the browser default and means nothing)
const tall = [];
for (const el of all) {
  const cs = getComputedStyle(el);
  const props = cs.transitionProperty.split(',').map((s) => s.trim());
  const durs = cs.transitionDuration.split(',').map((s) => parseFloat(s) * (/ms\s*$/.test(s) ? 0.001 : 1));
  if (props.some((p, i) => p === 'all' && durs[i % durs.length] > 0)) tall.push(sel(el));
}
out.transition_all = {count: tall.length, first: tall.slice(0, 5)};

// vitals recorded by the observer installed before load
const v = window.__probeVitals || {};
out.lcp_ms = v.lcp == null ? null : Math.round(v.lcp);
out.cls = v.cls == null ? null : Math.round(v.cls * 10000) / 10000;

// focus-visible: for each interactive element, is the focus-visible style different from the resting style?
const st = document.createElement('style');
st.textContent = '*, *::before, *::after { transition: none !important; animation: none !important; }';
document.head.appendChild(st);
const PROPS = ['outline-style', 'outline-width', 'outline-color', 'outline-offset', 'box-shadow', 'border-top-color',
  'border-right-color', 'border-bottom-color', 'border-left-color', 'border-top-width', 'background-color', 'color',
  'text-decoration-line', 'text-decoration-color', 'text-decoration-thickness', 'filter', 'transform'];
const snap = (el) => {
  const cs = getComputedStyle(el);
  const noOutline = cs.outlineStyle === 'none' || cs.outlineStyle === 'hidden';
  // with no outline drawn, its width, colour and offset are invisible: ignore them
  return PROPS.filter((p) => !(noOutline && /^outline-(width|color|offset)$/.test(p))).map((p) => cs.getPropertyValue(p)).join('|');
};
let total = 0, unmeasurable = 0;
const missing = [];
for (const el of document.querySelectorAll(INTERACTIVE)) {
  if (el.disabled || !vis(el)) continue;
  total++;
  if (document.activeElement && document.activeElement !== document.body) document.activeElement.blur();
  const before = snap(el);
  el.focus({preventScroll: true, focusVisible: true});
  if (document.activeElement !== el || !el.matches(':focus-visible')) { unmeasurable++; el.blur(); continue; }
  const after = snap(el);
  el.blur();
  if (before === after) missing.push(sel(el));
}
st.remove();
out.focus_visible_missing = {count: missing.length, total_interactive: total, unmeasurable, first: missing.slice(0, 5)};
return out;
})()"""

JS_MOTION = "(async () => {" + JS_HELPERS + r"""
const run = document.getAnimations().filter((a) => a.playState === 'running');
return {count: run.length, first: run.slice(0, 5).map((a) => ({
  kind: a.constructor.name, name: a.animationName || a.transitionProperty || '',
  target: sel(a.effect && a.effect.target)}))};
})()"""

JS_VITALS = r"""
window.__probeVitals = {lcp: null, cls: null};
try {
  new PerformanceObserver((l) => { for (const e of l.getEntries()) window.__probeVitals.lcp = e.renderTime || e.loadTime || e.startTime; })
    .observe({type: 'largest-contentful-paint', buffered: true});
  if (PerformanceObserver.supportedEntryTypes.includes('layout-shift')) window.__probeVitals.cls = 0;
  new PerformanceObserver((l) => { for (const e of l.getEntries()) if (!e.hadRecentInput) window.__probeVitals.cls += e.value; })
    .observe({type: 'layout-shift', buffered: true});
} catch (e) {}
"""


# ------------------------------------------------------------------ one page load

class Page:
    """A fresh tab at a fixed viewport; collects console, exceptions and failed requests while it lives."""

    def __init__(self, br, width, timeout, reduce=False):
        self.br, self.timeout, self.width = br, timeout, width
        self.errors, self.warnings, self.failed = [], [], []
        self.requests, self.inflight = {}, 0
        self.loaded = False
        self.doc_status = {}
        self.main_frame = None
        self.dialogs = 0            # alert/confirm/prompt/beforeunload dialogs dismissed automatically
        self.commits = []           # main-frame document URLs committed (the first is the requested document)
        self.nav_away = None        # URL of a page-initiated navigation away from the measured document
        tid = br.call("Target.createTarget", {"url": "about:blank"}, timeout=timeout)["targetId"]
        self.tid = tid
        self.sid = br.call("Target.attachToTarget", {"targetId": tid, "flatten": True}, timeout=timeout)["sessionId"]
        br.handlers[self.sid] = self._event
        s = self.sid
        for m in ("Page.enable", "Runtime.enable", "Network.enable", "Log.enable"):
            br.call(m, session=s, timeout=timeout)
        br.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": viewport_height(width),
                "deviceScaleFactor": 1, "mobile": False}, s, timeout)
        br.call("Emulation.setFocusEmulationEnabled", {"enabled": True}, s, timeout)
        if reduce:
            br.call("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-reduced-motion", "value": "reduce"}]},
                    s, timeout)
        br.call("Page.addScriptToEvaluateOnNewDocument", {"source": JS_VITALS}, s, timeout)
        self.blocked = []   # documents refused before they could become downloads
        br.call("Fetch.enable", {"patterns": [{"urlPattern": "*", "resourceType": "Document", "requestStage": "Response"}]},
                s, timeout)
        try:   # second layer next to the browser-wide policy (deprecated on some Chrome versions: failure is not fatal)
            br.call("Page.setDownloadBehavior", {"behavior": "deny"}, s, timeout)
        except CdpError:
            pass

    def _event(self, method, p):
        if method == "Runtime.consoleAPICalled" and p.get("type") in ("error", "warning"):
            text = " ".join(str(a.get("value", a.get("description", ""))) for a in p.get("args", []))
            (self.errors if p["type"] == "error" else self.warnings).append(text[:300])
        elif method == "Runtime.exceptionThrown":
            d = p.get("exceptionDetails", {})
            text = (d.get("exception", {}).get("description") or d.get("text") or "uncaught exception").splitlines()[0]
            self.errors.append(text[:300])
        elif method == "Log.entryAdded" and p.get("entry", {}).get("level") in ("error", "warning"):
            e = p["entry"]
            (self.errors if e["level"] == "error" else self.warnings).append(
                (e.get("text", "") + (" " + e["url"] if e.get("url") else ""))[:300])
        elif method == "Network.requestWillBeSent":
            self.requests[p["requestId"]] = {"url": p["request"]["url"], "type": p.get("type"), "frame": p.get("frameId")}
            self.inflight += 1
        elif method == "Network.responseReceived":
            r = p["response"]
            if p.get("type") == "Document":   # may arrive before Page.navigate returns the main frame id
                self.doc_status[p.get("frameId")] = r.get("status")
            if r.get("status", 0) >= 400:
                self.failed.append({"url": r["url"][:300], "status": r["status"]})
        elif method == "Network.loadingFinished":
            self.inflight = max(0, self.inflight - 1)
        elif method == "Network.loadingFailed":
            self.inflight = max(0, self.inflight - 1)
            if not p.get("canceled"):
                req = self.requests.get(p["requestId"], {})
                self.failed.append({"url": req.get("url", "?")[:300], "error": p.get("errorText")})
        elif method == "Page.loadEventFired":
            self.loaded = True
        elif method == "Fetch.requestPaused":
            self._document_response(p)
        elif method == "Page.javascriptDialogOpening":   # a dialog would freeze the page: dismiss it, count it
            self.dialogs += 1
            self.br._send("Page.handleJavaScriptDialog", {"accept": False}, self.sid)
        elif method == "Page.frameNavigated":
            f = p.get("frame", {})
            if not f.get("parentId") and f.get("url") != "about:blank":
                self.commits.append(f.get("url", ""))
        elif method == "Page.frameRequestedNavigation":   # renderer-initiated only: the page leaving by itself
            if p.get("frameId") == self.main_frame and self.commits and \
                    _nofrag(p.get("url", "")) != _nofrag(self.commits[-1]):
                self.nav_away = p.get("url", "")

    def _document_response(self, p):
        """A Document response that Chrome would save instead of render (attachment, binary type) is refused outright:
        no download, no intermediate file in any folder."""
        h = {x["name"].lower(): x["value"] for x in p.get("responseHeaders", [])}
        ctype = h.get("content-type", "").split(";")[0].strip().lower()
        renderable = not ctype or ctype.startswith(("text/", "image/")) or ctype in RENDERABLE
        if h.get("content-disposition", "").lstrip().lower().startswith("attachment") or not renderable:
            self.blocked.append(p.get("request", {}).get("url", "")[:200])
            self.br._send("Fetch.failRequest", {"requestId": p["requestId"], "errorReason": "BlockedByClient"}, self.sid)
        else:
            self.br._send("Fetch.continueRequest", {"requestId": p["requestId"]}, self.sid)

    def check_stable(self):
        """The measured document must be the requested one: fail when the page navigated itself elsewhere."""
        if self.nav_away is not None or len(self.commits) > 1:
            where = self.nav_away if self.nav_away is not None else self.commits[-1]
            raise ProbeExit(EXIT["load"], f"page navigated itself away from {self.commits[0] if self.commits else '?'} "
                                          f"to {where[:200]}; measurements would describe another document")

    @property
    def final_url(self):
        return self.commits[0] if self.commits else None

    def goto(self, url):
        br, s = self.br, self.sid
        r = br.call("Page.navigate", {"url": url}, s, self.timeout)
        self.main_frame = r.get("frameId")
        if r.get("isDownload") or (self.blocked and r.get("errorText")):
            raise ProbeExit(EXIT["load"], f"page load failed: the target is a download (attachment or binary), not a page ({url})")
        if r.get("errorText"):
            raise ProbeExit(EXIT["load"], f"page load failed: {r['errorText']} ({url})")
        if not br.wait_until(lambda: self.loaded, self.timeout):
            raise ProbeExit(EXIT["load"], f"page did not finish loading within {self.timeout}s ({url})")
        status = self.doc_status.get(self.main_frame)
        if status is not None and status >= 400:
            raise ProbeExit(EXIT["load"], f"page load failed: HTTP {status} ({url})")
        br.wait_until(lambda: self.inflight == 0, min(IDLE_WAIT_S, self.timeout))
        self.eval("document.fonts.ready.then(() => new Promise((r) => setTimeout(r, %d)))" % int(SETTLE_S * 1000))

    def eval(self, js):
        """Run a script in the page. Anything the page does to break it (navigation, crash, hang) is exit 4."""
        try:
            v = self.br.eval(self.sid, js, self.timeout)
        except CdpError as e:
            self.check_stable()
            raise ProbeExit(EXIT["load"], f"page evaluation failed: {str(e)[:160]}")
        self.check_stable()
        return v

    def shot(self, path, full=False):
        params = {"format": "png"}
        if full:
            m = self.br.call("Page.getLayoutMetrics", session=self.sid, timeout=self.timeout)
            h = min(int(m["cssContentSize"]["height"] + 0.999), MAX_FULL_HEIGHT)
            params.update(captureBeyondViewport=True, clip={"x": 0, "y": 0, "width": self.width, "height": h, "scale": 1})
        try:
            data = self.br.call("Page.captureScreenshot", params, self.sid, self.timeout)["data"]
        except CdpError as e:
            self.check_stable()
            raise ProbeExit(EXIT["load"], f"screenshot failed: {str(e)[:160]}")
        self.check_stable()
        path.write_bytes(base64.b64decode(data))

    def close(self):
        self.br.handlers.pop(self.sid, None)
        try:
            self.br.call("Target.closeTarget", {"targetId": self.tid}, timeout=5)
        except (ProbeExit, CdpError):
            pass


RENDERABLE = {"application/xhtml+xml", "application/xml", "application/json", "application/javascript"}


def _nofrag(url):
    return url.split("#", 1)[0]


def _texts(items):
    return {"count": len(items), "first": items[:5]}


def run_sloplint(path):
    """Hallmark's mechanical checker on the source file. Never raises: failure is reported, not fatal."""
    if path is None:
        return {"status": "NOT RUN", "reason": "target is not a local file"}
    if not path.is_file():
        return {"status": "NOT RUN", "reason": f"local file not found: {path.name}"}
    node = shutil.which("node") or ("/opt/homebrew/bin/node" if os.access("/opt/homebrew/bin/node", os.X_OK) else None)
    if not node:
        return {"status": "NOT RUN", "reason": "node not found"}
    if not SLOPLINT.is_file():
        return {"status": "NOT RUN", "reason": "hallmark sloplint.mjs not found"}
    try:
        r = subprocess.run([node, str(SLOPLINT), str(path), "--json"], capture_output=True, text=True, timeout=60,
                           stdin=subprocess.DEVNULL)
        data = json.loads(r.stdout)
    except (subprocess.TimeoutExpired, ValueError, OSError) as e:
        return {"status": "ERROR", "reason": f"{type(e).__name__}: {str(e)[:120]}"}
    # exit code 1 means findings exist; anything else with usable JSON is reported as is
    findings = [{k: f.get(k) for k in ("gate", "grade", "tier", "line", "evidence")} for f in data.get("findings", [])]
    return {"status": "RUN", "exit_code": r.returncode, "summary": data.get("summary", {}), "findings": findings}


# ------------------------------------------------------------------ the run

OUTPUT_RX = re.compile(r"^(report\.json|(shot|full)-\d+\.png)$")   # the only files the probe owns in --out


def prepare_out(out):
    """Create --out and remove this tool's previous outputs (nothing else), so a failed run cannot pass for the last one."""
    try:
        out.mkdir(parents=True, exist_ok=True)
        for f in out.iterdir():
            if f.is_file() and OUTPUT_RX.match(f.name):
                f.unlink()
    except OSError as e:
        raise ProbeExit(EXIT["usage"], f"cannot prepare --out {out}: {e}")


def write_failed(out, target, code, reason):
    """A failed run leaves an explicit failure record instead of silence or stale data."""
    try:
        (out / "report.json").write_text(json.dumps({
            "schema": SCHEMA, "status": "failed", "exit_code": code, "reason": reason,
            "target": {"input": target}, "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}, indent=2) + "\n")
    except OSError:
        pass


def probe(args, out):
    url, local = normalize_target(args.target)
    bps = parse_breakpoints(args.breakpoints)
    exe = find_chrome()
    if not exe:
        raise ProbeExit(EXIT["browser"], "Chrome not found (install the headless shell: " + SHELL_INSTALL
                        + "; or set DESIGN_PROBE_CHROME; on macOS the app bundle needs " + ALLOW_APP_ENV + "=1)")

    slot = contextlib.ExitStack()
    slot.enter_context(browser_slot())   # waits for any other probe's browser to finish
    t0 = time.monotonic()
    profile = tempfile.mkdtemp(prefix="design-probe-")
    br = None
    try:
        br = Browser(exe, profile)
        try:
            ver = br.call("Browser.getVersion", timeout=LAUNCH_TIMEOUT)
        except ProbeExit as e:
            raise ProbeExit(EXIT["browser"], f"Chrome did not answer the DevTools handshake: {e.msg}")
        try:
            br.call("Browser.setDownloadBehavior", {"behavior": "deny", "eventsEnabled": True}, timeout=LAUNCH_TIMEOUT)
        except (CdpError, ProbeExit) as e:   # no policy, no run: a page could write into the owner's folders
            raise ProbeExit(EXIT["browser"], f"cannot deny downloads, refusing to load the page: {e}")
        widest = max(bps)
        bp_reports, page, final_url, blocked = [], {}, None, 0
        for w in bps:
            pg = Page(br, w, args.timeout)
            try:
                pg.goto(url)
                m = pg.eval(JS_BREAKPOINT)
                final_url = final_url or pg.final_url
                if pg.final_url != final_url or _nofrag(m["href"]) != _nofrag(final_url):
                    raise ProbeExit(EXIT["load"], f"the measured document ({m['href'][:200]}) is not the one first loaded ({final_url})")
                shots = {"shot": f"shot-{w}.png"}
                pg.shot(out / shots["shot"])
                if args.full_page:
                    shots["full"] = f"full-{w}.png"
                    pg.shot(out / shots["full"], full=True)
                if w == widest:
                    page = pg.eval(JS_PAGE)
                pg.br.pump(0.05)
                pg.check_stable()
                bp_reports.append({
                    "width": w, "height": viewport_height(w),
                    "overflow_x": m["scroll_width"] > m["client_width"],
                    "overflow_detail": {"scroll_width": m["scroll_width"], "client_width": m["client_width"],
                                        "offenders": m["offenders"]},
                    "console_errors": _texts(pg.errors), "console_warnings": _texts(pg.warnings),
                    "failed_requests": _texts(pg.failed), "dialogs_dismissed": pg.dialogs,
                    "tap_targets_small": {"count": m["tap_small"], "total_interactive": m["tap_total"], "first": m["tap_first"]},
                    "screenshots": shots})
            finally:
                blocked += len(pg.blocked)
                pg.close()
        if args.reduced_motion:
            pg = Page(br, widest, args.timeout, reduce=True)
            try:
                pg.goto(url)
                mo = pg.eval(JS_MOTION)
                if pg.final_url != final_url:
                    raise ProbeExit(EXIT["load"], f"reduced-motion pass loaded {pg.final_url}, not {final_url}")
                page["reduced_motion_violations"] = {"status": "RUN", **mo}
            finally:
                pg.close()
        else:
            page["reduced_motion_violations"] = {"status": "NOT RUN", "reason": "pass --reduced-motion to run this check"}
        page["measured_at_width"] = widest
        page["sloplint"] = run_sloplint(local)
        br.pump(0.05)
        return {
            "schema": SCHEMA, "status": "ok", "exit_code": 0,
            "target": {"input": args.target, "url": url, "final_url": final_url,
                       "redirected": _nofrag(final_url or "") != _nofrag(url), "is_local_file": local is not None},
            "engine": {"name": "chrome-cdp-pipe", "driver": "python-stdlib", "chrome": ver.get("product"),
                       "protocol_version": ver.get("protocolVersion"), "python": platform.python_version()},
            "containment": {"downloads": "denied", "download_attempts": len(br.downloads), "documents_blocked": blocked},
            "options": {"breakpoints": bps, "full_page": bool(args.full_page), "reduced_motion": bool(args.reduced_motion),
                        "timeout": args.timeout},
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "duration_s": round(time.monotonic() - t0, 2),
            "breakpoints": bp_reports,
            "page": page,
        }
    finally:
        if br:
            try:
                br.drain_downloads()
            except (ProbeExit, CdpError):
                pass
            br.close()
        for _ in range(3):
            shutil.rmtree(profile, ignore_errors=True)
            if not os.path.exists(profile):
                break
            time.sleep(0.3)
        slot.close()


def _arg_parser():
    ap = argparse.ArgumentParser(description="Render a page in headless Chrome at several widths; emit screenshots and report.json.")
    ap.add_argument("target", help="http(s) URL, file:// URL or local path")
    ap.add_argument("--out", required=True, help="output directory (created)")
    ap.add_argument("--breakpoints", default="375,768,1440", help="comma-separated widths, default 375,768,1440")
    ap.add_argument("--full-page", action="store_true", help="also write full-<width>.png")
    ap.add_argument("--reduced-motion", action="store_true", help="also audit the page under prefers-reduced-motion: reduce")
    ap.add_argument("--timeout", type=int, default=60, help="seconds per page load or protocol call (default 60)")
    return ap


def _on_signal(code, name):
    def handler(signum, _frame):
        signal.signal(signum, signal.SIG_IGN)   # cleanup in the finally blocks must not be interrupted again
        raise ProbeExit(code, f"{name}")
    return handler


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    out = None
    try:
        args = _arg_parser().parse_args(argv)
    except SystemExit as e:   # argparse exits 2: still make sure a stale report cannot outlive this failure
        pre = argparse.ArgumentParser(add_help=False)
        pre.add_argument("--out")
        known, _ = pre.parse_known_args(argv)
        if e.code and known.out:
            try:
                o = Path(known.out).expanduser()
                prepare_out(o)
                write_failed(o, None, 2, "usage error")
            except ProbeExit:
                pass
        raise
    signal.signal(signal.SIGTERM, _on_signal(143, "terminated"))
    signal.signal(signal.SIGINT, _on_signal(130, "interrupted"))   # also when the parent started us with SIGINT ignored
    try:
        out = Path(args.out).expanduser()
        prepare_out(out)
        if args.timeout < 1:
            raise ProbeExit(EXIT["usage"], "--timeout must be >= 1")
        report = probe(args, out)
        (out / "report.json").write_text(json.dumps(report, indent=2) + "\n")
        n_over = [b["width"] for b in report["breakpoints"] if b["overflow_x"]]
        print(f"ok: {len(report['breakpoints'])} widths in {report['duration_s']}s; overflow_x at {n_over or 'none'}; "
              f"report {out / 'report.json'}")
        return 0
    except ProbeExit as e:
        code, msg = e.code, e.msg
    except CdpError as e:
        code, msg = EXIT["browser"], f"protocol error: {e}"
    except Exception as e:   # noqa: BLE001 - last resort, keeps the contract (non-zero, one line)
        code, msg = EXIT["other"], f"unexpected {type(e).__name__}: {e}"
    print(f"probe: {msg}", file=sys.stderr)
    if out is not None and out.is_dir():
        write_failed(out, args.target, code, msg)
    return code


if __name__ == "__main__":
    sys.exit(main())
