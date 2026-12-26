# docs/architecture.md

## System Architecture: Content Digest App (v0.6, capture and knowledge base)

### Item fields the monthly harvest reads (v0.6)

| Field | Set by | Meaning |
|---|---|---|
| `category` | the model at save time | Tool (new), Work, Learning, News, Ideas, Entertainment |
| `artifact_urls` | the post-save step, new saves only | links the post points to, short links resolved; `[]` none found; absent on older items |
| `summary_checked` | the post-save step, new saves only | `{at, ok, names, numbers, missing}`: summary terms not found in the source |
| `restored_at`, `state_history` | migration `2026-10-decay-restore` | when the decay archive was undone, and the old state |
| `category_history` | migration `2026-10-tool-category` | the category before the move to Tool |

`state`, `state_changed_at`, `state_source` and `auto_archived_at` stay on
older items as history; nothing writes them any more.

### Capture: short links, artifact_urls, feed pages (2026-10, decision 14)

- The SSRF guard moved from `server.py` to `extractors.blocked_url_reason`
  unchanged; `server.py` imports it as `_blocked_url_reason`.
- DNS rebinding (2026-10-30, leak audit M4): both openers (`_GUARDED_OPENER`,
  `_NO_REDIRECT_OPENER`) use connection classes whose connect resolves the
  name once, refuses it if any address is internal (`_address_is_internal`),
  and dials a checked address (`_checked_connection`, `_dial`); TLS still
  verifies the certificate against the host name. Proxies are off for these
  openers, because a proxy would resolve the name out of the guard's sight.
  `_address_is_internal` checks an IPv4-mapped IPv6 address (`::ffff:a.b.c.d`)
  as its IPv4 form, so a tailnet address in IPv6 form is internal too.
- Every page fetch (the extractors' `_get`, the direct fetch and the reader
  proxy in `fetch_url_content`) goes through `extractors.guarded_urlopen`,
  whose redirect handler runs the guard on each redirect target before
  following it; plain `urlopen` followed up to 10 redirects unchecked. A
  saved URL that is still a short link after `normalize_url` (the resolver
  refused or failed) is a "fetch" failure, never fetched.
- `extractors._resolve_short_link` follows a known shortener one hop at a
  time with redirects off (`_fetch_hop`): every hop, the destination
  included, passes the guard before it is requested; a bare `lnkd.in/<code>`
  answers 200 with a "leaving LinkedIn" page whose `external_url_click` link
  names the destination; the walk stops at the first non-shortener URL
  (never fetched) or after `MAX_SHORT_LINK_HOPS` (5) requests. `None` when
  anything is blocked or unreadable. `normalize_url` uses it for a saved short
  link, so the stored identity is the destination.
- New field `artifact_urls` (list, new saves only): `enrich_item` runs on its
  own thread after the save and stores the links found in the extracted text
  (LinkedIn and Reddit text carries the top comments), short links resolved
  (at most 5 per item), tracking stripped, the item's own URL and blocked
  addresses left out. `[]` means none found; a missing field means the item
  predates this. A failure here never touches the save.
- New field `summary_checked` (new saves only), written by the same
  post-save step: `{at, ok, names, numbers, missing}` from `check_summary`.
  No model call (the host has 8 GB and the summarizer fills it): every
  capitalized word or acronym that does not open a sentence, and every
  number with two or more digits, must appear in the extracted text (case,
  a possessive and a plural ignored; generic acronyms such as AI and API
  skipped). `missing` holds up to 10 terms and shows as a note on the card.
  Calibrated 2026-10-22 on 24 live items: 0 flagged after tuning, about 1 ms
  per item.
- `extractors.container_page_reason` (mirror of `isContainerUrl` in
  `extension/shared.js`): a feed or front page from any capture path is a
  "quality" failure, never an item.

### Triage and resurfacing retired; slim brief (2026-10, decision 14)

- Removed: the brief's backlog items with signed Act / Later / Archive links,
  `/state`, the triage deck and `/deck/skip`, the card-level controls and the
  state filter on `/view`, the fatigue ledger (`resurface.json`), the triage
  log (`triage_log.jsonl`), the weekly loop line and `loopcheck-history.txt`.
  Those files stay on the host and are no longer written; the state fields on
  items stay as history.
- `GET /triage` (links in old briefs) answers a short "retired" page and
  changes nothing. `POST /state` and `/deck/skip` answer 410 "retired"
  (`RETIRED_POST_PATHS`); without that list the add catch-all at the end of
  `do_POST` would save their item URLs again.
- `daily_brief.py`: one card per save from the last 24 hours (title linked to
  the item, category, a `two_lines()` summary of about 200 characters),
  newest first, plus the host-health line. `--weekly` exits without sending.
- After SMTP accepts a brief, `daily_brief.py` writes `brief_sent.json`
  (`{at, items}`, gitignored); `/health` reports it as
  `last_brief_sent_at` (null before the first send or on a bad file), so a
  check outside the app can tell a brief that stopped from a quiet day.

### One-time migrations and decay off (2026-10, decision 14)

- Auto-archive decay is gone: nothing archives an item on its own.
- `migrations.py` runs at server start-up, before any thread starts. It backs
  up `knowledge.json` and `failures.json` next to them
  (`<name>.pre-migration-<YYYYmmdd-HHMMSS>.bak`, byte-checked), applies every
  pending migration to one copy of the data, writes `knowledge.json` once
  (atomic replace), then records each id with its counts and backup names in
  `migrations.json` (gitignored). A second start does nothing; each migration
  is also idempotent by content. A failure leaves the data untouched, writes
  no marker, and never stops the server from starting.
- `2026-10-decay-restore`: every item decay archived goes back to neutral.
  New fields: `restored_at` (when) and `state_history` (a list; the restore
  appends `{state, source, changed_at, auto_archived_at}`). The old fields
  stay on the item. A hand archive is left alone and counted before and after.
- Category `Tool` (a tool, app, repo, extension or product someone built and
  linked) is in the whitelist, first in the classifier's rules, and a filter
  on `/view`. `2026-10-tool-category` moves the 48 items the 2026-09-30
  review of the last 100 saves marked BUILT into it, matched by the SHA-256
  of the stored URL (`TOOL_URL_SHA256`; hashes because this repo is public).
  The old category goes into `category_history` (`{category, changed_at, by}`).

### Measurement instruments and hardening (2026-09-05)

Four commits, one per item, in the measurement phase. None of them changes what
the user sees except one line in the Monday brief and a status row in the
menu bar menu.

**State provenance and the weekly loop check (D6).**
- `set_item_state(url, state, source)` stamps `state_changed_at` and
  `state_source` on the item and appends one JSON line to `triage_log.jsonl`:
  `{at, url, from, to, source}`. Sources: `triage-link` (signed link in the
  brief), `deck` (triage deck), `view` (knowledge base page), `api` (any other
  authenticated caller), `decay` (auto-archive). Deck skips log as `to: skip`.
  The page and the deck send their source in the `/state` body; it is
  allowlisted and used only for the log, never for authorization.
- `daily_brief.py`: `weekly_rollup(items, log, now)` counts the trailing 7 days
  from the log and the cumulative picture from item state, subtracting the
  exclusion windows (`MEASUREMENT_EXCLUSIONS`) from the clean-day count.
  `--weekly [--dry-run]` prints the row; the Monday brief embeds a "Loop this
  week" line and appends the row to `loopcheck-history.txt` once per date.

**Runtime watchdog (D1).**
- Server: `heartbeat.json` every 5 minutes (at, started_at, version, pid);
  `clients.json` records the last authenticated contact per `X-Client`
  (`mac-client`, `extension`, `shortcut`, `view`, `triage-link`, `brief`, else
  `api`). A valid signed triage tap counts as contact; `/health` polls and
  unauthenticated requests never do. Without the token `/health` returns
  only `ok, version` (leak audit M4, 2026-10-30); with the bearer token or
  the session cookie it returns `ok, processing, version, started_at,
  last_save_at, last_client_contact_at, clients, failures,
  last_brief_sent_at`. `log_request` prints `[req] METHOD path status client=` with the
  query string dropped; `/health` and `/assets/` are skipped.
- Brief: `host_health()` warns when the last save or the last client contact is
  48 h or older; `save_resurface(..., strike=False)` on a day with no client
  contact in 24 h, so an outage cannot push items into auto-archive.
- Mac client: polls `/health` every 15 minutes with its token, shows the
  result in a greyed menu row, posts one banner after two consecutive misses
  and puts `!` beside the icon, posts one recovery banner. `CD_HEALTH_URL` and
  `CD_HEALTH_POLL_SECONDS` exist for Terminal tests only.
- Extension 0.6.1 and later and the iPhone Shortcut send `X-Client`.

**Sign-in.** The token never goes in a URL (leak audit H3, 2026-10-30). The
Locked page posts it to `POST /view` (routed before the capture inbox), which
sets the session cookie and answers 303 to `/view`; `GET /view?token=` never
signs in and shows the Locked page with a "please sign in" notice; a
browser that is already signed in gets 303 to plain `/view`. A `cd_session`
cookie that fails the check (the token changed) gets an "out of date"
notice, when the server has a token at all. The Mac
client opens plain `/view`; the extension sets the same cookie itself (see
Extension capture). `do_POST` refuses a negative or malformed
`Content-Length` (400) and a missing one (411 with the token, the plain 401
without it) before reading any body. `Handler.timeout` is 30 s per socket
read or write, so a declared body that never comes frees its thread (a
client that drips one byte under 30 s still holds one; recorded, not fixed).
`/health` sends `Cache-Control: no-store`.

**Small debts.** one `TZ` constant in `server.py`; `retry_loop` sweeps 10 minutes
after start and then every 6 hours, logging one line per sweep.

**Explicit bind, off by default.** `bind_addresses` in `config.json` makes the
server listen on exactly those addresses (one `ThreadingHTTPServer` per
address, 120 s retry for late interface addresses, fallback to `0.0.0.0` with a
warning if none binds). Absent key: current behaviour.

**Data files on the host (all gitignored):** `knowledge.json`, `embeddings.json`,
`inbox.json`, `failures.json`, `resurface.json`, `triage_log.jsonl`,
`heartbeat.json`, `clients.json`, `loopcheck-history.txt`, `brief_last.html`.

**Tests:** `tests/test_daily_brief_rollup.py` (18), `tests/test_server_bind.py`
(9), `tests/extension_acceptance.test.js` (102 assertions).

```
brief tap / deck / page / api  --> set_item_state --> knowledge.json (state, state_changed_at, state_source)
                                                 \-> triage_log.jsonl --> daily_brief.py --weekly (Monday) --> loopcheck-history.txt
any authenticated request      --> clients.json  --> /health, Host health line, strike rule
server thread (5 min)          --> heartbeat.json
Mac client (15 min, token)     --> GET /health   --> menu row, banner after two misses
```

### Extension capture (0.6, shipped 2026-09-04; 0.6.1 on 2026-09-05 adds the X-Client header; 0.6.2 on 2026-10-30 fixes the three live-check follow-ups; 0.6.3 on 2026-10-30 keeps the token out of URLs)

The server shape is unchanged. Every extension capture now uses authenticated
`POST /add_sync`, so the client receives `saved`, `already_saved`, `failed`, or
`invalid` after processing instead of treating an early HTTP 200 as success.

The MV3 extension remains plain JavaScript with no build step, bundler, or
dependency. Files and responsibilities:

- `popup.html` and `popup.js` implement the primary paste-first workflow. The
  toolbar icon opens a popup with an empty URL field; the user pastes the exact
  URL and clicks Send to Content Digest. The popup shows a working state, then
  the honest outcome (saved, already saved, queued, refused, failed), plus
  Save current page, Open Content Digest, Settings, a collapsed recent-activity
  list, and the retry queue count. The field is never prefilled from the tab.
  Open Content Digest first checks the stored token (`GET /failures` with the
  bearer token, 10 s timeout); on 401 or 403 it sets no cookie, names the
  rejected token, and opens the Locked page in a background tab. Otherwise it
  sets the server's `cd_session` cookie with
  `chrome.cookies` (HMAC-SHA256 of `content-digest-cookie-v1` keyed by the
  token, the value `server._session_cookie_value()` derives; both test suites
  pin it for one token) and opens plain `/view`. If the cookie cannot be set,
  the popup says so and opens `/view` in a background tab (an active tab
  would close the popup first), where the Locked page signs in by hand. This is what the `cookies`
  permission is for.
- `shared.js` owns URL unwrapping for known redirector wrappers (LinkedIn
  safety/go, Google, Facebook, Reddit, href.li, away.vk.com), container
  detection, LinkedIn post detection, and identity selection.
- `content.js` handles page-specific capture for the optional right-click path.
  It records the exact right-click target and uses ordinary DOM extraction when
  a post permalink or `urn:li:activity` URN is genuinely present in the markup.
- `bridge.js` runs narrowly on `https://*.linkedin.com/*` in the MAIN world. It
  wraps `navigator.clipboard.writeText` and re-emits the written text as a DOM
  event. `content.js` listens for that event only while an explicit post
  resolution is pending: after the user has asked to save, it opens LinkedIn's
  own post menu, invokes LinkedIn's own Copy link to post action, and accepts
  only a post-shaped LinkedIn URL or `lnkd.in/p/` short link from the result.
  The bridge never logs, stores, or transmits clipboard text, and the listener
  is removed when resolution finishes or times out (2 seconds).
- `background.js` owns submission through authenticated `POST /add_sync`,
  badges, the capped 100-item retry queue with its 15-minute alarm, and a
  persistent five-result history. An item the server refused for its token
  (401 or 403), or one queued with no server URL or token set, is not retried
  by the alarm; saving the options page (a change to `server`, `token` or
  `configuredAt`) or a newly accepted capture retries every queued item once,
  stopping at the first item still refused (the items it skipped wait too).
  A flush also stops at the first failure with no answer; an HTTP status
  error on one item does not stop it. Flushes run one at a time, the queue is
  written through one chain (a capture queued during a flush is kept), every
  request (the POST and the lnkd.in lookup) times out after 30 s, the alarm is
  created only when missing (re-creating it restarts its period), and browser
  startup flushes once to re-arm it. The context menu is rebuilt one call at a
  time, because `onInstalled` and `onStartup` can both fire in one worker
  start. Before POSTing it resolves a post-shaped
  `lnkd.in/p/<code>` short link by following the redirect and submits the final
  direct `linkedin.com` post URL.

LinkedIn feed and container URLs are never valid item identities. A feed
toolbar or page action is refused with a visible instruction to paste a
permalink. A `linkedin.com/safety/go/?url=` wrapper is decoded first; if it
decodes to a bare, non-redirecting `lnkd.in/<code>`, the containing post
permalink is used when one can be determined, otherwise the capture is refused
instead of poisoning dedupe. A bare non-post short link is never treated as a
saved content item.

Settings still live only in `chrome.storage.local`. A fresh install stores no
server default. The guarded `migratedFromSync` migration, unconditional sync
purge, 15-minute alarm, 100-item queue cap, bearer header, and 20,000-character
browser-content cap remain in place.

### Pending YouTube cards (2026-12-26)

- `extractors.read_youtube` raises `RetryLater(title, channel)` when YouTube
  refuses the captions for now, `NoCaptions` when it answers that there are
  none, and returns None when the captions could not be read this time.
  `fetch_youtube_content`, the extractor, turns `NoCaptions` into None, so a
  new link without captions fails as before.
- `process_url` turns a `RetryLater` with a title into a card (category
  `Video`, no summary, tags or relevance) and answers `{status: "saved",
  pending: true, title, category, message}`. Sharing the link again answers
  `already_saved` with `pending: true` and looks nothing up. Page text sent by
  the extension completes the card.
- The whole state is the card's `pending` field in `knowledge.json`: `{note,
  tries, last_try_at, next_try_at}`. `next_try_at` null means the tries are
  over. The next time is stored before each lookup, so a restart neither loses
  a card nor repeats a try. A delete takes the schedule with the card.
- `pending_loop` looks every 60 s for the card that has waited longest past
  its time (`PENDING_TRY_HOURS`, counted from the save). `retry_link` runs
  every background try and every Retry button: YouTube links one at a time, 60
  s after any other lookup. A new share never waits.
- Completing a card replaces title, summary, action points, category, tags and
  relevance, removes `pending`, stamps `summarized_at`, and keeps `saved_at`,
  `channel` and its place. It is written only if the same save still exists.
- `NoCaptions.may_come` is set for `TranscriptsDisabled` and
  `NoTranscriptFound`, which are also the answers for a new upload: they end
  the tries only when the card is more than 24 hours old. `VideoUnavailable`,
  `InvalidVideoId` and `AgeRestricted` end them at once.
- `/ask` and the embeddings skip a card while it is pending. The brief shows
  its note, and lists it once more when `summarized_at` falls in its 24 hours.

### v0.4 additions (2026-07-19)

**extractors.py** (new): source-aware extraction registry, imported by server.py.
- Reddit: old.reddit.com HTML primary (post + top comments, sort=top), arctic-shift archive API fallback. Exclusive routing: on failure the generic path is skipped (direct fetch 403s, jina IPs banned by Reddit).
- YouTube: oEmbed title + youtube-transcript-api transcript. No transcript, no summary (failure guard, not hallucination). Since 2026-12-17: English captions, else another language translated to English by YouTube, else the original language as it is; a transcript YouTube refuses for now is a "fetch" failure the retry sweep tries again.
- X/Twitter: api.fxtwitter.com mirror.
- normalize_url(): strips utm_*, fbclid, share_id, si and friends before dedup and storage.

**server.py additions:**
- fetch_url_content dispatches to extractors first; generic trafilatura + jina path unchanged for everything else.
- process_url(url, content=None): optional pre-fetched content (Chrome extension) skips fetching entirely.
- validate_analysis(): category whitelist, relevance clamped 1-5, shape checks before save.
- Item states: "state" field ("", act, revisit, archive), POST /state, filtered in UI, archived excluded from daily brief.
- POST /ask: Ollama embeddings (nomic-embed-text at localhost:11434, embeddings.json cache, backfill at startup) with keyword fallback; answers via qwen/Groq with cited sources.
- retry_loop(): every 6h retries fetch failures (max 3) and re-queues orphaned inbox URLs. Since 2026-12-26 a YouTube link whose captions are blocked is a pending card instead (above); it is a failure only when its title lookup is refused too.
- Groq fallback: model llama-3.1-8b-instant, custom User-Agent (default Python UA is 403'd by Groq edge). REMOVED 2026-10: local models only; with Ollama down a save is an "ai" failure that the retry sweep picks up.

**extension/** (new): Manifest V3 Chrome extension. Sends {url, title, content} of the rendered page to /add with the Bearer token. The unblockable capture path for Reddit, LinkedIn, and future walled sites. Replaces the retired reddit-tab-harvester fork.

**Data files:** knowledge.json (+state field), embeddings.json (url -> vector), inbox.json, failures.json.

---

## Original v0.1 architecture (historical, superseded where noted above)

---

## Components

### 1. Menu Bar App
- File: ~/content-digest-app/app.py
- Framework: Python rumps (Mac menu bar), AppKit NSApp for dialogs.
- Icon: 📌
- Entry point: user clicks icon or iPhone sends a URL. App shows osascript dialog for manual URL input (appears above all windows including Chrome).
- Auto-starts on boot via LaunchAgent.

### 2. LaunchAgent
- File: ~/Library/LaunchAgents/com.shashank.contentdigest.plist
- Starts app.py automatically on Mac boot.
- Desktop shortcut at ~/Desktop/Content Digest.command for manual start.

### 3. iPhone Receiver
- Endpoint: POST to http://<mac-lan-ip>:7778/add
- Accepts JSON payload with URL from iOS Shortcuts.
- iOS Shortcut named "Save to Content Digest" appears in share sheet of any app.
- Mac IP: <mac-lan-ip> (may change, update shortcut if it stops working).
- Known issue: receiver currently binds to 0.0.0.0. Should bind to localhost or use auth token.

### 4. Content Extraction
- Current: regex-based HTML stripping. Known to produce noisy, garbage-heavy output.
- Target: trafilatura. Proper reader, understands document structure, ignores navigation and ads automatically.
- This change is must-have for v0.1 before testing summaries.

### 5. LM Studio (Local LLM)
- Model: qwen2.5-14b-instruct-1m
- Server: localhost:1234
- API format: OpenAI-compatible, endpoint /v1/chat/completions
- Context: 32305 tokens
- Produces: 150-200 word summary, auto-category (Work, Learning, Entertainment, News, Ideas), auto-tags, action pointers.

### 6. Storage
- File: ~/content-digest-app/knowledge.json
- Format: JSON array of saved items.
- Known issue: delete action only removes UI element, does not write deletion back to knowledge.json. Items persist invisibly.

### 7. Knowledge Base UI
- File: ~/content-digest-app/knowledge.html
- Dark UI, Montserrat font.
- Opened via "Show" button in Mac notifications.
- Known issue: HTML output not sanitized against LLM-generated or URL-influenced content.

### 8. Chrome Extension (Separate Repo)
- Location: ~/content-digest/
- GitHub: https://github.com/ShashankKarpal/content-digest
- Server runs on port 7777.
- Forked from sunlesshalo/reddit-tab-harvester.
- Modified to use LM Studio instead of Anthropic API.
- Currently blocked by Reddit 403 errors. Reddit API approval pending for app named "content-digest".
- Not a dependency for v0.1.

---

## Data Flow

```
iPhone (Shortcuts) ----POST /add:7778----> app.py
Mac dialog (osascript) ----------------> app.py
                                            |
                                     Fetch URL content
                                     (currently regex, target: trafilatura)
                                            |
                                     LM Studio /v1/chat/completions
                                            |
                                     knowledge.json (append)
                                            |
                                     knowledge.html (regenerate)
                                            |
                                     Mac notification (with Show button)
```

---

## Known Weak Points

1. Regex content extraction: produces noisy LLM input, likely degrades summary quality.
2. Delete not persistent: items remain in knowledge.json after UI deletion.
3. Receiver exposed on 0.0.0.0: unnecessary security surface.
4. LLM output not validated: no check on JSON shape, category values, or relevance bounds before saving.
5. Hardcoded values: model name, port, endpoint, file paths are hardcoded in app.py. Should move to config.
6. HTML not sanitized: LLM output and URL-influenced fields written directly to HTML.
7. No deduplication: same URL with different tracking params may be saved multiple times.
8. No concurrency protection: concurrent saves could overwrite knowledge.json.

---

## Constraints

- Fully local: no cloud APIs, no third-party services.
- LM Studio must be running for summarization to work.
- Mac IP (<mac-lan-ip>) may change. iPhone shortcut must be updated manually if it does.
- Python at /opt/homebrew/bin/python3.14 (version 3.14). The server Mac's jobs call this versioned path; the unversioned /opt/homebrew/bin/python3 is not installed there.
- User edits files via Terminal heredoc or python3 -c, not TextEdit (causes indentation issues).
