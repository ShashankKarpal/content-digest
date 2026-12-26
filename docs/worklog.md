# docs/worklog.md

## Worklog — Content Digest App

Append a dated note after every major session. Keep entries concise.

---

## 2026-11-25

- Fleet security audit H4 (owner go): do_POST runs the token check and the cookie same-origin check before the inbox write, so only authenticated, same-origin or bearer ingests reach inbox.json (4abacb7, fb21e30). A refused capture shows only as a 401 line in the server log.
- requirements-server.txt: the serving host's exact package set, certifi and urllib3 raised past their advisories; installed into a clean python3.14 environment and the full suite passed there (145).
- Reviews: an independent reviewer, /code-review medium and /security-review (no findings).
- Deployed 16:03 with the owner watching: Auto Deploy pulled b7da690, the pinned packages went in (certifi, urllib3 only), bind_addresses switched on (loopback plus the tailnet address), server restarted 16:04. A no-token capture got 401 with inbox.json unchanged; the owner's Shortcut capture at 16:06 got 200 and was saved. README bind sentence now states it as live.
- Commits after 3e17253 are SSH-signed. The serving host deploys only commits signed by the owner's key, or one the owner accepts by hand after review; anything else stays undeployed and the old code keeps running.

## 2026-07-31

**Session type:** Bug hunt + hardening (junk-item outbreak).

**What happened:**
- Diagnosed 7 junk items in the live KB ("Short Title Needed", "lnkd.in Redirect", "Agree & Join LinkedIn", "Learn More", "Untitled Article", 2 more): lnkd.in and linkedin.com fetches return HTTP 200 whose visible DOM is an authwall/interstitial; trafilatura extracted that boilerplate and the model summarized it. r.jina.ai also returns error bodies ("request timed out") with HTTP 200 that passed the old len>100 check. example.com and the server's own /view URL had no gate at all.
- extractors.py: new fetch_linkedin_content (JSON-LD SocialMediaPosting + og:description, authwall/signup-redirect detection, exclusive routing so the generic path never runs on LinkedIn). Short-link resolution in normalize_url (lnkd.in, bit.ly, t.co, and friends) so short links dedupe and store under the canonical target URL.
- server.py: three quality gates. (1) _blocked_url_reason: placeholder domains, localhost, private/CGNAT IPs. (2) _junk_content_reason: interstitial/authwall/proxy-error markers + minimum length/word-diversity, applied to all content paths including browser capture and the jina fallback. (3) _junk_analysis_reason: model can return {"unusable": true}; junk titles/summaries rejected post-analysis. New failure type "quality" (amber badge). Rejected pages become visible, retryable failures; never saved items.
- Verified live from residential IP: all 4 failing lnkd.in links now extract real post text; the ugcPost authwall fails clean; gates pass 22/22 unit checks with zero false positives on control articles.
- Purged the 7 junk items from the live KB via /delete (129 -> 122 items).

**Next session should start with:**
- Deploy to M1 (git pull + LaunchAgent restart; SSH from the MacBook is password-gated so it needs a manual run).
- Re-save the 4 lnkd.in links after deploy to confirm end-to-end.

**Session type:** Strategic brief + full v0.4 build.

**What happened:**
- Live research settled the Reddit question: API approval permanently unobtainable (Responsible Builder Policy, Nov 2025); .json endpoints dead (Dec 2025); old.reddit HTML verified working from residential IP; arctic-shift archive verified as fallback.
- Built extractors.py (Reddit, YouTube transcripts, X via fxtwitter, URL normalization). All extractors tested live against real URLs before integration.
- Integrated into server.py: extractor dispatch, browser-content passthrough, output validation, item states + /state, /ask with local embeddings + keyword fallback, auto-retry + inbox reconciliation.
- UI: state buttons and filter, ask box with cited answers. Daily brief: state pills, archived excluded.
- Rebuilt the Chrome extension in-repo (extension/) as a generic rendered-page capture layer.
- Found and fixed a silent production breakage: Groq fallback dead on two counts (decommissioned model, UA block).
- End-to-end test on isolated environment passed: Reddit save, passthrough save, state set, ask answered with sources.

**Same day, post-deploy hardening (all verified live on M1):**
- Deployed v0.4 to M1 over SSH: deps installed, nomic-embed-text pulled, 96 items backfilled with embeddings, LaunchAgent restarted.
- Fixed menu bar 401: client.py now reads auth token from secrets.json (placeholder had shipped in the sanitized file); client timeout 5s to 15s.
- Fixed timeouts: server moved to ThreadingHTTPServer; a slow /ask no longer blocks the iPhone shortcut or extension.
- Fixed duplicate saves: canonical URL identity per source (reddit /s/ and redd.it links resolved and collapsed to one thread URL, youtu.be to watch?v=, twitter.com to x.com, LinkedIn rcm/trk stripped). One-time migration merged the existing duplicate and pruned orphan embeddings.

**Next session should start with:**
- Verify morning brief renders state pills on a real send.
- Watch the first auto-retry sweep log on the M1.

---

## 2026-04-07

**Session type:** Planning and setup.

**What happened:**
- Karl reviewed the project over WhatsApp and a call. Full feedback synthesized.
- Key points: replace regex with trafilatura, fix delete persistence, adopt one-behavior-per-version discipline, set up repo-local markdown OS, use GitHub Desktop for pushes.
- Confirmed local repo linked to GitHub via GitHub Desktop.
- Created full markdown OS: CLAUDE.md and all docs/ files.

**Decisions made:**
- Replace regex with trafilatura (highest priority fix).
- Fix delete persistence before any new features.
- v0.1 exit criterion: Karl review and sign-off.
- GitHub Desktop for all commits, no CLI required.

---

## 2026-04-08

**Session type:** Code fixes and audit.

**What happened:**
- Ran Karl's full audit against app.py. Nine issues found, four classified must-have for v0.1.
- Fix 1: Replaced regex with trafilatura. Tested with real article URL. Summary quality confirmed cleaner.
- Fix 2: Added fetch failure guard. If trafilatura returns None, LLM is not called. User gets notification.
- Fix 3: Fixed persistent delete. Added /delete endpoint. JavaScript dismissItem now POSTs to localhost:7778/delete. CORS headers added. Tested and confirmed working.
- Fix 4: Added auth token. Requests to /add without correct Bearer token rejected with 401. iPhone shortcut updated and tested.
- All four fixes committed and pushed to master.
- docs/ added to .gitignore (internal development notes, not for public repo).
- README updated to reflect v0.1 fixes and setup instructions.

**Next session should start with:**
- Test 10 varied URLs across content types.
- Confirm deduplication is working.
- Signal Karl for v0.1 review.

---

## 2026-08-17

**Session type:** Security hardening + the resurfacing loop (account 2, post-audit build).

**What happened:**
- Feature 4 (commit 90c6614): auth on every POST endpoint, token-gated /view with a derived session cookie, trusted-source guard (loopback/RFC1918/Tailscale CGNAT only), placeholder tokens treated as unset. Credential roll: new random 64-hex auth_token on both machines, Groq key emptied on both. Issue #2 closed. 14/14 isolated auth checks plus live verification with a save round-trip.
- Micro-patch (df47d56): Locked page gained an in-page token form so installed PWAs (own cookie jar, no address bar) can unlock themselves.
- Features 1+3 in one sitting: daily brief resurfaces up to 3 backlog items (pure-arithmetic scorer: age x relevance, act first, category-diverse, 5-day cooldown) with HMAC-signed one-tap Act/Later/Archive links (72h expiry, GET /triage); decay sweep auto-archives untouched items past TTL (News 7d, default 21d) or after 3 ignored resurfacings, stamped auto_archived_at, reported in the brief. resurface.json tracks strikes; brief_last.html keeps the last render; --dry-run renders without sending or consuming strikes.
- server_base moved to config.json (runtime, never committed). Tailnet dependency of one-tap links documented in README.

**Next session should start with:**
- Feature 2 (triage deck in /view), then feature 5 (repo truth pass, publish docs/ minus session-handoff.md after redaction, delete the Karl sign-off rule from roadmap.md).

**Same day, feature 2 (triage deck):**
- /view gained a Review (N) button and a full-screen one-card-at-a-time deck: Act / Later / Archive / Skip buttons, keyboard a/l/x/space/esc, position counter, explicit completion state. Max 10 cards per deck.
- Same scorer as the brief: server.py imports pick_resurfaced from daily_brief.py (limit param added). One fatigue ledger (resurface.json): the brief's morning picks are on cooldown for the same-day deck, and deck skips stamp cooldown plus a strike so the next brief never repeats them.
- New POST /deck/skip (authed, excluded from inbox capture). Verified isolated: deck capped at 10, act first, cooldown/archived/fresh excluded, skip 401 unauth, skip updates ledger and disappears from both surfaces, brief still capped at 3.

**Same day, feature 5 (repo truth pass + docs publication):**
- Deleted app.py (legacy pre-v0.4 pipeline), app.py.backup, config.json.save, test_fix_verification.py. Added requirements.txt.
- server.py BASE_DIR now anchors to the file's own directory (was home-anchored; on the dev machine it silently pointed at a nonexistent path).
- README truth pass: install section now starts server.py/client.py (app.py was the documented entry point months after it died), LM Studio claim removed (code speaks Ollama only), v0.5 row added, v1 marked data-gated, Close the loop feature section added.
- roadmap.md: v0.5 delivered section, killed list from the red team audit recorded, sign-off rule retired (dead protocol, owner decision 2026-08-17).
- docs/ published to the public repo minus session-handoff.md, after a redaction pass (LAN and tailnet IPs, credential specifics, account identifiers).

## 2026-09-02: security pass from the fleet audit (account 1 Cowork)

Read-only audit report in the owner's fleet roadmap inbox; fixes verified against a scratch copy of the server on a spare port before pushing (unauthenticated `/add` returns 401 and its inbox row carries `authed: false`; a 1.1 MB body returns 413; a cookie-authenticated POST with a foreign `Origin` returns 403 while the same request with a bearer token passes; the `/view` script block no longer contains a raw `</script>` when an item title does; `_reconcile_inbox()` returns nothing for unauthenticated rows).

- Closed the pre-auth inbox reconcile path: `_record_inbox` stores whether the request was authenticated, the sweep re-queues only authenticated rows, and the inbox is capped at 500 entries. Unauthenticated LAN peers could previously have the server fetch, summarise and save any URL within six hours.
- Stored XSS in `/view`: inlined JSON escapes `</`, every `href` goes through `safeHref()` (http and https only, `rel="noopener"`).
- SSRF: `_blocked_url_reason` now rejects non-http schemes and empty hosts, checks IPv6 literals and `*.localhost`, resolves the hostname and rejects any address in loopback, private, link-local, reserved or CGNAT (tailnet) ranges, and re-checks the post-redirect URL after the direct fetch. Remote reads are capped at 2 MB (server and extractors), POST bodies at 1 MB.
- Cookie-authenticated POSTs must be same-origin (`Origin` or `Sec-Fetch-Site`); bearer requests are exempt because the token is a deliberate machine credential.
- `ai` failures are retried like `fetch` failures (an Ollama outage used to make every save in the window a permanent failure). `/delete` runs under `data_lock`; every `knowledge.html` write is atomic (tmp then rename).
- Extension 0.5.0: token moved from `chrome.storage.sync` to `chrome.storage.local` (re-enter it once in Options), and failed captures are queued locally and replayed every 15 minutes via `chrome.alarms`, so a capture made off the tailnet lands when the server is reachable again.
- `loopcheck-history.txt` added to .gitignore (it was untracked and unignored).
- Correction (see 2026-09-03): the 0.5.0 storage move shipped without a migration, so it neither preserved the settings nor actually removed the token from sync.
- Deferred to the fleet roadmap: runtime watchdog (heartbeat, brief health line, M4 observer), weekly act-rate rollup inside the brief, explicit loopback plus tailnet bind, `/view?token=` in the client, dead `OLLAMA_URL` setting, `TZ` constant.

## 2026-09-03: extension 0.5.1 — the migration 0.5.0 forgot

The 0.5.0 storage pass (2026-09-02) flipped every `chrome.storage.sync` call to `chrome.storage.local` and shipped **no migration**, which caused two things:

- **Silent config loss.** On upgrade `storage.local` was empty, so both the options page and the service worker fell back to the hardcoded `DEFAULTS` — server `http://localhost:7778`, empty token. Nothing prompted, nothing errored at save time; captures just started failing against a server that was not there.
- **The token never actually left sync.** The old 64-char bearer token stayed in `chrome.storage.sync` and kept replicating to the Google account. Moving the *read* to local without purging the old *write* location closed nothing: the exposure the security pass was written to fix survived it intact.

Fix, in `background.js` `chrome.runtime.onInstalled`:

- One-time migration guarded by `migratedFromSync` in `storage.local`, so it never runs twice and never re-fills a key the user has since typed in.
- Migrates every key the options page manages (`server` and `token`, not just the token), writing each only when `storage.local` has no non-empty value for it. Local always wins.
- Calls `chrome.storage.sync.clear()` unconditionally once the copy is written, including when there was nothing to recover — leaving the token there is the bug.
- Wrapped in try/catch at every step: an unreadable or empty sync store still sets the guard and still attempts the clear, and the listener never throws. One console line per path taken.

Manifest bumped to 0.5.1. The options-page comment no longer tells the user to re-enter the token by hand, and the README upgrade note matches. Verified by `node --check` on both JS files, `json.tool` on the manifest, and a walkthrough of fresh install / upgrade-with-sync-token / upgrade-where-a-token-was-already-typed.

## 2026-09-03: extension 0.6 capture rewrite, paste-first popup

- Replaced automatic toolbar submission with a popup. The URL field opens
  empty; the user pastes the exact URL and clicks Send to Content Digest. The
  popup shows a working state, then the honest outcome (saved, already saved,
  queued, refused, failed), plus Save current page, Open Content Digest,
  Settings, a collapsed recent-activity list, and the retry queue count.
  Manual paste is the primary workflow; page and right-click capture are
  optional conveniences.
- Added right-click target capture in `content.js`. LinkedIn posts resolve from
  a post permalink or `urn:li:activity` ancestor when present. Because the
  current LinkedIn markup exposed neither for real posts, a narrow main-world
  bridge (`bridge.js`, LinkedIn only) observes LinkedIn's own Copy link to post
  action during an explicit post resolution. Feed containers are refused when
  no item identity can be proven.
- Added extension-side wrapper decoding (LinkedIn safety/go, Google, Facebook,
  Reddit, href.li, away.vk.com). A safety wrapper that yields a bare
  `lnkd.in/<code>` uses the containing post identity or is refused. Post-shaped
  `lnkd.in/p/<code>` links are resolved in the extension to the direct
  `linkedin.com` permalink before POSTing.
- Moved extension submissions to `/add_sync`, with distinct saved, duplicate,
  failed, invalid, configuration, and queued feedback. Authentication and
  network failures now enter the existing 15-minute queue instead of vanishing.
- Fresh installs no longer materialize a fake localhost setting. Existing
  local values and the guarded sync purge are preserved; manifest bumped to
  0.6.0 so the update event runs. Options gained Test connection (`GET
  /health`, then authenticated `GET /failures`).
- Automated: `node tests/extension_acceptance.test.js` passed 46 assertions at
  handoff, then 62 after fixtures were added for the two refusal paths that
  correspond to the real feed right-click and safety-wrapper captures, plus
  static guards on the bridge (LinkedIn only, MAIN world, no logging, storage,
  or network) and the content script (single scoped listener, removed on
  finish). All extension JS files passed `node --check`; the manifest passed
  `python3 -m json.tool`; `git diff --check` passed; `server.py`,
  `extractors.py`, `client.py`, `daily_brief.py`, `.gitleaks.toml`, and the
  gitleaks workflow are unchanged.
- Live on the M4 (Chrome, unpacked): version 0.6.0 was reloaded. The popup was
  visually verified: empty URL field, Send to Content Digest, Save current
  page, Open Content Digest, Settings, Ready status, and the existing retry
  queue count. A real LinkedIn short post URL pasted into the popup showed the
  working state, was resolved, reached the server as the direct linkedin.com
  post URL with valid authentication, and the server honestly reported that it
  already existed (the same post was already saved). Earlier in the day a
  toolbar capture of the LinkedIn feed itself was refused, and after the
  resolver correction a right-click on a real post used LinkedIn's own Copy
  link to post action and reached the server through the normal authenticated
  path. Open Content Digest was not clicked in the final run because it
  performs the one-time authenticated view handoff.
- Not tested live (owner approval needed, destructive or state-changing):
  wrong or removed token, changed server address, clean-profile
  uninstall/reinstall migration, deleting the historical `/feed/` item. These
  paths have automated coverage only. The historical `/feed/` knowledge item
  and the roughly three queued captures in extension storage were left intact.
- No commit and no push had occurred at handoff.

## 2026-09-05: D6 weekly loop check, the measurement instrument (account 2 Cowork)

Measurement phase, no product change. Live counts at start: 179 items, act 0,
revisit 2, archive 147 (all by decay), 30 untouched; the server logged no
requests and `set_item_state` recorded neither when nor from where a state
changed, so the 09-17 read could not tell an email tap from a deck action.

- `server.py`: `set_item_state(url, state, source)` stamps `state_changed_at`
  and `state_source` on the item and appends one JSON line (at, url, from, to,
  source) to `triage_log.jsonl`. Sources: `triage-link` (brief), `deck`,
  `view` (knowledge base page), `api` (anything else), `decay` (auto-archive).
  Deck skips log as `to: skip`. The page and deck send their source in the
  `/state` body; it is allowlisted and only ever used for the log.
- `daily_brief.py`: `weekly_rollup`, `format_loopcheck_row`,
  `format_loop_line`, `append_loopcheck_row` (pure functions), plus
  `--weekly [--dry-run]`. The Monday brief carries a "Loop this week" line and
  appends a dated row to `loopcheck-history.txt` (once per date). Exclusion
  windows and the 2026-08-17 baseline are constants; clean days are subtracted
  in both the week and the since-baseline figures.
- `tests/test_daily_brief_rollup.py`: 11 unit tests, stdlib only. A temp-dir
  server run proved the three sources and the row end to end before commit.
- `.gitignore`: `triage_log.jsonl` (runtime data). No new runtime `.py`, so the
  host deploy list is unchanged.
- Retires the external weekly SSH loop-check task once the first row is
  written on the host; that task failed exactly when the host was offline.

## 2026-09-05: D1 runtime watchdog (account 2 Cowork)

Second measurement instrument. The two capture outages in August were found
by the user, days late, because nothing watched the path. Now:

- `server.py`: `heartbeat.json` every 5 minutes (at, started_at, version, pid);
  `clients.json` stamps the last authenticated contact per `X-Client`
  (`mac-client`, `extension`, `shortcut`, `view`, `triage-link`, `brief`, else
  `api`); a valid signed triage tap counts as contact, `/health` polls and
  unauthenticated requests never do. `/health` now carries version,
  started_at, last_save_at, last_client_contact_at, clients and the failure
  count. A content-free request log (`[req] METHOD path status client=`) skips
  `/health` and `/assets/`; the query string is dropped so `/triage` URLs stay
  out of the log. `SERVER_VERSION` replaces the stale v0.4 banner.
- `daily_brief.py`: "Host health" line when the last save or the last client
  contact is 48 h or older (or has never happened); on a day with no client
  contact in 24 h, `save_resurface(..., strike=False)` stamps the cooldown
  without a strike (C10), so an outage cannot push items into auto-archive.
- `client.py`: polls `/health` every 15 minutes with no credentials, shows the
  result in a greyed menu row, posts one banner after two consecutive misses
  and puts `!` beside the icon, posts one recovery banner. `CD_HEALTH_URL` and
  `CD_HEALTH_POLL_SECONDS` exist for Terminal tests only. Live test against a
  closed port then a fake server: miss 1, miss 2, alert, miss 3, recovered.
  Quirk met on the way: the LaunchAgent's PYTHONHOME poisons any child Python
  (the test harness had to `env -u` it; the client itself spawns none).
- Extension 0.6.1: `X-Client: extension` on `/add_sync` and the options Test
  connection; acceptance suite 64 assertions.
- Tests: 18 unit tests in `tests/test_daily_brief_rollup.py`.
- `.gitignore`: `heartbeat.json`, `clients.json`. No new runtime `.py`.
- README: Shortcut recipe gains the header and a Show Result step; deploy
  interval corrected to the measured 15 minutes (plist changed 2026-08-18,
  every doc still said 5).

## 2026-09-05: small debts from the fleet audit, one commit (account 2 Cowork)

Behaviour-neutral for the loop; nothing the measurement can see.

- `client.py`: View Knowledge Base opens plain `/view` (audit A5). The token no
  longer lands in browser history on every click; a browser that has not been
  unlocked gets the Locked page and asks once.
- `server.py`: one `TZ` constant replaces 13 inline `timezone(timedelta(hours=4))`
  constructions (audit B9). `retry_loop` sweeps 10 minutes after start and then
  every 6 hours; the first sleep used to be 6 hours, and because every deploy
  restarts the server, a day with three deploys (2026-09-04) never swept once.
  The sweep now logs one line every time it runs, even when nothing is queued.
- README: `local_settings.py` is client-only (an `OLLAMA_URL` there is dead,
  audit B2); `config.json` keys named, the brief time belongs to the LaunchAgent
  (the unread `send_hour_dubai` and `send_minute_dubai` keys, audit B3, stay in
  the host's file until the owner removes them; not edited on the host).

## 2026-09-05: explicit bind, shipped switched off (account 2 Cowork)

Audit A8 and the switchboard pattern: bind to named addresses instead of
`0.0.0.0` plus a source regex. Shipped with the key absent, so nothing changes
on the host until the owner adds `bind_addresses` to the gitignored
`config.json`; the product is in a measurement phase and home-LAN capture
would stop if that address were not listed.

- `server.py`: `_bind_addresses_from_config()` (validates each entry with
  `ipaddress`), `_bind_servers()` (one ThreadingHTTPServer per address, retried
  for up to 120 s in 5 s steps because a private-network address can appear
  after the LaunchAgent starts; a dead address is skipped; none bound falls back
  to `0.0.0.0` with a warning). Extra servers run on daemon threads.
- `tests/test_server_bind.py`: 9 tests (config parsing, loopback bind on an
  ephemeral port, TEST-NET address skipped, retry-until-appears with a fake
  server class, one dead address does not stop the others). Live: a temp copy
  with `["127.0.0.1"]` listened on `127.0.0.1:7799` only, `/health` 200 on
  loopback and connection refused on the LAN address.
- Owner step when ready (after the 09-17 read): add the key on the host, then
  `lsof -nP -iTCP:7778 -sTCP:LISTEN` must show exactly the listed addresses and
  the phone must still save from both the tailnet and home Wi-Fi.

## 2026-10-22: v0.6, decision 14 build (account 2 Claude Code)

Owner decision 14 (2026-09-30) plus the three red-team riders, one commit per
item, each with a test and a control (the new test fails on the parent
commit): Groq fallback removed; retired POST paths answer "retired"; decay
off with a one-time restore migration; triage and resurfacing retired and the
brief slimmed; Tool category with the 48 BUILT items moved; short links
resolved hop by hop through the SSRF guard with `artifact_urls` and feed pages
refused; summary self-check without a model; `/health` reports the last sent
brief; docs and version 0.6.

- Migration rehearsed on a copy of the live data (283 items): 241
  decay-archived items restored, hand archives 0 before and 0 after, 48 moved
  to Tool (Work 34, Ideas 7, News 7), no other field changed, a second run is
  a no-op. Live counts are read from `migrations.json` on the host after the
  deploy.
- The three 2026-09-03 failure rows were already gone (checked live); the
  migration leaves `failures.json` alone apart from its backup.
- Tests: 82 Python tests and the 64-assertion extension suite, run with the
  host's Python minor version (3.14) in a scratch copy with a fake
  `secrets.json`.

## 2026-10-22: live checks and the bind stall (account 2 Cowork)

- Live checks with the owner: all four extension tests pass (wrong token
  refused and queued, changed address queued and delivered after the fix,
  clean-profile install starts empty, the `/feed/` item deleted and kept
  deleted); a signed-in LinkedIn save passes; Patreon not tested. The
  extension was absent from `/health` clients only because it had not been
  used since 2026-09-05; its first Test connection put it there. Three small
  extension follow-ups are in todo.md.
- Bind stall fixed: `http.server` calls `socket.getfqdn(host)` between bind
  and listen, and that reverse lookup of "0.0.0.0" took 35 s on the host,
  so capture refused connections for about 35 s after every restart.
  `CaptureServer` skips the lookup (server_name is used only for CGI
  variables). Both construction sites use it; two tests, both failing on the
  parent commit. A re-probe on the host at 19:00 took 0.0 s, so the stall
  depends on resolver state; the fix removes the dependency either way.
- `bind_addresses` parked by owner delegation (see todo.md).

## 2026-10-30: extension 0.6.2, the three live-check follow-ups (account 2 Claude Code)

- Popup: a capture refused with 401 or 403 now says the token was rejected
  and points to Settings; missing settings point to Settings too; a network
  failure keeps the "unavailable" text.
- Queue: a token-refused item (or one queued with no settings) is no longer
  retried every 15 minutes. The alarm skips it and stops when only such
  items wait; saving the options page retries every queued item once.
  Network failures keep the 15-minute retry. Flushes run one at a time and
  a capture queued during a flush is kept (found by the review).
- Context menu: "Cannot create item with duplicate id cd-save" came from
  `onInstalled` and `onStartup` both rebuilding the menu in one worker start;
  each rebuild now waits for the previous one.
- Manifest 0.6.2, so an unpacked reload fires `onInstalled`. One commit per
  fix, each with a test that fails on the parent commit. `/code-review
  medium` round 1 found 8 points (fixes: three commits); round 2 found 9
  (fixes: four commits: a 30 s POST timeout, the alarm created only when
  missing plus a flush at browser startup, a settings retry that stops at
  the first refusal, and an accepted capture that releases the waiting
  items); round 3 found 9 (fixes: two commits: the lnkd.in lookup times
  out too, and a flush stops at the first failure with no answer while the
  items skipped after a token refusal wait for settings too). The rest are
  recorded in the session handoff with reasons. The extension suite now
  fails when its run never finishes (before, a hung promise exited 0).
  Tests: 106 Python tests and 102 extension assertions, run from a
  `git archive` copy with a fake `secrets.json`.

## 2026-10-30: extension 0.6.3, leak audit H3 and M4 (account 2 Claude Code)

- H3: the extension's Open Content Digest sets the session cookie and opens
  plain `/view`; the Locked form posts; `/view?token=` links get a "please
  sign in" page and no cookie.
- M4: `/health` without the token answers only `ok` and the version; the Mac
  client sends its token. A negative, malformed or missing `Content-Length`
  is refused before any body read (the daily capture-path check's empty
  `POST /add` still gets 401, tested with its own curl command). Page fetches
  connect only to an address checked at connect time (DNS rebinding).
- Manifest 0.6.3. One commit per fix, each with a test that fails on the
  parent commit. Tests run from a `git archive` copy with a fake
  `secrets.json`.
- `/code-review medium`, three rounds (10, 8 and 9 findings). Fixed: a 30 s
  socket timeout; a signed-in browser on an old `?token=` link goes to plain
  `/view`; `/health` is never cached; the Mac client sends its token only to
  its own server and never onto a redirect; the popup says when the cookie
  cannot be set (background tab), checks the stored token before setting the
  cookie, and the Locked page names an out-of-date sign-in. Recorded with
  reasons in the bridge handoff: the slow-drip client, no sign-in rate limit,
  the double DNS lookup, the copied cookie derivation, 411 for a signed POST
  with no length, whitespace in the stored token.
- `/security-review`: no finding in the new code; it found an older gap in
  the same guard (a tailnet address in IPv6 form passed), fixed after the
  review rounds.

## 2026-12-11: lxml_html_clean 0.4.7 and small doc fixes (account 2 Claude Code)

- requirements-server.txt: lxml_html_clean 0.4.5 to 0.4.7 (GitHub advisories
  GHSA-vfhw-gfwp-vxfj and GHSA-5gvf-7wqf-r4cv, both on the Cleaner). How the
  server uses it: no code here imports it or calls a Cleaner; trafilatura
  imports jusText, whose only Cleaner call (its preprocessor) trafilatura
  never reaches, and the server keeps only trafilatura's plain text. So the
  exposure was low; the pin moves anyway.
- Proof in fresh Python 3.14 venvs from the pins, tests from a `git archive`
  copy with a fake `secrets.json`: before, 145 run and 1 failure (the README
  docs test, from the 2026-12 README round's "Latest changes" line); after,
  145 OK and the extension suite 121 passed.
- README: the Monthly harvest bullet is gone (the harvest is outside this
  app), and the v0.6 "Latest changes" line says "the one-at-a-time review
  loop retired", so the README test that forbids the retired words passes
  again (the test is unchanged). docs/roadmap.md: personalization moved from
  the parking lot to a new Dropped list (decision 14). docs/architecture.md:
  the host label is now "the server Mac".
- The serving host's installed package is not changed by a deploy; its
  install waits for a sitting with the owner present.
- `/code-review medium`, one round (7 findings, all in the docs; no code
  change in this round). Fixed: the README v1 row and the roadmap now both
  say Dropped (owner, 2026-12-11), with a decision-log entry, and the old v1
  section points to it; requirements-server.txt says the serving host still
  runs 0.4.5, and its "only jusText imports it" line is backed by a search
  of the installed packages (justext/core.py is the only hit; none in this
  repo). Kept by the owner's brief: the Monthly harvest bullet stays out of
  the README (docs/architecture.md still names the harvest fields).

## 2026-12-15 (request log: no crash on a malformed request)

- server.py log_request read self.path and self.headers, but http.server
  answers a request line it cannot parse (400, 414) before it sets path, and
  an over-long header line (431) before it sets headers. Such a request ended
  in an AttributeError traceback in the error log, and the client got no
  answer: 2 tracebacks on the serving host, the last one 2026-12-05. Both
  now get their 4xx answer and one log line, with "-" for what is not known,
  for example `[req] - - 400 client=-`.
- `/code-review medium`, three rounds, found older gaps in the same line, all
  fixed here: a first word that is no method was logged as sent, and so was
  any target, such as `GET http://user:pass@host/page`, `/view&token=...` or a
  pasted `/example.com/page`. The log now names a method or a path only when
  this server serves it (LOGGED_PATHS), and shows "-" for the rest. The cost:
  a HEAD, or a probe for a page that does not exist, shows as "-" with its
  status, no longer by name.
- Security review: no findings. It noted, outside this change, that other log
  lines in server.py print the first 60 characters of a saved URL; not
  changed here.
- The log rule is unchanged: method, path without query, status, X-Client;
  never a URL or a token.
- tests/test_request_log.py, 8 tests over a raw socket; one reads the routes
  out of server.py and checks each is logged by name, so a new route missing
  from the list fails it. Red on the old code, green after; seven deliberate
  breaks each turn it red (query kept, path or headers read unguarded, client
  name as sent, any method, any target with a slash, a route not listed).
- Tests: 145 before, 153 after; extension suite 121. README: no visible
  change. docs/architecture.md: no change to the system's shape.

## 2026-12-17 (no saved URL in the log)

- The request log never named the URL being saved, but 13 other lines in
  server.py and 7 in extractors.py printed the first 60 characters of it (or
  of the page it led to). None do now. The title fallback in validate_analysis
  (a save without a title gets the start of its URL) is data and is kept.
- In their place a line shows `link 1a2b3c4d`: 8 hex digits of an HMAC of the
  URL under a random key that is made at every start and held in memory only.
  It joins the lines of one link within one run; when cleaning or resolving
  changes the URL, one line says `[link] link A is saved as link B`. It cannot
  be turned back into the URL, a guessed URL cannot be checked against it, and
  the same link has another id after a restart.
- Error lines on the fetch paths now give the error's type and number
  (`HTTPError 302`, `URLError (ConnectionRefusedError 61)`, `URLError, refused
  by the address guard`), without its text: urllib puts the URL or its host
  there for a refused redirect, a bad URL or a wrong certificate. `[reject]`
  lines give the kind of refusal, without the part after the colon (it named
  the host). `[saved]` shows the id, not the title: the model can answer with
  the host as a title. The cost: less detail in the log. failures.json is
  written as before: the whole reason of a refusal, and "Could not fetch URL
  content" when every fetch path failed.
- Lines written before this change stay in the serving host's log files.
- tests/test_no_url_in_logs.py, 15 tests: each path runs with a marked URL and
  captured output, and one test reads the source for a new url[:n]. Red on the
  old code, green after.
- `/code-review medium` found the id that changed on the way, the guard's
  refusals that looked like any other error, and the host as a title; all
  fixed here; the second round found nothing. Security review: no findings.
- Tests: 153 before, 168 after; extension suite 121. README: no visible
  change. docs/architecture.md: no change to the system's shape.

## 2026-12-17 (YouTube: a blocked transcript is retried)

- When YouTube refuses the transcript request for now (RequestBlocked,
  IpBlocked or TooManyRequests), fetch_youtube_content raises RetryLater and
  the link is recorded as a "fetch" failure, which the retry sweep tries again
  (up to 3 times). Before, the generic page fetch ran next, found only
  YouTube's page footer (169 characters) and the link became a "quality"
  failure, which is never retried: Shorts shared from the phone were lost this
  way while the same link saved fine minutes later. A video without captions
  keeps the old path.
- `/code-review medium`, one round, one finding, not taken: a block now skips
  the page text, which might have held a long description. Measured on 6
  public videos, long descriptions included: the page text is the same
  169-character footer each time, under the 200-character gate, so it cannot
  be saved. The comments that called it "the title" are corrected.
- Security review: no findings.
- tests/test_youtube_blocked.py, 4 tests: 3 red on the old code, the
  no-captions one green on both. Tests: 168 before, 172 after, in a fresh
  python3.14 environment from requirements-server.txt; extension suite 121.
  README: no visible change. docs/architecture.md: no change to the system's
  shape.

## 2026-12-17 (YouTube captions in any language)

- Cause, proven live: the app asked YouTube for English captions only. The
  video that failed has one caption track, Hindi and auto-generated, and
  YouTube offers no translation for it.
- Order (owner): English captions (en, then en-GB and the like); otherwise
  another language translated to English by YouTube, the spoken language
  first; otherwise the original language as it is. A track that cannot be
  read, or holds only sound labels ("[Music]"), gives way to the next. No
  captions at all fails as before.
- A refused translation is not a reason to wait: YouTube refused every
  translation asked for in the live tests (429) while it served the same
  video's own captions. Expect the original language more often than a
  translation.
- The prompt now asks for English. Measured on the serving host's model
  without it: Hindi captions gave English, Spanish and Japanese ones stayed
  as they were, and French ones gave a Chinese summary 3 times out of 3. With
  it: 27 of 27 in English (Hindi, Spanish, Japanese, French, English).
- For captions only, the junk check counts each character of a script without
  spaces (Japanese, Chinese, Thai) as a word, and 80 of them are enough; a
  short video failed as "too short" before. Web pages are judged as before.
- The summary check skips names when a third or more of the text is in another
  script, and reads the digits of other scripts. Known and accepted: for
  captions in German or Spanish, a place name put into English can still show
  as not found, as it does for articles in those languages, and so can a
  number that Japanese or Chinese captions write in characters.
- Requests to YouTube's caption service have a 20 second limit; there was
  none. No answer in time, one that stops halfway, and a server error (5xx)
  are retried later.
- `/code-review medium`, three rounds: 17 findings, 15 fixed here, the 2
  above accepted. Security review (before the last round's fixes): no findings.
- tests/test_youtube_captions.py, 27 tests: 22 red on the old code, 5 that
  keep today's behavior green on both. Tests: 172 before, 199 after, in a fresh python3.14 environment from
  requirements-server.txt; extension suite 121. README: Features, Latest
  changes and Known limitations updated.

## 2026-12-19 (dated request log lines)

- Why: the request log had no dates, so a share that never arrived could be
  dated only by matching log lines to inbox.json captures (round Q1-4). Owner
  choice: option 1, dated server log lines.
- Every line the running server writes to stdout, its request log, now
  starts with the local date and time in the server's zone (+04), for
  example `2026-12-19 19:12:03 [req] POST /add_sync 200 client=shortcut`.
  One stamping stream (`_DatedLines` in server.py) wraps stdout when
  server.py runs as the server, before the first print, so every module's
  lines (extractors, migrations, the token warning at start) get the same
  format. A line is written whole when its newline arrives, so lines from the
  request, retry and heartbeat threads never mix. Text that never gets its
  newline is still written, as its own line, on a flush, at the end of its
  thread or when the process exits. An imported server (the tests) keeps a
  plain stdout. No saved URL appears in any line, as before.
- Not changed: stderr, which the job writes to its own error log file; the
  daily brief's own log; the Mac menu bar client's log (its own code, lines
  carry a time but no date).
- tests/test_dated_log.py, 11 tests, all red on the old code (the real
  server's line was `[req] POST /add 401 client=-`); the 3 for unfinished
  lines also red on the first version of the fix. tests/test_startup.py
  strips the stamp before it reads a line.

## 2026-12-26 (a blocked YouTube link is saved now and completed later)

- Why: on 2026-12-25 two Shorts shared from the phone were answered "failed"
  while YouTube blocked the captions, and after three more blocked tries
  nothing would try them again.
- The link is now a card at once, with YouTube's title, the channel and
  "Summary pending: YouTube blocked the captions.", and the server completes
  it later in place. Fields, schedule and rules: docs/architecture.md,
  "Pending YouTube cards".
- The answer keeps `status: "saved"`, so the Shortcut needs no change.
  Extension 0.6.4 says "Saved. The summary will follow." instead of "Done."
- Retry on a YouTube link, on a card or in the Failed list, now waits its turn
  (one lookup a minute), and a second tap while one is running is dropped.
- No data migration. Existing cards are not touched.
- A link deleted while a background try of it waits or runs, or while its
  text is being summarized, stays deleted (found in review).
- "No captions" ends the tries only when the card is more than 24 hours old
  (owner decision), because a new upload has none at first. Until then the
  card says "Summary pending: no captions yet."
- Kept as it was: page text the extension sends for a YouTube link is used as
  it is, so it also completes a pending card.
- tests/test_youtube_pending.py, 49 tests, red before the change except those
  that guard what must not change; 5 new brief tests; tests/test_youtube_blocked.py now covers the block with the title
  lookup refused too.

## 2026-12-26 (the brief tries once more)

- Why: at 07:00 that day the mail server's answer timed out and no brief was
  sent.
- `send_with_one_retry` in daily_brief.py: when the connection or the sign-in
  fails, one more try after 5 minutes. Once the email has been handed over, a
  failure stands, because a second try could deliver the brief twice. The log
  now says which of the two it was.
- 6 tests, 3 red on the old code.
