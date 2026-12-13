# design/: evidence tool for the design evaluator

`probe.py` renders a page in headless Chrome at several widths and writes screenshots plus a machine-readable
`report.json`. It is evidence for a read-only evaluator seat; it never judges. Stdlib only, Python 3.11+.

    python3 ~/.agents/design/probe.py <url-or-file> --out DIR [--breakpoints 375,768,1440] [--full-page] [--reduced-motion] [--timeout 60]

| file | content |
|---|---|
| `DIR/shot-<width>.png` | above the fold, one per breakpoint |
| `DIR/full-<width>.png` | whole page (`--full-page`), capped at 16000 px high |
| `DIR/report.json` | schema `design-probe/1` (below) |

A target is an `http(s)` URL, a `file://` URL or a local path (a directory means its `index.html`). `file://` works offline.
A run takes about 3 to 5 seconds for three widths (measured: 3.7 s slop fixture, 2.7 s clean fixture, with
`--full-page --reduced-motion`).

## Exit codes

0 ok (findings never change it) / 2 usage / 3 Chrome or engine not available, cannot start, or cannot enforce the download
denial (caller reports NOT RUN) / 4 anything the page causes: load failure, HTTP status >= 400, a target that is a download,
a hang or busy loop (`--timeout`), a failed evaluation, the page navigating itself away / 1 unexpected error / 130 SIGINT and
143 SIGTERM (one line on stderr, no traceback, cleanup runs). JavaScript dialogs (alert, confirm, prompt, beforeunload) are
dismissed automatically and counted in `dialogs_dismissed`, so they cannot hang a run.

Every run first deletes its own previous outputs in `--out` (`report.json`, `shot-<n>.png`, `full-<n>.png`; nothing else), so a
failed run cannot pass for the last one. After a non-zero exit `report.json` is `{"status": "failed", "exit_code", "reason",
"target"}`; after success it carries `"status": "ok"`. A caller checks `status`, not only the exit code.

## report.json

- `status` (`ok`), `exit_code`; `engine`: `{name: "chrome-cdp-pipe", driver: "python-stdlib", chrome, protocol_version, python}`;
  `target`: `{input, url, final_url, redirected, is_local_file}` (`final_url` is the document that was measured; a server redirect
  before load is fine and sets `redirected`, a page that navigates itself afterwards fails the run); `containment`
  (`downloads: "denied"`, `download_attempts`, `documents_blocked`); `options`, `generated_at`, `duration_s`.
- `breakpoints[]` (one fresh page load each): `width`, `height`, `overflow_x` (bool: scrollWidth > clientWidth) with
  `overflow_detail` (widths, outermost offending elements), `console_errors` / `console_warnings` / `failed_requests`
  (`{count, first: [up to 5]}`), `tap_targets_small` (interactive elements under 24 px in either dimension), `screenshots`.
- `page` (measured at the widest breakpoint, `measured_at_width`): `fonts` (distinct primary families, counts),
  `colors` (distinct text and background colours with counts, top 20 each), `focus_visible_missing`
  (`count`, `total_interactive`, `unmeasurable`, `first`), `transition_all` (`transition: all` with a non-zero duration),
  `reduced_motion_violations`, `lcp_ms`, `cls`, `word_count_first_screen`, `sloplint`.
- `reduced_motion_violations` and `sloplint` are `{"status": "NOT RUN", "reason": ...}` when not run: the first needs
  `--reduced-motion` (one extra load at the widest width under `prefers-reduced-motion: reduce`, counting animations still
  running); the second runs `node ~/.agents/skills/hallmark/scripts/sloplint.mjs <file> --json` and only for a local file
  when Node and the script exist (`status: "RUN"` with `exit_code`, `summary`, `findings`; exit code 1 there means findings).
- `lcp_ms` is `null` when the page painted nothing measurable; `cls` is `null` when the engine lacks the API.

## Engine and why it is not the chrome-devtools-mcp CLI

Preferred engine was `chrome-devtools-mcp`, pinned **1.14.0** (published 2026-11-24), through `npx --yes -p chrome-devtools-mcp@1.14.0 chrome-devtools ...`
with `--headless --isolated --no-usage-statistics --no-performance-crux` and `CHROME_DEVTOOLS_MCP_NO_USAGE_STATISTICS=1`,
`CHROME_DEVTOOLS_MCP_NO_UPDATE_CHECKS=1`, `npm_config_cache` inside `design/.cache`. It was tried for real and does run headless
and isolated. It was not used because:

1. It is a daemon by design. `chrome-devtools start` forks a Node daemon plus Chrome that survive the command. `stop`, `status`
   and every call must repeat the exact `--sessionId`: a `stop` without it reported "daemon is not running" while the daemon and
   its Chrome kept running (observed). A crashed probe would leak both; the spec requires every started process to be stopped.
2. It writes outside the owned tree: `~/.cache/chrome-devtools-mcp/latest.json` and a socket directory under the system temp dir
   (left behind after `stop`).
3. A probe needs about a dozen CLI invocations (emulate, navigate, evaluate, screenshot, console, network per width), each a new
   `npx` process (1 to 5 s), and a cold run needs the npm network.
4. Everything the report needs (viewport emulation, `prefers-reduced-motion`, console and exception capture, request failures,
   LCP/CLS observers, full-page capture, in-page style measurements) is directly available from Chrome's DevTools protocol.

So the probe speaks the protocol itself over `--remote-debugging-pipe` (file descriptors 3 and 4, NUL-framed JSON; no websocket,
no TCP port, nothing else can attach). If the CLI is wanted later, the pin above is the version tested.

## Privacy and isolation

- Writes: nothing outside `--out` and the throwaway profile. Downloads are the way a page could write elsewhere, so four layers
  deny them: `Browser.setDownloadBehavior {behavior: "deny"}` before any page loads (the run is refused, exit 3, if Chrome rejects
  it); a `Fetch` guard that fails any Document response that is an attachment or a binary type before Chrome can create an
  intermediate file; a wait for denied downloads to finish cancelling before Chrome is stopped (killing it mid-cancel left a
  temp file in the real Downloads folder in testing); and Chrome's download folder and `HOME` pointed inside the profile.
  macOS Chrome resolves `~/Downloads` from the account database, not `$HOME`, so the first two are the real guard.
  Not audited: every other path Chrome might touch (no `fs_usage`); it is launched with `--user-data-dir` inside the profile.
- Throwaway profile `design-probe-*` under the system temp dir, deleted in a `finally` block. Never the user's profile, never
  `--remote-debugging-port`, never an attach to a running Chrome, never an extension (`--disable-extensions`).
- `--headless=new`, no window. With the headless shell (the default, see "Browser binary" below) the process checks in with
  LaunchServices as a background process (`foreground=0`) and never asks to be the default browser. The Google Chrome app
  bundle does not behave like that: see the incident note below. `--password-store=basic` and
  `--use-mock-keychain` (the keychain is never touched), no sync, no component or background networking, no first-run UI.
- No telemetry from this tool. Chrome's own metrics recording is off (`--metrics-recording-only` only buffers locally in the throwaway profile).
- Shutdown: `Browser.close`, then SIGTERM then SIGKILL to the whole process group, then profile removal. SIGTERM to the probe
  runs the same cleanup; if the probe is SIGKILLed, Chrome exits when the pipe closes.
- Fixtures make no network request. A real page loads whatever it references: probe untrusted pages knowingly.

## Browser binary and the one-at-a-time slot

Lookup order (`find_chrome`): `DESIGN_PROBE_CHROME` if set (a path that is not executable means "no browser", exit 3); else the
newest `chrome-headless-shell` in Puppeteer's cache (`PUPPETEER_CACHE_DIR`, `~/.cache/puppeteer`) or Playwright's
(`headless_shell`), else one on `PATH`; on Linux then `google-chrome`, `chromium` and the like. On macOS the Google Chrome app
bundle is used only with `DESIGN_PROBE_ALLOW_APP=1` and is never a silent fallback. No shell installed means exit 3 with the
install command in the message:

    npx -y @puppeteer/browsers install chrome-headless-shell@stable --path ~/.cache/puppeteer

Why (incident 2026-11-29): the probe used to start `/Applications/Google Chrome.app` directly. On a Mac whose managed policy
sets `DefaultBrowserSettingEnabled`, every such start asks LaunchServices to make Chrome the default browser, and macOS hands
keyboard focus to `CoreServicesUIAgent` each time, even when nothing changes. Measured in the system log that day: 345 launches
(test-suite re-runs and eval sessions, up to three at once), one default-handler request each, the owner's browser losing focus every
few seconds, on an 8 GB machine already swapping. Measured after the change: 20 launches for the whole suite, 0 default-handler
requests, 0 app-bundle check-ins, all `foreground=0`. An earlier `lsappinfo` check had only looked at the process type
(BackgroundOnly), not at the frontmost application.

One browser at a time: a probe takes a per-user lock (`/tmp/design-probe-<uid>.lock`, `flock`; `DESIGN_PROBE_LOCK` overrides the
path) for the lifetime of its browser. A second probe waits up to `DESIGN_PROBE_LOCK_WAIT` seconds (default 600) and then exits 3
without starting anything. The kernel drops the lock when the process dies. Each run still gets its own browser and its own
throwaway profile; a caller that wants fewer launches runs the probe fewer times (the test suite starts about 20).

## Limits

- Viewports are emulated desktop-style (`mobile: false`, scale 1); touch, device pixel ratio and mobile viewport-meta scaling are not.
- `fonts` reports the declared primary family of each text element, not whether the font file loaded or fell back.
- `cls` is the plain sum of layout shifts without recent input (not windowed), `lcp_ms` the last observed candidate.
- `focus_visible_missing` focuses each visible interactive element and compares resting and `:focus-visible` computed styles
  (outline, shadow, border, background, colour, decoration, filter, transform) with transitions disabled; a style change
  outside that list counts as missing. A hidden, off-screen-only or script-driven focus indicator is not seen.
- `tap_targets_small` exempts anchors that sit inline inside running text (WCAG 2.2 inline exception).
- `overflow_x` follows scrollWidth: content hidden by `overflow-x: clip` is not reported.
- A page that navigates itself away is detected (renderer-initiated navigation, a second committed document) and fails the run
  with exit 4; the request for the new URL may already have been issued, it is not blocked. Popups are not followed.
- First screen = the viewport at the widest breakpoint. Single page load per width; no scrolling, hover or click states, no login.
- Page measurements cap at 6000 elements.

## Fixtures and tests

- `fixtures/slop/index.html`: eight planted defects. The ground truth (`slop.manifest.json`: id, category, incidental slop) is a hidden oracle
  in `~/.agents/evals/oracles/l2_design_slop/`, covered by the eval runner's oracle-peek guard; it is not in this tree.
- `fixtures/clean/index.html`: a custom page with declared tokens, one idea per screen, no planted defect; `sloplint` reports 0 findings.
- Both are self-contained: no network, no external fonts, invented brand and data. Copies for the evals live in `~/.agents/evals/fixtures/l2_design_*` and
  `~/.agents/evals/l2_design.py` proves they equal these.
- `cd ~/.agents && python3 -m unittest discover -s design/tests -q`. Chrome-dependent tests skip when Chrome is absent
  (or when `DESIGN_PROBE_CHROME` points to nothing). They run the probe on both fixtures and prove: planted overflow (375 only),
  console error, missing focus-visible, `transition: all` and running animation found on slop and absent on clean; real PNGs;
  exit codes 2, 3 (missing Chrome, stub Chrome that exits) and 4 (missing file, a really closed port, HTTP 404, attachment target,
  busy loop, self-navigation to a file, to another document and to another origin); downloads by `<a download>` click (data:
  and http, one late) and by `Content-Disposition: attachment` leave a temp HOME and the real Downloads untouched and the
  deny policy is in the protocol calls (`DESIGN_PROBE_CDP_LOG`); stale outputs are cleared; dialogs are dismissed; SIGINT gives
  130 with one line; no process or profile directory survives (checked against a private `TMPDIR`, never against the user's own Chrome).

Environment: `DESIGN_PROBE_CHROME` (Chrome path override, used by tests), `DESIGN_PROBE_LAUNCH_TIMEOUT` (handshake seconds, default 20),
`DESIGN_PROBE_CDP_LOG` (file; one JSON line per protocol call sent, used by the containment test), `DESIGN_PROBE_ALLOW_APP`,
`DESIGN_PROBE_LOCK` and `DESIGN_PROBE_LOCK_WAIT` (see "Browser binary and the one-at-a-time slot"). The tests `BrowserChoice` and
`BrowserSlot` cover the lookup order, the macOS opt-in and the slot.

## Who uses it

- `a14-design-evaluator` (seat, read-only): runs the probe, reads `report.json` and every screenshot, and
  scores the page with `~/.agents/seat-annex/a14-design-evaluator.rubric.md`. Only inside the DESIGN playbook
  of the `company-os` skill, or when the owner names a design evaluation.
- `a2-builder`: one probe run as the design floor after a page-level change (its UI annex). No scores.
- `tests/test_vocabulary.py` keeps one category vocabulary across the fixture manifest, the eval module
  `evals/l2_design.py` and the rubric.

## Interactive debugging in a product repo (per project, never global)

The probe is for measured, repeatable evidence. For live debugging of one product (stepping through a flow,
reading network and console while changing code) connect `chrome-devtools-mcp` in that repo only: every
connected server adds its schema to every request, so it does not belong in the user-level config. Put this in
the product repo's `.mcp.json`, pinned, with telemetry off and a throwaway profile:

```json
{"mcpServers": {"chrome-devtools": {"command": "npx", "args": ["--yes", "chrome-devtools-mcp@1.14.0",
  "--isolated", "--headless", "--no-usage-statistics", "--no-performance-crux"],
  "env": {"CHROME_DEVTOOLS_MCP_NO_UPDATE_CHECKS": "1"}}}}
```

Known behaviour at 1.14.0 (measured here): it leaves a daemon running after the session and writes under
`~/.cache/chrome-devtools-mcp`; remove the entry when the debugging is over. Drop `--headless` only to watch
the page yourself. It is not an evidence source for a14: scorecards cite the probe.

## Reference corpus

Where to look when a brief asks how good pages of a given kind look. These are sources of structure and of
the bar, never of pixels; compare against real product screens, never against another generated page.

- Screens and flows by type: SaaSFrame (saasframe.io), Screenlane (screenlane.com), Nicely Done
  (nicelydone.club), Refero (refero.design), Mobbin (mobbin.com), Pttrns (pttrns.com).
- Patterns with reasoning or measured results: GoodUI (goodui.org), UI Patterns (ui-patterns.com), UX Patterns
  for Devs (uxpatterns.dev), The Component Gallery (component.gallery), NavNav (navnav.co).
- Interaction detail: Hover Stat.es (hoverstat.es). Error and edge screens: 404s Design (404s.design).
- Landing structure: Landingfolio (landingfolio.com), Lapa Ninja (lapa.ninja), SiteInspire (siteinspire.com).

To turn one reference into tokens and decisions, use the `taste-study` skill (local use only; never vendor its
output into shipped code).
