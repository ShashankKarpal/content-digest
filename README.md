<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)"  srcset="design/github/readme-banner-dark-1400x400.png">
    <source media="(prefers-color-scheme: light)" srcset="design/github/readme-banner-light-1400x400.png">
    <img alt="Content Digest" src="design/github/readme-banner-dark-1400x400.png" width="680">
  </picture>
</p>

<h1 align="center">Content Digest</h1>

<p align="center"><b>Saves anything you find, summarizes it with a local LLM, and turns it into a knowledge base you can question.</b></p>

<p align="center">
  <img alt="Platform" src="https://img.shields.io/badge/platform-macOS-99612F?style=flat-square">
  <img alt="Status" src="https://img.shields.io/badge/status-v0.6-99612F?style=flat-square">
  <img alt="Local first" src="https://img.shields.io/badge/local-first-99612F?style=flat-square">
  <img alt="Stack" src="https://img.shields.io/badge/built%20with-Python-1A1917?style=flat-square">
  <a href="LICENSE"><img alt="License" src="https://img.shields.io/badge/license-MIT-1A1917?style=flat-square"></a>
</p>

## What it does

- Saves a URL from the Mac menu bar, the iPhone share sheet, a Chrome extension, or a Shortcut.
- Summarizes each item in 150 to 200 words with action pointers, using a local model.
- Categorizes and tags every item automatically.
- Answers plain-language questions about everything you have saved.
- Emails a slim morning brief of the last day's saves.
- Keeps storage and summarization on your own machine: summaries and answers come from a local model only.

## Features

### Capture

- **Menu bar capture.** Click the icon, paste a URL, get a summary in seconds.
- **iPhone share sheet.** A Shortcut posts to the server's authenticated endpoint.
- **Chrome extension.** Click the icon, paste the exact URL, send. The popup reports honestly whether the item was saved, already saved, queued for retry, refused, or failed, and links straight to the knowledge base. Saving the current page with its rendered text (for logged-in-only pages such as Reddit and LinkedIn) and right-click capture remain as optional conveniences.
- **Durable inbox.** Every authenticated link is logged to `inbox.json` before it is fetched, so a fetch that fails or a dropped request is re-queued by the next sweep. A request without a valid token or session cookie, or a cookie request sent from another site, is refused before anything is written (since 2026-11-25).
- **Self-healing capture.** Fetch failures retry 10 minutes after the server starts and every 6 hours after that, up to 3 attempts; inbox URLs that never became items are re-queued on the same sweep.
- **URL normalization.** Tracking parameters (`utm_*`, `fbclid`, `share_id`, `si`) are stripped before dedupe and storage.
- **Canonical URL dedupe.** The same article saved twice stays one item.
- **Short links resolved safely.** lnkd.in and other common shorteners are followed one hop at a time to their destination (a LinkedIn "leaving LinkedIn" page included), and every hop passes the same private-address guard as the saved URL before it is requested. Every other page fetch checks each redirect the same way before following it, and a short link that cannot be resolved safely is refused, so neither can lead the server into its own network.
- **Feed pages refused.** A feed or front page (the LinkedIn feed, the Reddit or Hacker News front page) is never saved as an item; it goes to the failures list with a note to save the post's own link.

### Extraction

- **Source-aware extractor registry.** Per-source handlers rather than one parser for everything.
- **Reddit without API approval.** Threads and top comments from old.reddit.com, with the arctic-shift archive as automatic fallback.
- **YouTube transcripts.** Pulled via `youtube-transcript-api`: English captions first, else another language translated to English by YouTube, else the original language as it is. The summary is written in English either way.
- **Blocked captions do not lose the link.** When YouTube refuses the captions for now, the link is saved at once as a card with YouTube's own title and the channel, marked "Summary pending", and nothing is guessed. The server tries again after an hour, then every 6 hours for 3 days, then daily up to day 14, one video at a time and never within a minute of another lookup, and completes the same card in place. When YouTube says there are no captions, a card in its first 24 hours keeps trying ("no captions yet", since a new upload gets them later); after that, or after the last try, the card stays and says no captions could be read, with a Retry button.
- **X posts.** Fetched through fxtwitter.
- **LinkedIn posts.** A dedicated handler reads the public post, resolving lnkd.in links first, and fails cleanly on the sign-in wall instead of saving it.
- **Everything else via trafilatura.** Replaced the original regex extraction and made summaries materially cleaner.
- **Reader-proxy fallback.** Blocked sites route through a reader proxy instead of failing (not LinkedIn or Reddit, which fail cleanly instead).
- **Fetch failure guard.** If extraction fails, the model is never called and you get a clear notification instead of a fabricated summary.
- **Summary self-check.** Right after each save, every name and number in the summary is looked up in the text the summary was made from, with no second model call. (Names are not looked up when a third or more of the text is in another script, such as Hindi captions.) Anything not found is listed in the item's `summary_checked` and shown as a short note on its card ("Not found in the source text: ..."); the summary itself is never rewritten.
- **What the post links to.** Right after each save, in the background, the server lists the links in the extracted text (for LinkedIn and Reddit that includes the top comments) with short links resolved, in the item's `artifact_urls`.

### Knowledge base

- **Ask your knowledge base.** A question box over your own saved items, using local Ollama embeddings (`nomic-embed-text`) with keyword fallback, answering with cited sources.
- **Everything in one view.** Every saved item shows; nothing is archived or hidden on its own.
- **Categories.** Work, Learning, News, Ideas, Entertainment, and Tool: a tool, app, repo, extension or product someone built and linked. One tap on a category filters the base.
- **Search and sort.** Full-text search with date and time on every card.
- **Persistent delete.** Removing an item removes it from storage, not just the view.
- **LLM output validation.** Category whitelist, relevance bounds, and shape checks before anything is saved.

### Daily brief

- **Slim morning email.** Sent at the time of the LaunchAgent that runs `daily_brief.py`: every save from the last 24 hours, newest first, each with its title (linked to the saved page), its category and a two-line summary, plus the host-health line below when it applies. On a day with no saves it says so. A YouTube card still waiting for its captions is shown as pending, and once more on the day its summary arrives.
- **One more try when the mail server fails.** If the connection or the sign-in fails, the brief tries once more after 5 minutes. A failure after the email was handed over is never retried, so no brief arrives twice.
- **Host-health warning.** The brief adds one warning line when saves or authenticated client contact stop for 48 hours.

### Health

- **Runtime watchdog.** The server writes `heartbeat.json` every 5 minutes and records the last authenticated contact per client (`X-Client` header) in `clients.json`; `/health` without the token answers only `ok` and the version; with the token it reports version, start time, last save, last client contact, the failure count, and when the morning brief was last sent (`last_brief_sent_at`, stamped only after the mail server accepted it), and no health poll counts as client contact. The server log carries a content-free line per request (method, path, status, client; never the URL or a token). The Mac menu bar client polls `/health` every 15 minutes with its token, shows the result in its menu, and after two consecutive misses posts one banner and puts a `!` beside its icon until the server answers again.

### Model routing

- **Local only.** Ollama on the server machine writes every summary and answers every Ask question. There is no cloud fallback: when the local model is down, a save becomes a visible failure and the retry sweep tries it again later.

## Stack

- App: Python, rumps menu bar client
- Extraction: trafilatura, youtube-transcript-api
- Local inference: Ollama (no cloud model)
- Storage: plain JSON, plain HTML knowledge base
- Capture surfaces: iOS Shortcuts, Chrome extension (Manifest V3)

## Install

Requires: macOS, Python 3.14 (the version the author's server and menu bar client run on), Ollama on the machine that runs `server.py`, Homebrew.

```bash
git clone https://github.com/ShashankKarpal/content-digest.git
cd content-digest
pip3 install -r requirements.txt --break-system-packages   # the always-on serving host uses requirements-server.txt (exact, tested pins)
ollama pull qwen2.5:3b              # the summarizer
ollama pull nomic-embed-text        # optional, enables semantic ask
python3 server.py                   # the server (port 7778)
python3 client.py                   # optional: the menu bar client
```

The server and the menu bar client can run on different Macs. The client machine needs `local_settings.py` (the server address; without it the client uses 127.0.0.1:7778) and a `secrets.json` with the same `auth_token`. This repo ships no LaunchAgents: to start the server at login, send the brief each morning or keep the client running, add your own. macOS shows the client's banners only when it runs from an app bundle; the author's runs as Content Digest Menu.app.

## Configuration

Copy `secrets.example.json` to `secrets.json` and set `auth_token` to a long random string. The server and the menu bar client read only `auth_token` from this file; the SMTP keys go in `config.json` (below). `secrets.json` and `config.json` are gitignored and never committed.

```json
{
  "auth_token": "YOUR_TOKEN_HERE"
}
```

Set the server address in `local_settings.py` (also gitignored) as `SERVER = "http://..."`. That file is read by the menu bar client only; the server ignores it, so an `OLLAMA_URL` there does nothing (Ollama is always `localhost:11434` on the machine that runs `server.py`). Never commit a LAN, tailnet, or VPN address.

The daily brief reads SMTP settings from `config.json` (gitignored): `smtp_user`, `smtp_password`, `recipient`. The brief is sent through Gmail (smtp.gmail.com, port 465, certificate checked), so `smtp_user` is a Gmail address and `smtp_password` is a Gmail app password. Any other key is ignored (an old `server_base` key does nothing now); the send time is set by the LaunchAgent that runs `daily_brief.py`, not by the file. Act / Later / Archive links in briefs sent before the change open a short "this link has been retired" page and change nothing.

Real credentials live only on local machines. Nothing in this repository holds a working secret.

## Network exposure

By default the server binds `0.0.0.0:7778` but refuses any connection that does not come from loopback, an RFC1918 private range, or the Tailscale CGNAT block (100.64/10); with `bind_addresses` in its config it listens on those addresses only, so the kernel refuses every other interface (the serving host runs with loopback plus its tailnet address since 2026-11-25, so a capture sent to its home LAN address is refused). Every POST endpoint, including `/delete` and `/ask`, requires the bearer token or a valid session cookie, and a cookie request must come from the knowledge base page itself (same origin), and the knowledge base at `/view` is locked behind a one-time unlock per browser: the Locked page asks for the token once, posts it, and sets a year-long session cookie (the token itself is never stored in the browser). The token never goes in a URL: the menu bar client opens plain `/view` (since 2026-09-05), the Chrome extension signs the browser in with the same session cookie and opens plain `/view` (since extension 0.6.3), and an old `/view?token=` link gets the sign-in page instead of signing in. A POST with a negative, malformed or missing `Content-Length` is refused before its body is read, and the page fetcher connects only to an address it has checked (no DNS rebinding). Placeholder token values are treated as no token at all: the server rejects everything until a real random token is set.

Optional explicit bind (off by default): add `"bind_addresses": ["127.0.0.1", "100.x.y.z"]` to `config.json` and the server listens on exactly those addresses instead of `0.0.0.0`, so traffic from any other interface is refused by the kernel before the allowlist is even consulted. Each address is retried for up to two minutes at startup because a tailnet address can appear a few seconds after login; an address that never binds is skipped, and if none binds the server falls back to `0.0.0.0` with a warning so capture stays up. List your home LAN address too if the phone saves over Wi-Fi.

Still: do not port-forward this, and prefer a tailnet (Tailscale) for remote access. There is no TLS; on a hostile local network, traffic is readable in transit.

## Usage

**iPhone Shortcut.** One Shortcut called Save to Content Digest, offered in the share sheet. Five actions:

1. Receive input from Share Sheet (URLs; if there is no input, Continue).
2. URL: `http://YOUR_SERVER:7778/add_sync` (your tailnet or LAN address).
3. Get Contents of URL: Method POST; Headers `Authorization: Bearer YOUR_AUTH_TOKEN` and `X-Client: shortcut`; Request Body JSON with one key `url` set to Shortcut Input. `/add_sync` waits for the result (a slow page can take a minute or two), so the next step can say what really happened.
4. Get Dictionary Value `status` from Contents of URL.
5. Show Notification with that value: `saved`, `already_saved`, `failed`, or `invalid`. A YouTube link whose captions are blocked also says `saved`; its answer carries `pending: true` and a `message` ("Saved. The summary will follow.") that a Shortcut can show instead.

If the server cannot be reached at all (phone off the tailnet, host down), Shortcuts stops with its own error, which is the loud failure you want. The `X-Client` header is optional; it lets the server count the phone as a live client for the host-health line.

**Chrome extension.** Open `chrome://extensions`, enable Developer mode, Load unpacked, select `extension/`. Set your server URL and auth token in the extension options, then use Test connection. Clicking the toolbar icon opens a popup with an empty URL field: paste the exact URL you want summarized and click Send to Content Digest. The popup immediately says the item was sent and Content Digest is working on it, then reports the real outcome: saved, already saved, queued, with nothing discarded: a capture that could not reach the server is retried every 15 minutes, and one refused for its token or missing settings waits until you save Settings or a later capture succeeds, refused, or failed. The summary normally appears in Content Digest within about a minute, depending on the server. Open Content Digest jumps to the knowledge base. Save current page and the right-click Save to Content Digest menu are optional conveniences; on LinkedIn the right-click path uses LinkedIn's own Copy link to post action to find the post permalink. Feed and container pages such as `linkedin.com/feed/` are refused rather than saved as items. Upgrades preserve the existing local settings and keep the one-time purge of Chrome's synced copy (added in extension 0.5.1).

## Project structure

```
server.py         HTTP server: extraction, summarization, knowledge base
client.py         menu bar client (sends URLs to the server)
extractors.py     per-source extractor registry
daily_brief.py    slim morning email brief
migrations.py     one-time data migrations, run by the server at start-up
extension/        Chrome extension
design/           brand assets, tokens, BRAND.md
docs/             product intent, roadmap, decision log, worklog, audits
tests/            unit tests (python3 -m unittest discover tests) and the extension acceptance suite (node tests/extension_acceptance.test.js)
screenshots/      UI screenshots
```

## Screenshots

Every image is marked SAMPLE VIEW. They are real screenshots with every private value (saved titles, summaries, counts, dates, addresses) replaced by a made-up one in the app's own font.

**Knowledge base on Mac.** Every saved link lands here summarized, with action pointers and auto-tags.

![Knowledge base on Mac](screenshots/knowledge-base-mac.png)

**Knowledge base on iPhone.** The same view from Safari on iOS; add it to the home screen and it opens like a native app.

![Knowledge base on iPhone](screenshots/knowledge-base-iphone.png)

**Ask your KB.** Natural-language questions answered from saved items only, with cited sources. On Mac and iPhone.

![Ask your KB on Mac](screenshots/ask-kb-mac.png)

![Ask your KB on iPhone](screenshots/ask-kb-iphone.png)

**Category filters.** One tap isolates a category; here, everything saved as a Tool.

![Tool filter on Mac](screenshots/tool-filter-mac.png)

**Capture from the menu bar.** The brand icon lives in the Mac menu bar; its menu shows the last server check, and Add URL takes a link, the pipeline does the rest.

| Menu bar | Add URL |
| --- | --- |
| ![Menu bar menu](screenshots/menubar-menu-mac.png) | ![Add URL dialog](screenshots/add-url-mac.png) |

**Chrome extension.** The popup takes the exact URL to save; the options page holds the server address and token and tests the connection.

| Popup | Options |
| --- | --- |
| ![Extension popup](screenshots/extension-popup-chrome.png) | ![Extension options](screenshots/extension-options-chrome.png) |

**Save from the iPhone share sheet.** The Save to Content Digest Shortcut sits in the share sheet.

![Save to Content Digest in the iPhone share sheet](screenshots/share-sheet-iphone.png)

**Morning brief.** The slim email: every save from the last 24 hours, each with its title, its category and a two-line summary.

![Morning brief email on iPhone](screenshots/brief-iphone.png)

## Roadmap

| Version | Goal | Status |
|---|---|---|
| v0.1 | Frictionless capture and trustworthy summaries | Shipped |
| v0.2 | Return loop: digest email and item states | Shipped; item states retired in v0.6 |
| v0.3 | Search, timezone-aware timestamps, reader-proxy fallback | Shipped |
| v0.4 | Reddit, extractor registry, ask-your-KB, Chrome extension | Shipped |
| v0.5 | Close the loop: auth everywhere, a backlog email with one-tap state links, a review deck, auto-archive | Shipped; all but auth retired in v0.6 |
| v0.6 | Capture and knowledge base: everything visible again, slim brief, Tool category, safe short links, links each post points to, summary self-check, local models only | Shipped |
| v1 | Personalization: surface content based on what you act on | Dropped (owner, 2026-12-11): needs the act/archive signal of the v0.5 loop, retired by decision 14 (2026-09-30) |

No new features scheduled; small fixes only. Parked, with no target version: a save-to-digest MCP server (`/add` and `/ask` as tools), a push channel for content-free health alerts, host failover, and a native Swift menu bar client. Dropped: personalization, topic clustering, bulk harvest of LinkedIn saved posts, export to Notion or Obsidian, and multi-user digests. Details: [docs/roadmap.md](docs/roadmap.md).

## Latest changes

There are no tagged releases. The server reports v0.6 and the Chrome extension is 0.6.4. Full history: [docs/worklog.md](docs/worklog.md) and [docs/decision-log.md](docs/decision-log.md).

- 2026-12-26: a YouTube link whose captions YouTube blocks is saved at once and completed later, instead of failing. The morning brief tries once more when the mail server fails before the email is handed over. Chrome extension 0.6.4.
- 2026-12-17: YouTube videos with captions in any language can be saved, not only English ones, and a link that YouTube blocks for a while is retried.
- 2026-11-25: a capture without a valid token, or a cookie request from another site, is refused before anything is written to the inbox. The serving host's packages are pinned in requirements-server.txt, and deploys accept only signed commits.
- 2026-10-30: the token never appears in a URL. /health without the token says only ok and the version. Bad Content-Length values are refused, and page fetches dial only checked addresses. Chrome extension 0.6.3.
- 2026-10-22: v0.6 (decision 14). The one-at-a-time review loop retired, every item visible again, slim brief, Tool category, safe short links, summary self-check, local models only.

## Deployment

The author runs the server on an always-on Mac that deploys from GitHub on its own. Every 15 minutes it fetches origin. When main has moved and every new commit carries a good SSH signature from the owner's key (or the owner accepted it by hand after review), it hard-resets to the new commit, runs a `py_compile` check and restarts the server. An unsigned commit, or one made on GitHub's website, is not deployed and the old code keeps running; a failed compile also leaves the running service untouched. Any deployed commit restarts the server, documentation-only ones included.

To ship: commit on main (commits are signed) and push to GitHub from the development machine. No other branch is pushed. Never edit code on the serving host; the next deploy overwrites it. Runtime data (`knowledge.json`, `secrets.json`, and friends) is gitignored and survives deploys.

## Known limitations

- The local model must be reachable for summarization; while it is down, saves wait in the failures list and are retried.
- The Shortcut, the extension and the menu bar client reach the server at a fixed address. A LAN address changes when the server's network changes; a tailnet address does not, so prefer the tailnet.
- YouTube videos without captions in any language hit the fetch failure guard rather than guessing from the title.
- YouTube can block the server's address for hours or days. A link saved in that time has no summary until a later try gets through; if the title lookup is refused too, the link goes to the failures list, as before.
- Bulk harvesting of LinkedIn saved posts is not planned (dropped in the 2026-08-17 review); the Chrome extension captures one post at a time by right-click or pasted permalink.
- No TLS; see Network exposure above.
- Dates on cards and the brief's 24-hour window use a fixed UTC+4 (Dubai) offset; there is no time zone setting.

## Privacy

Saved items, summaries, embeddings, and the knowledge base live in plain files on the server machine, and only a local model ever reads the text of what you save. What leaves the machine: the fetches for the links you save, including three third-party helpers that learn which post or page you saved (api.fxtwitter.com for X posts, the arctic-shift archive when old.reddit.com fails, and the r.jina.ai reader proxy for blocked pages); the morning brief over Gmail SMTP; and, from your browser, the Montserrat font that the knowledge base page loads from Google Fonts. Leave the SMTP settings out of `config.json` and no brief is sent.

## License

MIT for the source code; see [LICENSE](LICENSE). The name, logos, icons and other brand assets are not covered; see [TRADEMARKS.md](TRADEMARKS.md).

## Author

Built by Shashank Karpal, with credit to u/sunlesshalo and Karl for the original idea.

> Designed and built with Claude (Anthropic).
