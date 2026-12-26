# docs/decision-log.md

## 2026-12-26 | Capture | A blocked YouTube link is saved at once and completed later
Context: YouTube blocked the caption requests of the serving host for more
than a day. Shares from the phone were answered "failed", and the server gave
up after three more tries, about 18 hours.
Decision: when the title is known, save a card with only what is certain and
complete it in place on a slow schedule (1 hour, every 6 hours for 3 days,
daily to day 14). The answer to the phone stays the word `saved`. A pending
card is left out of /ask and shown as pending in the brief.
Reason: refusing a summary without captions is right; losing the link is not.
The slow schedule avoids feeding the block.

---

## 2026-12-17 | Extraction | YouTube captions in any language

Context: The YouTube handler asked for English captions only. A video with
auto-generated Hindi captions, and nothing else, failed like a video without
captions.

Decision: English captions first; otherwise another language translated to
English by YouTube; otherwise the original language as it is. A video
without any captions still fails. A refused translation falls through to the
original language at once and is not retried.

Reason: Owner decision, 2026-12-17. The fall-through is from a live test:
YouTube refused the translation (429) while it served the same video's own
captions, so waiting for the translation could lose the save.

Follows from it: the summary is asked for in English whatever the language of
the content, web pages included, because the local model otherwise answers in
the source language or in another one (docs/worklog.md, 2026-12-17).

---

## 2026-12-11 | Roadmap | Personalization dropped

Context: The v1 personalization item (patterns in what the user acts on
versus archives) needed weeks of act and archive signal from the v0.5
review loop. Decision 14 (2026-09-30) retired that loop, so the signal no
longer exists; the item sat in the parking lot and the README called it
parked.

Decision: Dropped. docs/roadmap.md lists it under "Dropped", and the
README v1 row says Dropped.

Reason: Owner decision in the 2026-12-11 small-fixes round brief: "needs
the act/archive signal of the v0.5 loop, retired by decision 14
(2026-09-30)."

---

## 2026-11-25 | Deploy | Signed commits on main only; no other branch is pushed

Context: From 2026-11-25 the serving host deploys a new commit only when
every commit since its live one carries a good SSH signature from the
owner's key (or the owner accepted it by hand after review), and upstream
moves forward. An independent review noted one gap a signature cannot
close: the owner signs every commit in this repo, so a signed side branch
pushed to GitHub would deploy if someone with push access moved main onto
it.

Decision: Work happens on main only. No other branch of this repo is
pushed to GitHub. No signed-tag requirement. Signing stays on for every
commit (repo-local git config on the development Mac); a commit made on
GitHub's website or on another machine is refused by the serving host and
the old code keeps running.

Reason: Owner decision in chat, 2026-11-25. Proven the same day: the first
signed commit (1473c2c) deployed through the gate; the unsigned commit
before it fails the same signature check.

---

## 2026-11-25 | Capture Security | The token check runs before the inbox write; server packages pinned

Context: do_POST recorded every ingest link in inbox.json before the auth
check (so a rejected capture stayed visible). Any page open in a browser on
a tailnet device could therefore add entries, and 500 of them pushed every
real entry out of the capped file (fleet security audit H4). The server's
packages were unpinned, and two of them (certifi, urllib3) carried advisories.

Decision: The auth gate runs first; only an authenticated ingest is written
to the inbox, still before the fetch so the sweep can retry it. A capture
with a wrong or stale token is refused with 401 and not recorded. The
serving host's package set is pinned in requirements-server.txt, with
certifi and urllib3 raised past their advisories. Binding to loopback plus
the tailnet address uses the existing bind_addresses switch in the serving
host's config.json, turned on at deploy time with the owner watching.

Reason: Owner go 2026-11-25, after confirming the iPhone Shortcut posts to
the tailnet address. Tested: tests/test_inbox_auth.py has 7 cases; 3 fail
on the code before 4abacb7 and 1 more (a cross-origin cookie post) on
4abacb7; all pass on fb21e30. Full suite 145 of 145, also in a clean
python3.14 environment built from requirements-server.txt. A refused
capture still shows in the server log as "[req] POST /add 401 client=...".

---

## 2026-11-03 | Client Runtime | Client log in ~/Library/Logs; PYTHONHOME on the uv 3.14 alias

Context: The client LaunchAgent wrote its log to ~/contentdigest-client.log
in the home folder, and its PYTHONHOME named uv's exact 3.14.7 install
folder, while the other menu bar apps on this Mac use uv's minor-version
alias. Removing that one uv patch folder would stop the client at its next
start (exit 78, nothing logged).

Decision: The LaunchAgent routes stdout and stderr to
~/Library/Logs/contentdigest-client.log, and PYTHONHOME is
~/.local/share/uv/python/cpython-3.14-macos-aarch64-none (the alias, which
points at the same 3.14.7 folder today). The plist is tracked in the private
operations repo, not here. The entries below that name
~/contentdigest-client.log describe their own dates.

Reason: Logs belong under ~/Library/Logs, and one interpreter path for every
menu bar app means one rule to check after a uv change. After a future
`uv python upgrade 3.14` the bundle's copied interpreter must be rebuilt
with make_bundle.sh, as for the other apps.

---

## 2026-10-31 | Client Runtime | The menu bar client moves to Content Digest Menu.app

Context: The menu bar client's bundle and the Safari "Add to Dock" web app
both lived at ~/Applications/Content Digest.app. On 2026-10-31 at 07:58 the
web app was added to the Dock again, which replaced the client's bundle with
the web app (bundle id com.apple.Safari.WebApp...; no Contents/MacOS). The
running client kept going from memory; its next restart exited 78 because
the LaunchAgent's program file no longer existed, and the menu item and the
server watchdog were down until the bundle was rebuilt.

Decision: The client bundle is ~/Applications/Content Digest Menu.app
(name checked against the process list, launchctl, /Applications,
~/Applications and Spotlight). Same bundle id com.shashank.contentdigest, so
the notification permission carries over; built with the shared
make_bundle.sh from the switchdeck repo and an icns made from
design/web/icon-512.png. The LaunchAgent com.shashank.contentdigest.client
points at the new executable. ~/Applications/Content Digest.app belongs to
the Safari web app and is left alone; deleting and re-adding it to refresh
its Dock icon no longer touches the client.

Reason: Two apps at one path means refreshing either one breaks the other,
silently, at the next restart. Before restarting a LaunchAgent, check that
its program file exists.

---

## 2026-10-30 | Security | Leak audit H3 and M4: the token stays out of URLs, /health goes quiet

Context: The repo-visibility leak audit (round 2, 2026-10-27) found the
token in URLs (the extension opened `/view?token=`, the Locked form sent the
token by GET), an unauthenticated `/health` that showed each device's last
contact, the last save and the start time, a negative `Content-Length` that
made the server wait for the client to hang up, and a DNS rebinding gap
between the URL-fetch guard and the connection.

Decision: (1) The extension signs the browser in by setting the server's
session cookie with `chrome.cookies` (new `cookies` permission) and opens
plain `/view`; the Locked form posts the token; a `?token=` link never signs
in. (2) `/health` without the token answers only `ok` and the version; the
full snapshot needs the token; the Mac client sends its token. (3) A
negative or malformed `Content-Length` is 400, a missing one is 411 with the
token and the plain 401 without it. (4) Page fetches resolve once at connect
time, check every address, and dial a checked one; proxies are off for them.

Reason: Setting the cookie is the one sign-in path that needs no network
step and no form post from an extension page to a plain-HTTP address, which
Chrome may warn about; the cookie value is already derived in public code.
The minimal `/health` keeps every existing liveness check working (the Mac
client's watchdog, the extension's Test connection, the RUNBOOK's 200 check);
the daily capture-path check uses `/assets/` and an empty `POST /add` that
must stay 401, so the missing-length rule answers 401 without the token.

---

## 2026-10-30 | Extension | A capture refused for its settings waits instead of retrying every 15 minutes

Context: The 2026-10-22 live checks found that a capture refused for a bad
token was retried every 15 minutes forever, one refused request each time.
The owner's task (2026-10-30) gave two options: stop retrying, or retry only
after the settings change.

Decision: Keep the capture queued (never drop it) but take it out of the
timed retry. It is retried when the options page is saved or when a new
capture is accepted (the fix may have been made on the server); the
15-minute alarm and the browser-startup flush skip it. A capture queued with
no server URL or token set is treated the same way. Network failures keep
the 15-minute retry.

Reason: A token problem is fixed in Settings or on the server, never by
time; repeating the request only adds refused lines to the host log. The
queue still holds every capture, so nothing is lost while the token is wrong.

---

## 2026-09-30 | Product | Keep capture and the knowledge base; retire triage and resurfacing (decision 14)

Context: The v0.5 measurement phase (2026-08-17 to 2026-09-17) asked whether
the user acts on or archives saved items once the machinery exists. The
weekly loop rows read act 0, manual archive 0 and deck skips 0, week after
week, while saving never stopped. Auto-archive decay had hidden 197 of 233
items by 2026-09-30, so the knowledge base showed a fraction of what was
saved.

Decision (the owner's words, from the 2026-09-30 decision record):

> 14. Content Digest Path A or B: Neither as written: keep capture and the
> knowledge base, retire one-at-a-time triage and resurfacing, run a monthly
> harvest instead.
>
> - Morning email: keep a slim daily email with yesterday's new saves and the host-health warning. Drop the resurfaced items, the Act, Later and Archive links, and the weekly "Loop this week" line.
> - Auto-archive decay: turn it off, and restore every item that decay archived. Nothing was archived by hand (manual archive 0 across 233 items), so no owner state changes.
> - Capture fixes in the same build: resolve lnkd.in short links and store the post's own permalink instead of a /feed/ address; add a Tool category for things people built; add a summary self-check step.
> - Failures list: clear the three 2026-09-03 extension-test rows.
> - Monthly harvest: an account 1 Cowork scheduled task on the 1st of every month at 09:00 Dubai time prepares a harvest pack and sends Shanky a Slack DM with the exact CLI launch command. First run 2026-11-01, covering everything saved after 2026-09-29 19:25 +04.

How it shipped (2026-10, v0.6), where it differs from the words above:
- The summary self-check uses no model. A red-team review ruled out a second
  model pass because the host has 8 GB and the summarizer fills it; names
  and numbers are matched against the source text instead.
- The three 2026-09-03 failure rows were already gone (removed on 2026-10-06
  and 2026-10-12); the live list was checked before the build, so the
  migration does not touch failures.json.
- The extension already stored post permalinks and refused feed pages; the
  server now also refuses feed pages from every capture path.
- Riders in the same build: the Groq cloud fallback is removed (local models
  only), retired POST paths answer "retired" instead of becoming saves, and
  /health reports when the brief was last sent.

Reason: the triage machinery was in place and unused, decay hid most of the
knowledge base, and capture is the habit that works. A monthly harvest asks
for attention twelve times a year instead of every morning.

## 2026-09-05 | Runtime | The client is the observer, and silence is not a strike

Context: Two August outages (menu bar client down for a week, phone off the
private network for two days) were noticed by the user, late, while the brief
kept sending and the backlog kept striking items that nobody could have seen.
The machine-level morning check proved the boxes were up, not that the path
worked.

Decision: The server proves liveness (heartbeat file) and records real
contact (clients file keyed by an allowlisted `X-Client` header, stamped only
after authentication; a signed triage tap counts, a health poll never does).
The Mac menu bar client is the observer because it is the surface the user is
already looking at: two missed polls, one banner, a marker on the icon, one
recovery banner. The brief carries a host-health warning and adds no strike on
a day with zero client contact. The request log is content-free by design.

Rejected: ntfy or any push relay (adds a third party and repeats the network
failure class); logging URLs in the request log (the log would hold the
reading list); polling with credentials (the observer would look like a user).

## 2026-09-05 | Measurement | State changes carry their date and their surface

Context: The measurement phase asks whether the v0.5 loop moves act and archive
at all, yet the server logged no requests and a state change left only the new
value behind. The read on 2026-09-17 could not have dated a single change or
said whether it came from the brief, the deck or the page. The external weekly
count depended on SSH to the host and failed on the one day the host was down.

Decision: Every state change is recorded on the item (`state_changed_at`,
`state_source`) and appended to `triage_log.jsonl`; auto-archive logs as source
`decay`, deck skips as `to: skip`. The weekly rollup lives inside
`daily_brief.py`, runs on the host with the data, rides the Monday brief, and
appends its own row to `loopcheck-history.txt`. Known outage windows are
constants in code and are subtracted as excluded days, so the read is done on
clean days only. This is an instrument, not a feature; it changes nothing the
user sees except one line in the Monday email.

Rejected: request logging with URLs (the log would hold everything the user
saves); a separate LaunchAgent for the rollup (one more thing to deploy on the
host for no gain); counting from current state alone (undatable).

## 2026-09-03 | Extension Capture | Item identity before ingestion, synchronous outcomes

Context: Three authenticated LinkedIn captures reached the server but stored a
feed container, silently deduplicated a second post against that container, or
stored an outbound safety wrapper. The extension treated the asynchronous
`/add` acknowledgement as success and discarded authentication failures.

Decision: Extension 0.6 makes the paste-first popup the primary workflow: the
toolbar icon opens a popup with an empty URL field, the user pastes the exact
URL, and Send to Content Digest submits it through `/add_sync`, which returns
the real outcome (saved, already saved, failed, invalid) instead of an early
200. Automatic current-page capture and right-click capture remain as optional
helpers. Known feed containers are refused, every transport, authentication,
or configuration failure is queued rather than discarded, and a five-result
history plus queue count make outcomes visible.

For the right-click helper on LinkedIn, ordinary DOM extraction is used when a
post permalink or `urn:li:activity` attribute is genuinely present. LinkedIn's
current (2026) interface uses hashed class names and, for the three real
captures that triggered this brief, exposed neither a useful URN nor a direct
permalink in the visible post markup, so a static DOM selector is not
dependable. A narrow main-world bridge (`bridge.js`, LinkedIn only) therefore
observes LinkedIn's own Copy link to post action during an explicit,
user-initiated post resolution, and only a post-shaped LinkedIn URL or
`lnkd.in/p/` short link is accepted. This supersedes the earlier position that
a bridge was unnecessary: the DOM walk alone was not enough for real posts.

LinkedIn short post URLs (`lnkd.in/p/<code>`) are resolved to the direct
`linkedin.com` permalink in the extension before ingestion. Known outbound
wrappers are decoded in the extension. When LinkedIn's safety wrapper yields a
bare, non-redirecting `lnkd.in/<code>`, the containing post permalink wins if
it can be determined; otherwise the capture is deliberately refused and the
popup is offered. Ambiguous feed or container captures are always refused.

Reason: Correct identity must exist before the server's durable inbox and URL
dedupe see the request, because a wrong identity silently absorbs every later
capture of the same container. A refused capture the user can retry by pasting
is strictly better than a wrong save. The popup is the deterministic fallback
that keeps working when LinkedIn changes its DOM again.

---

## 2026-08-24 (later) | Client Runtime | Real .app bundle and modern notifications

Context: The morning's venv fix gave the client a notification identity but
not banners. macOS only presents notifications for real,
LaunchServices-registered app bundles; unbundled processes get their
notifications silently filed into Notification Center. This is also why the
client showed as "python3" or "Python" in menu bar tools instead of its
own name.

Decision: The client now runs from ~/Applications/Content Digest.app, a
minimal ad-hoc-signed bundle (bundle id com.shashank.contentdigest, brand
icon from design/web/icon-512.png) whose executable is a copy of the
uv-managed static CPython; stdlib and site-packages are wired via
PYTHONHOME/PYTHONPATH in the LaunchAgent, packages stay in
~/.contentdigest-venv. client.py gained request_notify_authorization() at
startup and a notify() helper that posts through the modern
UserNotifications centre (banner plus default sound) and falls back to the
legacy rumps path with evidence on stderr, which the LaunchAgent now routes
to ~/contentdigest-client.log.

Reason: Authorization verified granted=True under the bundle identity on
2026-08-24 (logged in ~/contentdigest-client.log). Same incident class and
fix as switchdeck v1.9.1; see that repo's CLAUDE.md for the full ruling.

---

## 2026-08-24 | Client Runtime | Own uv venv and notification identity, off Homebrew Python

Context: The client LaunchAgent ran /opt/homebrew/bin/python3. When Homebrew
python@3.14 was removed on 2026-08-16 during the uv migration, the agent
failed to spawn with exit code 78 (EX_CONFIG) and stayed down silently until
2026-08-24; the same removal took down switchdeck the same way. After a brew
reinstall revived it, the client still notified under the identity "Python"
(org.python.python, the framework interpreter's own bundle), and its rumps
dependency lived in Homebrew's site-packages, which a Python major bump wipes.

Decision: The client now runs from ~/.contentdigest-venv, built on a
uv-managed CPython that no brew operation can remove, with rumps installed in
the venv and an Info.plist beside the interpreter declaring
com.shashank.contentdigest / Content Digest. The installed LaunchAgent's
ProgramArguments:0 points at the venv python. No code change; client.py
resolves all paths from __file__ and needed none.

Reason: Same incident class and same fix as switchdeck v1.9 (see that repo's
CLAUDE.md). Notification delivery from the venv verified inside a live rumps
run loop on macOS 26.6.2. Banners now say Content Digest, not Python. Note:
the venv Info.plist is removed by a venv rebuild; recreate it (two keys:
CFBundleIdentifier, CFBundleName) after any rebuild, or notifications raise.

---

## Decision Log — Content Digest App

Format: Date | Context | Decision | Reason

---

## 2026-04-07 | Content Extraction | Replace regex with trafilatura
Context: App currently uses regex to strip HTML before passing content to LM Studio. Karl flagged this as the most urgent technical fix. Regex is brute-force, pulls garbage characters and navigation clutter, and produces noisy LLM input.
Decision: Replace regex-based extraction with trafilatura before continuing any other feature development.
Reason: Noisy LLM input degrades summary quality for every single save. This is foundational to v0.1's goal of trustworthy summaries. Fixing it later means every summary produced before the fix is lower quality.

---

## 2026-04-07 | Delete Behavior | Fix delete to persist to knowledge.json
Context: Current delete action removes the visible item from knowledge.html but does not write the deletion back to knowledge.json. Items accumulate invisibly in storage.
Decision: Delete must remove the item from knowledge.json and regenerate knowledge.html. UI deletion alone is not acceptable.
Reason: Silent data accumulation will corrupt future features. Digest email and item states in v0.2 will surface deleted items if storage is not clean.

---

## 2026-04-07 | Security | Bind receiver to localhost instead of 0.0.0.0
Context: The iPhone receiver endpoint is currently exposed on 0.0.0.0, making it reachable from any device on the local network. Karl flagged this as an unnecessary risk, even in a local setup.
Decision: Bind receiver to localhost or add a simple auth token.
Reason: Reduces attack surface for prompt injection and unauthorized saves. Easy fix with no downside.

---

## 2026-04-07 | Development Process | Adopt repo-local markdown OS for persistent Claude session memory
Context: App is being built across many Claude sessions with no coding background. Each session required re-explaining full context. Karl recommended a structured markdown filesystem inside the repo.
Decision: Create CLAUDE.md and docs/ folder as the persistent memory and operating system for all future development sessions.
Reason: Prevents context drift, reduces re-explanation overhead, enables Karl to review and contribute via GitHub without needing a call to understand current state.

---

## 2026-04-07 | Version Strategy | One behavior per version, not one feature
Context: Original plan was to add features incrementally (digest email next). Karl reframed this as proving user behaviors, not shipping features.
Decision: v0.1 proves people save. v0.2 proves people return. v0.3 proves people act. v1 proves personalization works.
Reason: Each version has a testable behavior as its exit criterion. This prevents scope creep, makes progress legible, and ensures each version is useful before the next begins.

---

## 2026-07-19 | Reddit Access | old.reddit.com HTML primary, arctic-shift archive fallback
Context: Reddit Data API approval was pending since March. Live research confirmed Reddit closed self-serve API access on 2025-11-11 (Responsible Builder Policy) and killed unauthenticated .json endpoints in Dec 2025. Approval was never coming.
Decision: Fetch threads from old.reddit.com HTML (verified 200 from residential IP, ~100 req/10 min) with the arctic-shift archive API as automatic fallback. Both feed the unchanged summarization path. The r.jina.ai fallback is skipped for Reddit (Jina IPs are blocked by Reddit).
Reason: First-party, verified working, zero new dependencies, and negligible practical risk at single-user volume. Waiting for API approval is a dead end by policy.

---

## 2026-07-19 | Version Strategy | v0.4 bundles v0.2 return loop plus hygiene and search, owner-directed
Context: Owner reviewed the strategic brief and directed shipping Reddit support plus all five proposed features in one pass, overriding the one-behavior-per-version cadence for this release.
Decision: v0.4 ships: Reddit + extractor registry, item states + review loop, URL normalization + dedup + output validation, auto-retry + inbox reconciliation, semantic ask, Chrome extension capture.
Reason: Explicit owner decision with blanket approval; features were already validated as the next steps in the roadmap.

---

## 2026-07-19 | Capture Strategy | Browser-side capture extension replaces server-only fetching for blocked sites
Context: Reddit, LinkedIn, and a growing set of sites block server-side fetches. The original content-digest extension (fork of sunlesshalo/reddit-tab-harvester) was blocked by Reddit 403s.
Decision: Rebuild the extension inside this repo (extension/) as a generic capture layer: it sends the rendered page text to /add, and the server skips fetching when content is provided.
Reason: A logged-in human browser on a residential IP cannot be blocked server-side. One mechanism covers Reddit, LinkedIn, and every future walled site.

---

## 2026-07-19 | Dedup | Canonical URL identity per source, not just tracking-param stripping
Context: The same Reddit thread saved twice: once via full URL, once via the opaque iOS /s/ share link. Param stripping cannot see that two different URLs are the same content.
Decision: normalize_url now assigns one canonical identity per known source: Reddit threads collapse to https://www.reddit.com/r/SUB/comments/ID/ (share and redd.it links resolved first, cached), YouTube to watch?v=ID, twitter.com to x.com. LinkedIn tracking params (rcm, trk) added. One-time migration canonicalized all stored URLs, merged 1 duplicate, pruned orphan embeddings (101 items, 101 vectors).
Reason: Dedup must key on content identity, not URL spelling. Share sheets produce aliases constantly; iOS Reddit always shares /s/ links.

---

## 2026-07-19 | AI Fallback | Groq model and user agent fixed
Context: End-to-end testing revealed the Groq fallback was silently broken twice: llama3-8b-8192 was decommissioned by Groq, and Groq's edge 403s the default Python-urllib user agent.
Decision: GROQ_MODEL is now llama-3.1-8b-instant and all Groq requests send a custom User-Agent.
Reason: Verified live: old model returns model_decommissioned, default UA returns 403, custom UA returns 200.

---

## 2026-04-07 | GitHub Workflow | Use GitHub Desktop instead of CLI for pushes
Context: User has no coding background and finds CLI git commands unfamiliar.
Decision: Use GitHub Desktop app for all commits and pushes. Local repo at ~/content-digest-app linked to https://github.com/ShashankKarpal/content-digest-app.git.
Reason: Lower friction means more consistent commits. Karl can review, branch, and submit changes for merge via GitHub.
