#!/usr/bin/env python3
"""Content Digest Server -- headless, always-on URL processor."""

import hmac
import ipaddress
import json
import math
import os
import re
import socketserver
import sys
import threading
import time
import traceback
import unicodedata
import urllib.request
import weakref
from datetime import datetime, timezone, timedelta
import fcntl
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

# Anchor to this file's directory, like daily_brief.py, so the server and the
# brief always agree on where runtime data lives regardless of machine.
BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))
from extractors import get_extractor, normalize_url, artifact_urls, container_page_reason
from extractors import guarded_urlopen, is_short_link, RetryLater, NoCaptions
from extractors import fetch_youtube_content, read_youtube
from extractors import log_error, log_id   # a log line never holds a saved URL
from extractors import blocked_url_reason as _blocked_url_reason   # the SSRF guard

DATA_FILE = BASE_DIR / "knowledge.json"
FAILURES_FILE = BASE_DIR / "failures.json"
HTML_FILE = BASE_DIR / "knowledge.html"
INBOX_FILE = BASE_DIR / "inbox.json"
EMB_FILE = BASE_DIR / "embeddings.json"
DISMISSED_FILE = BASE_DIR / "dismissed.json"
DISMISSED_CAP = 1000

# Brand lockup for the /view header; falls back to plain text if missing.
LOGO_SVG = ""
try:
    LOGO_SVG = (BASE_DIR / "design" / "logo" / "content-digest-lockup-horizontal-dark.svg").read_text()
except Exception:
    pass

VALID_CATEGORIES = {"Work", "Learning", "Entertainment", "News", "Ideas", "Tool"}
RETRY_INTERVAL_HOURS = 6
RETRY_FIRST_SWEEP_SECONDS = 600
MAX_AUTO_RETRIES = 3

# A YouTube link whose captions are blocked is saved as a pending card and
# tried again this many hours after the save (2026-12-26): once after an hour,
# every 6 hours for 3 days, then daily up to day 14. Slow on purpose, so the
# tries do not feed the block: one card per tick, and never within a minute
# of another YouTube lookup.
PENDING_TRY_HOURS = (1, *range(6, 73, 6), *range(96, 337, 24))
NO_CAPTIONS_WAIT_HOURS = 24   # a new upload has no captions until YouTube has made them
PENDING_TICK_SECONDS = 60
YOUTUBE_SPACING_SECONDS = 60
PENDING_CATEGORY = "Video"   # not a guess, and never the model's to choose
NOTE_BLOCKED = "Summary pending: YouTube blocked the captions."
NOTE_NO_CAPTIONS_YET = "Summary pending: no captions yet."
NOTE_NOT_SUMMARIZED = "Summary pending: the captions could not be summarized yet."
NOTE_NO_CAPTIONS = "No captions could be read."
NOTE_NO_SUMMARY = "No summary could be made from the captions."

# Decision 14 (2026-09-30): one-at-a-time triage and resurfacing are retired
# (the brief's backlog items and signed links, the deck, the card-level
# Act / Later / Archive controls, the fatigue ledger, the weekly loop line),
# and auto-archive decay is off. migrations.py put back every item decay
# archived. The state fields already on items stay as history; resurface.json,
# triage_log.jsonl and loopcheck-history.txt stay on disk and are no longer
# written.

# D1 (2026-09-05): runtime watchdog. The server proves it is alive by writing
# heartbeat.json every HEARTBEAT_SECONDS, and records the last authenticated
# contact per client in clients.json (the X-Client header names the client;
# unauthenticated requests and /health polls never count). The brief and the
# menu bar client read these to tell a quiet week from a dead capture path.
SERVER_VERSION = "0.6"
# One timezone for every timestamp the server writes (the host runs in +04).
TZ = timezone(timedelta(hours=4))


class _DatedLines:
    """Stdout of the running server: the local date and time (TZ) at the start
    of every line, e.g. "2026-12-19 19:12:03 [req] POST /add_sync 200
    client=shortcut", so a log line can be tied to its day without matching it
    to inbox.json (round Q1-4: the request log had no dates). Every print of
    every module (extractors, migrations) gets the same stamp. A line is
    written whole, under one lock, when its newline arrives: print() makes two
    writes, and requests, the retry sweep and the heartbeat print from their
    own threads, so text is held per thread and lines never mix. Text without
    a newline waits for one, and is never lost: a flush, the end of its
    thread or the end of the process writes it as a line of its own (every
    print in the server ends its line, so none of them is cut).
    Stdout only: the job sends stderr (tracebacks) to its own error log file,
    not to the request log, and that file stays as it was."""

    STAMP = "%Y-%m-%d %H:%M:%S "

    class _Owner:
        """Lives as long as its thread's local data; its finalizer writes the
        thread's unfinished line when the thread ends or the process exits."""

    def __init__(self, stream, clock=None):
        self._stream = stream
        self._clock = clock or (lambda: datetime.now(TZ))
        # Reentrant: a finalizer can run from garbage collection in a thread
        # that is already writing.
        self._lock = threading.RLock()
        self._local = threading.local()

    def _held(self):
        held = getattr(self._local, "held", None)
        if held is None:
            held = self._local.held = []
            self._local.owner = self._Owner()
            weakref.finalize(self._local.owner, self._write_held, held)
        return held

    def _write_lines(self, lines):
        stamp = self._clock().strftime(self.STAMP)
        with self._lock:
            self._stream.write("".join(stamp + line + "\n" for line in lines))

    def _write_held(self, held):
        if held:
            text = "".join(held)
            held.clear()
            self._write_lines([text])

    def write(self, text):
        held = self._held()
        *lines, rest = ("".join(held) + text).split("\n")
        held[:] = [rest] if rest else []
        if lines:
            self._write_lines(lines)
        return len(text)

    def flush(self):
        self._write_held(self._held())
        with self._lock:
            self._stream.flush()

    def __getattr__(self, name):
        return getattr(self._stream, name)


if __name__ == "__main__":
    # Only the running server dates its log; an imported server (the tests)
    # keeps a plain stdout. Set before the first print, the token warning
    # below included.
    sys.stdout = _DatedLines(sys.stdout)
STARTED_AT = datetime.now(TZ).isoformat()
HEARTBEAT_FILE = BASE_DIR / "heartbeat.json"
CLIENTS_FILE = BASE_DIR / "clients.json"
BRIEF_SENT_FILE = BASE_DIR / "brief_sent.json"   # written by daily_brief.py after each successful send
HEARTBEAT_SECONDS = 300
KNOWN_CLIENTS = {"mac-client", "extension", "shortcut", "view", "brief"}

# ---------------------------------------------------------------------------
# Content quality gates. Three layers, because each one has caught real junk:
#   1. _blocked_url_reason: placeholder domains, localhost, private IPs
#      (the KB once saved its own /view page and example.com). It lives in
#      extractors.py as blocked_url_reason since 2026-10, so the short-link
#      resolver there checks every redirect hop with the same guard.
#   2. _junk_content_reason: interstitial / authwall / proxy-error text that
#      arrives with HTTP 200 and a non-empty body (lnkd.in redirect pages,
#      r.jina.ai "request timed out" bodies).
#   3. _junk_analysis_reason: last line of defense on the MODEL OUTPUT, for
#      junk phrasings that slip past 1 and 2.
# A page that fails any layer becomes a recorded failure (visible, retryable),
# never a saved item.
# ---------------------------------------------------------------------------

_JUNK_CONTENT_MARKERS = (
    "checking your browser before accessing",
    "check your browser before accessing",
    "you're being redirected",
    "you are being redirected",
    "if you are not redirected",
    "if you're not redirected",
    "click here if you are not automatically redirected",
    "redirecting you to",
    "enable javascript and cookies",
    "please enable javascript",
    "agree & join linkedin",
    "sign in to view",
    "join now to see",
    "verify you are human",
    "complete the security check",
    "attention required! | cloudflare",
    "just a moment...",
    "access to this page has been denied",
    "request timed out",
    "err_timed_out",
    "warning: target url returned error",
    "this domain is for use in illustrative examples",
    "this domain is established to be used for illustrative examples",
)

# Substring markers: junk wherever they appear in a title.
_JUNK_TITLE_MARKERS = (
    "untitled", "short title", "no title", "access check", "access warning",
    "agree & join", "browser verification", "browser check", "security check",
    "page not found", "just a moment", "lnkd.in",
)
# Exact-title markers: junk only when they ARE the whole title.
_JUNK_TITLE_EXACT = ("learn more", "redirect", "error", "error page", "sign in", "home")

_JUNK_SUMMARY_MARKERS = (
    "does not contain any substantive content",
    "appears to be an experimental placeholder",
    "check your browser",
    "being redirected",
    "redirection page",
    "before accessing",
    "agreeing to the platform's terms",
    "this article is empty",
    "no content could be extracted",
)


MAX_FETCH_BYTES = 2_000_000    # cap on any remote body we read
MAX_BODY_BYTES = 1_000_000     # cap on a POST body (extension captures are <= 20k chars)

# POST paths whose feature was retired. Any POST path without a handler falls
# through to the add path at the end of do_POST (that keeps old capture
# clients working), so a retired path must be listed here: otherwise a button
# on an old cached page would turn its item URL into a new save (red team,
# 2026-10). A retired path answers 410 {"status": "retired"} and records nothing.
# /state and /deck/skip: the card-level triage buttons and the deck (decision 14).
RETIRED_POST_PATHS = frozenset({"/state", "/deck/skip"})

# The only paths the request log names. Anything else is logged as "-": it can
# be a pasted address, a login or a token (tests/test_request_log.py checks
# that every route in this file is listed).
LOGGED_PATHS = RETIRED_POST_PATHS | {
    "/", "/view", "/triage", "/failures", "/manifest.webmanifest", "/add",
    "/add_sync", "/ask", "/retry", "/delete", "/failures/delete"}


def _js(obj):
    """JSON for inlining inside a <script> block: json.dumps does not escape
    '</', so a title or URL containing '</script>' broke out of the script
    context (stored XSS, audit 2026-09-02)."""
    return json.dumps(obj).replace("</", "<\\/")


def _atomic_write_text(path, text):
    """Write through a temp file named for this file and this thread, then
    rename it into place. Every writer used with_suffix(".tmp"), which is
    knowledge.tmp for knowledge.json AND knowledge.html, so a page render
    racing a data write could rename the page over the knowledge base
    (review, 2026-10)."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(text)
        tmp.rename(path)
    except Exception:
        tmp.unlink(missing_ok=True)   # a full disk must not leave stray copies
        raise


# Temp names this server and migrations.py write. A writer killed mid-write
# (a deploy restart lands mid-write now and then) leaves one behind.
_STRAY_TMP_RE = re.compile(r"^[\w.-]+\.\d+\.\d+\.tmp$")
_MIGRATION_TMP_NAMES = ("knowledge.json.tmp", "migrations.json.tmp")


def _sweep_stray_temp_files():
    """Remove temp files left by a killed writer. Called at start-up before
    any writer runs, so none of them can be live. Other files are left alone
    (daily_brief.py writes its own brief_sent.tmp)."""
    removed = 0
    for p in BASE_DIR.glob("*.tmp"):
        if _STRAY_TMP_RE.match(p.name) or p.name in _MIGRATION_TMP_NAMES:
            try:
                p.unlink()
                removed += 1
            except OSError:
                pass
    if removed:
        print(f"[startup] removed {removed} stray temp file(s)", flush=True)
    return removed


def _write_html(text):
    """Atomic replace so a reader never sees a torn knowledge.html."""
    _atomic_write_text(HTML_FILE, text)


# Characters of the scripts that put no spaces between words (Thai to Lao,
# Burmese, Khmer, Japanese, Chinese). One word: one of them, or a run of others.
_SPACELESS = r"\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff"
_WORD_RE = re.compile(rf"[{_SPACELESS}]|[^\s{_SPACELESS}]+")


def _junk_content_reason(text):
    """Detect interstitial, authwall, and proxy-error bodies that arrive as
    HTTP 200. Real articles mentioning these phrases are long; junk pages are
    short, so markers only reject when the body is small."""
    if not text:
        return "Empty content"
    t = text.strip()
    # Captions only: a page in a script without spaces can be a login wall, and
    # the count by spaces stops a short one. 80 characters of such a script
    # say about as much as 200 of English.
    captions = t.startswith("YouTube video: ")
    if len(t) < 200 and not (captions and len(re.findall(f"[{_SPACELESS}]", t)) >= 80):
        return f"Content too short ({len(t)} chars)"
    words = _WORD_RE.findall(t) if captions else t.split()
    if len(words) < 40:
        return f"Content too short ({len(words)} words)"
    if len(set(w.lower() for w in words)) < 20:
        return "Content is repetitive boilerplate"
    low = t.lower()
    if len(t) < 2500:
        for marker in _JUNK_CONTENT_MARKERS:
            if marker in low:
                return f"Interstitial/error page detected: '{marker}'"
    return None


def _junk_analysis_reason(analysis):
    """Final gate on the model output before anything is saved."""
    if analysis.get("unusable"):
        return f"Model flagged content unusable: {str(analysis.get('reason', ''))[:120]}"
    title = str(analysis.get("title", "")).strip().lower()
    if title in _JUNK_TITLE_EXACT:
        return f"Junk title detected: '{title[:60]}'"
    for marker in _JUNK_TITLE_MARKERS:
        if marker in title and len(title) < 60:
            return f"Junk title detected: '{title[:60]}'"
    summary = str(analysis.get("summary", "")).strip().lower()
    for marker in _JUNK_SUMMARY_MARKERS:
        if marker in summary:
            return f"Junk summary detected: '{marker}'"
    return None

OLLAMA_URL = "http://localhost:11434/api/chat"
OLLAMA_EMBED_URL = "http://localhost:11434/api/embeddings"
OLLAMA_EMBED_MODEL = "nomic-embed-text"
OLLAMA_MODEL = "qwen2.5:3b"
# Local models only (owner rule). The Groq cloud fallback was removed in
# 2026-10: with Ollama down it sent the page text to Groq even with an empty
# key. A secrets.json that still carries groq_api_key is simply not read.
_SECRETS = json.loads(Path(BASE_DIR / "secrets.json").read_text())

AUTH_TOKEN = _SECRETS.get("auth_token", "")
if AUTH_TOKEN in ("", "NEW_TOKEN", "YOUR_TOKEN_HERE"):
    # A known placeholder is treated as no token at all: better to reject
    # everything loudly than to run production auth on a guessable string.
    AUTH_TOKEN = ""
    print("[server] WARNING: auth_token is missing or a placeholder in secrets.json; "
          "all authenticated endpoints will reject requests until a real token is set.")

COOKIE_NAME = "cd_session"


def _session_cookie_value():
    """Cookie value derived from the token: proves knowledge of the secret
    without ever placing the bearer token itself in browser storage."""
    return hmac.new(AUTH_TOKEN.encode(), b"content-digest-cookie-v1", "sha256").hexdigest()


# Trusted source ranges: loopback, RFC1918 private, and the 100.64/10 CGNAT
# block Tailscale uses. Anything else (a port-forward, a public interface)
# is refused outright, before auth is even considered.
_TRUSTED_SOURCE_RE = re.compile(
    r"^(127\.|10\.|192\.168\."
    r"|172\.(1[6-9]|2\d|3[01])\."
    r"|100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.)"
)


def _trusted_source(ip):
    return ip == "::1" or bool(_TRUSTED_SOURCE_RE.match(ip))


# Explicit bind (audit A8, 2026-09-05). By default the server still listens on
# 0.0.0.0 behind the source allowlist above. When the gitignored config.json
# carries "bind_addresses": ["127.0.0.1", "<private-network address>"], it
# listens on exactly those instead, one ThreadingHTTPServer per address, so a
# packet from any other interface is refused by the kernel before Python sees
# it. Shipped switched off: turning it on is a config edit on the host, and it
# drops home-LAN capture unless that address is listed too.
BIND_RETRY_SECONDS = 120   # a tailnet address may appear seconds after login
BIND_RETRY_DELAY = 5
CONFIG_FILE = BASE_DIR / "config.json"


class CaptureServer(ThreadingHTTPServer):
    """ThreadingHTTPServer without the reverse DNS lookup at bind time.

    http.server.HTTPServer.server_bind calls socket.getfqdn(host) between bind
    and listen. On the serving host that lookup of "0.0.0.0" took 35 s on
    2026-10-22, so every restart left capture refusing connections that long.
    server_name feeds only CGI environment variables, which this server never
    builds, so the bound host string is enough."""

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = host
        self.server_port = port


def _bind_addresses_from_config():
    """The optional bind_addresses list from config.json; [] when absent."""
    try:
        cfg = json.loads(CONFIG_FILE.read_text()) if CONFIG_FILE.exists() else {}
    except Exception as e:
        print(f"[server] config.json unreadable ({type(e).__name__}); binding 0.0.0.0", flush=True)
        return []
    addrs = cfg.get("bind_addresses") or []
    if not isinstance(addrs, list):
        return []
    out = []
    for a in addrs:
        try:
            ipaddress.ip_address(str(a).strip())
            out.append(str(a).strip())
        except ValueError:
            print(f"[server] ignoring invalid bind address {a!r}", flush=True)
    return out


def _bind_servers(addresses, port, handler, retry_seconds=BIND_RETRY_SECONDS,
                  delay=BIND_RETRY_DELAY, server_cls=CaptureServer, sleep=time.sleep):
    """Bind one server per address, retrying each for up to retry_seconds
    because an interface address can arrive after the LaunchAgent starts.
    Returns the servers that bound; an address that never binds is logged and
    skipped so the others still serve."""
    servers = []
    for addr in addresses:
        deadline = time.monotonic() + retry_seconds
        while True:
            try:
                servers.append(server_cls((addr, port), handler))
                break
            except OSError as e:
                if time.monotonic() >= deadline:
                    print(f"[server] could not bind {addr}:{port} after {retry_seconds}s: {e}", flush=True)
                    break
                sleep(delay)
    return servers

is_processing = False
data_lock = threading.Lock()


def _load_data():
    if DATA_FILE.exists():
        return json.loads(DATA_FILE.read_text())
    return {"items": []}


def _save_data(data):
    _atomic_write_text(DATA_FILE, json.dumps(data, indent=2))


def fetch_url_content(url):
    import urllib.request
    ua = {'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36'}
    # Source-aware extractors first (Reddit, YouTube, X). Reddit is exclusive:
    # the generic path is known-blocked (direct fetch 403s, jina IPs banned),
    # so falling through would only waste two timeouts.
    extractor, exclusive = get_extractor(url)
    if extractor:
        if extractor is fetch_youtube_content:
            _note_youtube_lookup()
        try:
            text = extractor(url)
        except RetryLater:
            raise   # process_url records a retryable "fetch" failure
        except Exception as e:
            print(f'[fetch] extractor error: {log_error(e)}')
            text = None
        if text:
            return text
        if exclusive:
            return None
        print('[fetch] extractor empty; falling back to generic path')
    # Primary: direct fetch + trafilatura extraction
    try:
        import trafilatura
        req = urllib.request.Request(url, headers=ua)
        with guarded_urlopen(req, timeout=15) as r:   # every redirect checked before it is followed
            final = r.geturl() or url
            blocked = _blocked_url_reason(final, resolve=False) if final != url else None
            if blocked:
                raise ValueError(f"redirected to a blocked address ({blocked})")
            html = r.read(MAX_FETCH_BYTES).decode('utf-8', errors='ignore')
        text = trafilatura.extract(html, include_comments=False, include_tables=True)
        if text:
            return text[:3000]
        print('[fetch] direct extract empty; trying reader proxy')
    except Exception as e:
        print(f'[fetch error] direct: {log_error(e)}; trying reader proxy')
    # Fallback: reader proxy for sites that block direct fetch.
    # NOTE: the proxy returns error bodies ("request timed out") with HTTP 200,
    # so its output must pass the junk gate, not just a length check.
    try:
        req = urllib.request.Request('https://r.jina.ai/' + url, headers=ua)
        with guarded_urlopen(req, timeout=30) as r:
            md = r.read(MAX_FETCH_BYTES).decode('utf-8', errors='ignore')
        if md and len(md.strip()) > 300 and not _junk_content_reason(md.strip()[:3000]):
            print('[fetch] reader proxy succeeded')
            return md[:3000]
        print('[fetch] reader proxy returned too little or junk')
    except Exception as e:
        print(f'[fetch error] reader proxy: {log_error(e)}')
    return None


def _build_prompt(url, content):
    return f"""Analyze this saved article or post. Return ONLY a JSON object, no other text, no markdown.

URL: {url}
Content: {content[:2000]}

FIRST, decide if this is real content. If the text is a login wall, a "checking your browser" or redirect notice, a CAPTCHA page, an error message, a cookie banner, or an empty placeholder rather than an actual article or post, return exactly:
{{"unusable": true, "reason": "one short sentence why"}}

Otherwise return exactly this JSON, with the title, summary, action points and tags written in English whatever the language of the content:
{{
  "title": "short descriptive title max 10 words",
  "summary": "detailed summary of 150-200 words explaining what this is about, key points, and why it matters",
  "action_points": ["specific action or takeaway 1", "specific action or takeaway 2", "specific action or takeaway 3"],
  "category": "one of: Tool, Work, Learning, Entertainment, News, Ideas",
  "tags": ["tag1", "tag2", "tag3"],
  "relevance": 3
}}

CATEGORY DECISION RULES (apply in this order, stop at first match):

1. TOOL: a tool, app, repo, extension or product someone built and linked. The post's main point is the thing itself: an open-source repo, a browser extension, an app, a plugin, a CLI, a product shown by its maker.

2. NEWS: published in the last 30 days AND reports on a specific event, announcement, product launch, funding round, acquisition, policy change, or industry development. Time-sensitive.

3. ENTERTAINMENT: primary purpose is enjoyment, not utility. Movies, TV, music, sports, games, humor, lifestyle, celebrity, food-for-fun, travel-for-fun.

4. LEARNING: teaches a specific skill or explains how something works at a technical level. Tutorials, step-by-step guides, deep-dives into protocols, frameworks, languages, tools, scientific concepts, technical primers.

5. IDEAS: opinion, essay, framework, mental model, philosophy, strategy thinking, perspective pieces, thought leadership without a step-by-step.

6. WORK: ONLY use if the content is directly applicable to a specific professional workflow: sales tactics, GTM playbooks, B2B strategy, hiring, management, business operations, productivity workflows you would action this week.

Pick exactly one. When in doubt between two, pick the one LATER in this list (Tool > News > Entertainment > Learning > Ideas > Work).

Write every value in English, even when the content is in another language."""


def _parse_response(text):
    match = re.search(r'```(?:json)?\s*\n?(.*?)\n?\s*```', text, re.DOTALL)
    if match:
        text = match.group(1).strip()
    think_match = re.search(r'</think>(.*)', text, re.DOTALL)
    if think_match:
        text = think_match.group(1).strip()
    return json.loads(text)


def _try_ollama(prompt):
    body = json.dumps({
        "model": OLLAMA_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False
    }).encode()
    req = urllib.request.Request(
        OLLAMA_URL,
        data=body,
        headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        result = json.loads(resp.read().decode())
    return result["message"]["content"]


def analyze_with_ai(url, content):
    """Summarize with the local model. There is no other endpoint: when Ollama
    is down this raises, process_url records an "ai" failure, and the retry
    sweep tries again later. The page text never leaves the host."""
    prompt = _build_prompt(url, content)
    try:
        text = _try_ollama(prompt)
    except Exception as e:
        print(f"[ai] Ollama failed ({type(e).__name__}: {e})")
        raise
    print(f"[ai] Processed via Ollama: {log_id(url)}")
    return _parse_response(text)


def validate_analysis(analysis, url):
    """Enforce the JSON contract before anything touches storage."""
    if not isinstance(analysis, dict):
        raise ValueError("AI response is not a JSON object")
    clean = {}
    title = analysis.get("title")
    clean["title"] = str(title).strip()[:120] if title else url[:60]
    summary = analysis.get("summary")
    clean["summary"] = str(summary).strip()[:2000] if summary else "No summary available"
    aps = analysis.get("action_points")
    clean["action_points"] = [str(a).strip()[:300] for a in aps if str(a).strip()][:5] if isinstance(aps, list) else []
    cat = str(analysis.get("category", "")).strip().title()
    clean["category"] = cat if cat in VALID_CATEGORIES else "Ideas"
    tags = analysis.get("tags")
    clean["tags"] = [str(t).strip()[:40] for t in tags if str(t).strip()][:6] if isinstance(tags, list) else []
    try:
        clean["relevance"] = max(1, min(5, int(analysis.get("relevance", 3))))
    except (TypeError, ValueError):
        clean["relevance"] = 3
    return clean


# ---------------------------------------------------------------------------
# Semantic search: local embeddings via Ollama, cosine retrieval, ask endpoint
# ---------------------------------------------------------------------------

emb_lock = threading.Lock()


def _load_embeddings():
    if EMB_FILE.exists():
        try:
            return json.loads(EMB_FILE.read_text())
        except Exception:
            return {}
    return {}


def _save_embeddings(embs):
    _atomic_write_text(EMB_FILE, json.dumps(embs))


def embed_text(text):
    """Return an embedding vector via local Ollama, or None (graceful skip)."""
    try:
        body = json.dumps({"model": OLLAMA_EMBED_MODEL, "prompt": text[:2000]}).encode()
        req = urllib.request.Request(
            OLLAMA_EMBED_URL, data=body,
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            vec = json.loads(resp.read().decode()).get("embedding")
        return vec if vec else None
    except Exception as e:
        print(f"[embed] unavailable ({type(e).__name__}); skipping")
        return None


def _item_embed_source(item):
    return f"{item.get('title', '')}\n{item.get('summary', '')}\n{' '.join(item.get('tags', []))}"


def embed_item(item):
    vec = embed_text(_item_embed_source(item))
    if vec is None:
        return
    if not _same_save(item["url"], item.get("saved_at")):
        return   # deleted or saved again meanwhile; that save embeds its own item
    with emb_lock:
        embs = _load_embeddings()
        embs[item["url"]] = vec
        _save_embeddings(embs)


def _cosine(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def backfill_embeddings():
    """Embed any saved items that do not have vectors yet. Runs at startup."""
    embs = _load_embeddings()
    items = _load_data()["items"]
    missing = [i for i in items if i["url"] not in embs and not i.get("pending")]
    if not missing:
        return
    print(f"[embed] Backfilling {len(missing)} item(s)")
    done = 0
    for item in missing:
        vec = embed_text(_item_embed_source(item))
        if vec is None:
            print("[embed] Backfill aborted: embedding endpoint unavailable")
            return
        with emb_lock:
            embs = _load_embeddings()
            embs[item["url"]] = vec
            _save_embeddings(embs)
        done += 1
    print(f"[embed] Backfilled {done} item(s)")


def answer_question(question):
    """Retrieve the most relevant saved items and answer from them."""
    qvec = embed_text(question)
    items = [i for i in _load_data()["items"] if not i.get("pending")]   # nothing to answer from yet
    scored = []
    if qvec:
        embs = _load_embeddings()
        for item in items:
            vec = embs.get(item["url"])
            if vec:
                scored.append((_cosine(qvec, vec), item))
        scored.sort(key=lambda x: x[0], reverse=True)
        top = [i for _, i in scored[:6]]
    else:
        # Degraded mode: keyword match when no embedding model is available
        q = question.lower()
        words = [w for w in re.split(r"\W+", q) if len(w) > 2]
        def kw_score(i):
            hay = f"{i.get('title','')} {i.get('summary','')} {' '.join(i.get('tags', []))}".lower()
            return sum(1 for w in words if w in hay)
        ranked = sorted(items, key=kw_score, reverse=True)
        top = [i for i in ranked[:6] if kw_score(i) > 0]
    if not top:
        return {"answer": "Nothing in your knowledge base matches that question yet.", "sources": []}
    context = "\n\n".join(
        f"[{n+1}] {i['title']}\nSummary: {i['summary']}\nURL: {i['url']}"
        for n, i in enumerate(top))
    prompt = f"""You are the user's personal knowledge base assistant. Answer the question using ONLY the saved items below. Be concise and specific. Cite items as [1], [2] etc. If the items do not contain the answer, say so plainly.

Question: {question}

Saved items:
{context}

Answer:"""
    try:
        answer = _try_ollama(prompt)
    except Exception:
        return {"answer": "The local model is unavailable right now. Here are the closest matches instead.",
                "sources": [{"title": i["title"], "url": i["url"]} for i in top]}
    answer = re.sub(r"<think>.*?</think>", "", answer, flags=re.DOTALL).strip()
    return {"answer": answer[:3000],
            "sources": [{"title": i["title"], "url": i["url"]} for i in top]}




def _load_failures():
    if not FAILURES_FILE.exists():
        return {"items": []}
    with open(FAILURES_FILE, "r") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_SH)
        try:
            return json.load(f)
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def _save_failures(data):
    with open(FAILURES_FILE, "w") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            json.dump(data, f, indent=2)
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def _record_inbox(url, authed=False):
    """Durable capture log. `authed` records whether the request carried a
    valid credential: the reconcile sweep only re-queues authenticated
    entries, otherwise the pre-auth capture was an unauthenticated write path
    into the whole pipeline (audit 2026-09-02). Capped so a chatty peer
    cannot grow the file without bound."""
    now = datetime.now(TZ).isoformat()
    try:
        inbox = json.loads(INBOX_FILE.read_text()) if INBOX_FILE.exists() else {"items": []}
    except Exception:
        inbox = {"items": []}
    inbox["items"].insert(0, {"url": url, "received_at": now, "authed": bool(authed)})
    inbox["items"] = inbox["items"][:500]
    _atomic_write_text(INBOX_FILE, json.dumps(inbox, indent=2))
    print("[inbox] Captured: " + log_id(url))


def _record_failure(url, error_type, error_reason):
    now = datetime.now(TZ).isoformat()
    failures = _load_failures()
    existing = next((f for f in failures["items"] if f["url"] == url), None)
    if existing:
        existing["last_failed_at"] = now
        existing["retry_count"] = existing.get("retry_count", 0) + 1
        existing["error_type"] = error_type
        existing["error_reason"] = error_reason
    else:
        failures["items"].insert(0, {
            "url": url,
            "first_failed_at": now,
            "last_failed_at": now,
            "retry_count": 0,
            "error_type": error_type,
            "error_reason": error_reason,
        })
    _save_failures(failures)
    print("[failure] Recorded " + error_type + ": " + log_id(url))


def _remove_failure(url):
    failures = _load_failures()
    before = len(failures["items"])
    failures["items"] = [f for f in failures["items"] if f["url"] != url]
    if len(failures["items"]) < before:
        _save_failures(failures)


def _load_dismissed():
    try:
        d = json.loads(DISMISSED_FILE.read_text()) if DISMISSED_FILE.exists() else {}
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _dismiss(url):
    """Remember that the owner deleted this link (a saved item or a failure),
    so the self-healing inbox sweep never brings it back. Without this, a
    deleted link that had an authenticated inbox entry became an "orphan" and
    _reconcile_inbox re-queued it within one sweep, which broke the v0.1 rule
    that a delete is persistent. Keyed by the raw and the normalized form,
    value = when. A later capture of the same link (a newer inbox entry) is
    still processed, because _reconcile_inbox compares the two times."""
    now = datetime.now(TZ).isoformat()
    d = _load_dismissed()
    keys = {url}
    try:
        keys.add(normalize_url(url))
    except Exception:
        pass
    for k in keys:
        if k:
            d[k] = now
    if len(d) > DISMISSED_CAP:
        d = dict(sorted(d.items(), key=lambda kv: kv[1])[-DISMISSED_CAP:])
    _atomic_write_text(DISMISSED_FILE, json.dumps(d, indent=2))


def _deleted_since(url, since):
    """Whether the owner deleted the link after since, the time a background
    try picked it. None (a new share) is never held back by an old delete."""
    return bool(since) and _load_dismissed().get(url, "") >= since


def _self_heal_failures():
    data = _load_data()
    saved_urls = {i["url"] for i in data["items"]}
    failures = _load_failures()
    before = len(failures["items"])
    failures["items"] = [f for f in failures["items"] if f["url"] not in saved_urls]
    removed = before - len(failures["items"])
    if removed > 0:
        _save_failures(failures)
        print("[startup] Self-healed " + str(removed) + " stale failure(s)")


# Summary self-check (decision 14, red-teamed 2026-10): no second model pass
# (the host has 8 GB and the model already fills it). Every name and number
# in the summary must appear in the text it was made from; what does not is
# listed, never rewritten. Pure text work on bounded input, so it needs no
# timeout; it runs after the save and a failure never touches the save.
_NAME_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:['’.-][A-Za-z0-9]+)*")
_NUMBER_TOKEN_RE = re.compile(r"\d+(?:[.,]\d+)*")
_SENTENCE_START_RE = re.compile(r"(?:^|[.!?:;]['\")\]]*\s+|\n\s*(?:[-*•]\s*)?)$")
_COMMON_CAPITALS = {"i", "a", "an", "the", "this", "that", "these", "those", "it", "its", "in", "on",
                    "for", "and", "or", "but", "if", "as", "at", "by", "to", "of", "with", "from"}
# Generic acronyms a summary uses as plain words; not names of anyone or
# anything. Calibrated 2026-10-22 on 24 live items: "AI" alone made 4 of the
# 6 flags while naming nothing the source left out.
_GENERIC_ACRONYMS = {"ai", "api", "apis", "ui", "ux", "llm", "llms", "saas", "b2b", "b2c", "ceo", "cto",
                     "cfo", "hr", "faq", "diy", "pdf", "url", "urls", "gpu", "cpu", "os", "ios", "kpi", "roi"}
SUMMARY_CHECK_MISSING_MAX = 10


def check_summary(summary, source, now=None):
    """{at, ok, names, numbers, missing}: how many distinct names and numbers
    the summary holds, and which of them the source text does not contain.
    A name is a capitalized word or an acronym that does not open a sentence;
    a number has at least two digits (single digits are too often spelled
    out in the source). Matching ignores case, a possessive 's and a plural s.
    Names are not looked up (names is 0) when a third or more of the source is
    in another script, such as Hindi captions: it spells them in that script."""
    summary = str(summary or "")[:2000]
    low = str(source or "")[:3000].lower()

    def plain(text):   # "२५०" is 250
        return re.sub(r"\d", lambda m: str(int(m.group())), text)
    digits = plain(re.sub(r"(?<=\d),(?=\d)", "", low))

    def present(token, hay):
        # A plural or a possessive without its apostrophe on either side
        # still counts ("Notion's" in the summary, "Notions" in the source).
        for t in (token, token[:-1] if token.endswith("s") and len(token) > 3 else None):
            if t and re.search(r"(?<![a-z0-9])" + re.escape(t) + r"s?(?![a-z0-9])", hay):
                return True
        return False

    # Letters and the vowel signs that go with them (L and M).
    letters = [c for c in low if unicodedata.category(c)[0] in "LM"]
    latin = 3 * sum(c < "\u0370" for c in letters) > 2 * len(letters) or not letters
    names, numbers, missing = [], [], []
    for m in _NAME_TOKEN_RE.finditer(summary) if latin else ():
        token = re.sub(r"['’]s$", "", m.group(0)).rstrip(".")
        opens_sentence = bool(_SENTENCE_START_RE.search(summary[:m.start()]))
        for i, word in enumerate(token.split("-")):   # "Electron-based" checks "Electron"
            if not any(c.isupper() for c in word) or len(word) < 2:
                continue
            if word.lower() in _COMMON_CAPITALS or word.lower() in _GENERIC_ACRONYMS:
                continue
            if i == 0 and opens_sentence and word[0].isupper() and word[1:].islower():
                continue   # a plain capitalized word opening a sentence or a bullet
            if word.lower() not in names:
                names.append(word.lower())
                if not present(word.lower(), low):
                    missing.append(word)
    for m in _NUMBER_TOKEN_RE.finditer(summary):
        num = plain(m.group(0)).replace(",", "").rstrip(".")
        if sum(c.isdigit() for c in num) < 2 or num in numbers:
            continue
        numbers.append(num)
        if not re.search(r"(?<![0-9.])" + re.escape(num) + r"(?![0-9])", digits):
            missing.append(m.group(0).rstrip(".,"))
    return {"at": (now or datetime.now(TZ)).isoformat(), "ok": not missing,
            "names": len(names), "numbers": len(numbers), "missing": missing[:SUMMARY_CHECK_MISSING_MAX]}


def _same_save(url, saved_at):
    """True while the stored item for url is still the save stamped saved_at."""
    return any(i["url"] == url and i.get("saved_at") == saved_at for i in _load_data()["items"])


def _update_item(url, fields, saved_at=None):
    """Merge fields into one saved item under the data lock. With saved_at,
    only into that same save: a slow background step must not land on an item
    that was deleted and saved again meanwhile (review, 2026-10). False when
    nothing was written."""
    with data_lock:
        data = _load_data()
        for item in data["items"]:
            if item["url"] == url and (saved_at is None or item.get("saved_at") == saved_at):
                item.update(fields)
                _save_data(data)
                return True
    return False


def enrich_item(url, content, summary="", saved_at=None):
    """Runs after the save, on its own thread, so it can never delay or fail
    one: summary_checked (the summary's names and numbers against the text it
    was made from) and artifact_urls (the links the post points to, short
    links resolved hop by hop through the SSRF guard). Each step that fails
    is skipped and logged; the other still lands."""
    fields = {}
    try:
        fields["summary_checked"] = check_summary(summary, content)
    except Exception as e:
        print(f"[enrich] summary check skipped: {type(e).__name__}: {e}")
    try:
        fields["artifact_urls"] = artifact_urls(content or "", own_url=url)
    except Exception as e:
        print(f"[enrich] links skipped: {log_error(e)}")
    if fields and _update_item(url, fields, saved_at=saved_at):
        missing = len(fields.get("summary_checked", {}).get("missing", []))
        print(f"[enrich] {len(fields.get('artifact_urls', []))} artifact link(s), "
              f"{missing} summary term(s) not in the source: {log_id(url)}")


def _log_reject(reason, url):
    """The kind of refusal only: the part after the colon can name the URL's
    host or quote the model. failures.json keeps the whole reason."""
    print(f"[reject] {reason.split(':')[0]}: {log_id(url)}")


def _summarize(url, content):
    """(analysis, None), or (None, (error type, reason)) when the text or the
    model's answer does not pass. Records nothing: the caller decides."""
    # Junk gate: interstitials, authwalls, and proxy-error bodies must
    # become visible failures, never summarized items.
    junk = _junk_content_reason(content)
    if junk:
        _log_reject(junk, url)
        return None, ("quality", junk)
    try:
        raw_analysis = analyze_with_ai(url, content)
    except Exception as e:
        print(f"[error] AI failed: {e}")
        return None, ("ai", f"{type(e).__name__}: {str(e)[:200]}")
    # Model-output gate: the model may flag unusable content, and junk
    # titles/summaries that slipped through are caught here.
    junk = _junk_analysis_reason(raw_analysis if isinstance(raw_analysis, dict) else {})
    if junk:
        _log_reject(junk, url)
        return None, ("quality", junk)
    try:
        return validate_analysis(raw_analysis, url), None
    except Exception as e:
        print(f"[error] AI validation failed: {e}")
        return None, ("ai", f"{type(e).__name__}: {str(e)[:200]}")


def _insert_item(item, since=None):
    """Put a new card on top; False when its link is already there, or was
    deleted while a background try (since) was running."""
    with data_lock:
        if _deleted_since(item["url"], since):
            return False
        fresh = _load_data()
        if item["url"] in [i["url"] for i in fresh["items"]]:
            return False
        fresh["items"].insert(0, item)
        _save_data(fresh)
    return True


def _after_summary(item, content):
    """What follows once a card has its summary, new or completed."""
    _write_html(build_html(_load_data()["items"]))
    threading.Thread(target=embed_item, args=(item,), daemon=True).start()
    threading.Thread(target=enrich_item, args=(item["url"], content, item["summary"], item["saved_at"]),
                     daemon=True).start()
    # Not the title: it can be the start of the URL, or name its host.
    print(f"[saved] {log_id(item['url'])} ({item['category']})")


def _already_saved(url):
    """The answer for a link that has a card, with a word on a summary that is
    still to come."""
    item = _pending_item(url)
    waiting = bool(item and item["pending"].get("next_try_at"))
    return {"status": "already_saved", "url": url, **({"pending": True} if waiting else {})}


def process_url(url, content=None, since=None):
    """Process one URL end to end. If content is provided (browser-side capture
    from the Chrome extension), the fetch step is skipped entirely. since is
    for background tries: when the link was picked (_deleted_since)."""
    global is_processing
    deleted = {"status": "failed", "error_type": "deleted", "reason": "The card was deleted meanwhile."}

    def failed(error_type, reason):
        if _deleted_since(url, since):
            return deleted
        if not _pending_item(url):   # one that appeared meanwhile has its own schedule
            _record_failure(url, error_type, reason)
        return {"status": "failed", "error_type": error_type, "reason": reason}

    def text_not_used(error_type):
        # A pending card keeps its own schedule; the failures list is for links
        # without a card. The sender still learns that the text was not used.
        return {"status": "failed", "error_type": error_type,
                "reason": "The page text could not be summarized. The card stays as it was."}
    try:
        is_processing = True
        posted, url = url, normalize_url(url)
        if log_id(posted) != log_id(url):
            print(f"[link] {log_id(posted)} is saved as {log_id(url)}")
        blocked = _blocked_url_reason(url)
        if blocked:
            _log_reject(blocked, url)
            return failed("quality", blocked)
        container = container_page_reason(url)
        if container:
            print(f"[reject] feed page, not a post: {log_id(url)}")
            return failed("quality", container)
        card = next((i for i in _load_data()["items"] if i["url"] == url), None)
        pending = card if card and card.get("pending") else None
        if card and not (pending and content):
            print(f"[skip] Already saved: {log_id(url)}")
            _remove_failure(url)
            return _already_saved(url)
        if content:
            content = str(content).strip()[:3000]
            print(f"[fetch] Using browser-captured content ({len(content)} chars)")
            junk = _junk_content_reason(content)
            if junk and pending:
                print(f"[fetch] Browser content rejected ({junk}); the card stays pending")
                return text_not_used("quality")
            if junk:
                print(f"[fetch] Browser content rejected ({junk}); refetching server-side")
                content = None
        if not content:
            if is_short_link(url):
                # normalize_url follows a short link to its destination; one
                # that is still short could not be resolved safely, and
                # fetching it would hand its redirects to urllib. Text the
                # browser sent is still used above, since nothing is fetched
                # then. "fetch" lets the retry sweep try again later.
                reason = "Short link could not be resolved to a safe address"
                _log_reject(reason, url)
                return failed("fetch", reason)
            try:
                content = fetch_url_content(url)
                if content is None:
                    print(f"[error] Could not fetch: {log_id(url)}")
                    return failed("fetch", "Could not fetch URL content")
            except Exception as e:
                if isinstance(e, RetryLater) and e.title:
                    return deleted if _deleted_since(url, since) else _save_pending(url, e.title, e.channel, since)
                print(f"[error] Fetch failed: {log_error(e)}")
                return failed("fetch", f"{type(e).__name__}: {str(e)[:200]}")
        analysis, failure = _summarize(url, content)
        if failure:
            return text_not_used(failure[0]) if pending else failed(*failure)
        try:
            if pending:
                item = _complete_pending(url, pending["saved_at"], analysis, content)
                if not item and url in [i["url"] for i in _load_data()["items"]]:
                    return _already_saved(url)   # completed or saved again meanwhile
                if not item:   # a delete is persistent: do not save it as new
                    return deleted
            else:
                item = {"url": url, **analysis, "state": "", "saved_at": datetime.now(TZ).isoformat()}
                inserted = _insert_item(item, since)
                _remove_failure(url)
                if not inserted and _deleted_since(url, since):
                    return deleted
                # A share whose captions were blocked got there first: its
                # card is waiting for exactly this summary.
                waiting = None if inserted else _pending_item(url)
                completed = waiting and _complete_pending(url, waiting["saved_at"], analysis, content)
                if completed:
                    return {"status": "saved", "title": completed["title"], "category": completed["category"]}
                if not inserted:
                    # Another save of the same link finished first (a double tap,
                    # a Retry during the sweep). Its own post-save steps describe
                    # the stored item; this call's summary must not overwrite them.
                    print(f"[skip] Saved meanwhile by another request: {log_id(url)}")
                    return _already_saved(url)
                _after_summary(item, content)
            return {"status": "saved", "title": item["title"], "category": item["category"]}
        except Exception as e:
            print(f"[error] Storage failed: {e}")
            return failed("storage", f"{type(e).__name__}: {str(e)[:200]}")
    finally:
        is_processing = False


# ---------------------------------------------------------------------------
# Pending cards (2026-12-26): a YouTube link whose captions YouTube blocks is
# saved at once and completed later, in place. The whole state is the card's
# "pending" field in knowledge.json ({note, tries, last_try_at, next_try_at}),
# so a restart loses nothing and a deleted card takes its schedule with it.
# next_try_at None: the tries are over; the card stays, with its Retry button.
# ---------------------------------------------------------------------------

def _pending_item(url):
    return next((i for i in _load_data()["items"] if i["url"] == url and i.get("pending")), None)


def _next_try(saved_at, now):
    """The first time of the schedule after now, or None when it is over.
    Counted from the save, so times missed while the server was off are not
    made up for."""
    times = (saved_at + timedelta(hours=h) for h in PENDING_TRY_HOURS)
    return next((t for t in times if t > now), None)


def _save_pending(url, title, channel, since=None):
    """Save what is certain: YouTube's own title and channel, and the link."""
    now = datetime.now(TZ)
    item = {"url": url, "title": title[:120], "channel": channel[:120], "summary": "", "action_points": [],
            "category": PENDING_CATEGORY, "tags": [], "state": "", "saved_at": now.isoformat(),
            "pending": {"note": NOTE_BLOCKED, "tries": 1, "last_try_at": now.isoformat(),
                        "next_try_at": _next_try(now, now).isoformat()}}
    try:
        inserted = _insert_item(item, since)
    except Exception as e:
        reason = f"{type(e).__name__}: {str(e)[:200]}"
        _record_failure(url, "storage", reason)
        print(f"[error] Storage failed: {e}")
        return {"status": "failed", "error_type": "storage", "reason": reason}
    try:
        _remove_failure(url)
        _write_html(build_html(_load_data()["items"]))
    except Exception as e:   # the card is stored, and that is what the answer says
        print(f"[pending] page not refreshed: {log_error(e)}")
    if not inserted:
        return _already_saved(url)
    print(f"[pending] saved, the captions are blocked: {log_id(url)}")
    return {"status": "saved", "pending": True, "title": item["title"], "category": item["category"],
            "message": "Saved. The summary will follow."}


def _change_pending(url, saved_at, change):
    """Run change(card) on the pending card of that same save and store it.
    None when it is gone: deleted, saved again or completed meanwhile."""
    with data_lock:
        data = _load_data()
        for item in data["items"]:
            if item["url"] == url and item.get("saved_at") == saved_at and item.get("pending"):
                change(item)
                _save_data(data)
                return item
    print(f"[pending] the card is gone, nothing written: {log_id(url)}")
    return None


def _complete_pending(url, saved_at, analysis, content):
    """Turn the pending card into a normal one: same card, same date saved."""
    def complete(item):
        youtube_title = item["title"]
        item.update(analysis)
        if analysis["title"] == url[:60]:   # the model gave no title
            item["title"] = youtube_title
        del item["pending"]
        item["summarized_at"] = datetime.now(TZ).isoformat()
    item = _change_pending(url, saved_at, complete)
    if item:
        _after_summary(item, content)
    return item


def _try_pending(url):
    """One try to complete a pending card."""
    card = _pending_item(url)
    if not card:
        return
    saved_at, before, now = card["saved_at"], card["pending"], datetime.now(TZ)
    # A tap on Retry after the last try is one try, not a new schedule.
    upcoming = _next_try(datetime.fromisoformat(saved_at), now) if before.get("next_try_at") else None

    def pend(at, note, **more):
        _change_pending(url, saved_at, lambda item: item["pending"].update(
            next_try_at=at.isoformat() if at else None, note=note, **more))
        print(f"[pending] {'next try ' + at.strftime('%Y-%m-%d %H:%M') if at else 'no more tries'}: {log_id(url)}")
    # Stored before the lookup, as if it brings nothing: a restart in the
    # middle must not repeat the try at once.
    still = before["note"] if upcoming or not before.get("next_try_at") else NOTE_NO_CAPTIONS
    pend(upcoming, still, tries=before.get("tries", 1) + 1, last_try_at=now.isoformat())
    _note_youtube_lookup()
    try:
        content = read_youtube(url)
    except NoCaptions as e:
        age = now - datetime.fromisoformat(saved_at)
        if e.may_come and upcoming and age <= timedelta(hours=NO_CAPTIONS_WAIT_HOURS):
            return pend(upcoming, NOTE_NO_CAPTIONS_YET)
        return pend(None, NOTE_NO_CAPTIONS)
    except Exception as e:
        print(f"[pending] not completed: {log_error(e)}")
        if isinstance(e, RetryLater) and upcoming and still != NOTE_BLOCKED:
            pend(upcoming, NOTE_BLOCKED)
        return
    if not content:
        return
    analysis, failure = _summarize(url, content)
    if not failure:
        _complete_pending(url, saved_at, analysis, content)
    elif failure[0] == "ai" and upcoming:
        # The captions are readable and only the model failed: do not wait a day.
        pend(min(upcoming, now + timedelta(hours=RETRY_INTERVAL_HOURS)), NOTE_NOT_SUMMARIZED)
    else:
        pend(None, NOTE_NO_SUMMARY)


_last_youtube_lookup = float("-inf")
_youtube_background = threading.Lock()   # held for a whole background try
_retrying = set()                        # links with a background try running or waiting
_retrying_lock = threading.Lock()


def _note_youtube_lookup():
    global _last_youtube_lookup
    _last_youtube_lookup = time.monotonic()


def _wait_youtube_turn():
    """Until a minute has passed since the last lookup, a new share's included."""
    while (wait := _last_youtube_lookup + YOUTUBE_SPACING_SECONDS - time.monotonic()) > 0:
        time.sleep(wait)


def retry_link(url, since=None):
    """Try a link again: the sweeps and the Retry buttons. YouTube links go one
    at a time, a minute apart, and a second tap on the same one is dropped. A
    new share does not come through here, so it never waits. A link the owner
    deleted after since (when it was picked; default now) is left alone."""
    since = since or datetime.now(TZ).isoformat()
    if _deleted_since(url, since):
        return
    if get_extractor(url)[0] is not fetch_youtube_content:
        process_url(url, since=since)
        return
    with _retrying_lock:
        if url in _retrying:
            return
        _retrying.add(url)
    try:
        with _youtube_background:
            _wait_youtube_turn()
            if _deleted_since(url, since):
                return   # during the wait
            if _pending_item(url):
                _remove_failure(url)   # a link has a card or a failure, not both
                _try_pending(url)
            else:
                process_url(url, since=since)
    finally:
        with _retrying_lock:
            _retrying.discard(url)


def pending_sweep():
    """Try the one pending card that has waited longest past its time."""
    now = datetime.now(TZ).isoformat()
    due = [(i["pending"]["next_try_at"], i["url"]) for i in _load_data()["items"]
           if i.get("pending") and (i["pending"].get("next_try_at") or "~") <= now]
    if due:
        retry_link(min(due)[1], since=now)


def pending_loop():
    while True:
        time.sleep(PENDING_TICK_SECONDS)
        try:
            pending_sweep()
        except Exception as e:
            at = traceback.extract_tb(e.__traceback__)[-1]
            print(f"[pending] Sweep error: {log_error(e)} in {at.name}, line {at.lineno}")


clients_lock = threading.Lock()


def _write_json_atomic(path, payload):
    _atomic_write_text(path, json.dumps(payload, indent=2))


def _load_clients():
    try:
        return json.loads(CLIENTS_FILE.read_text()) if CLIENTS_FILE.exists() else {}
    except Exception:
        return {}


def _touch_client(name):
    """Record an authenticated contact from `name` (an allowlisted X-Client
    value, else 'api'). Never raises."""
    name = name if name in KNOWN_CLIENTS else "api"
    now = datetime.now(TZ).isoformat()
    try:
        with clients_lock:
            clients = _load_clients()
            clients[name] = now
            _write_json_atomic(CLIENTS_FILE, clients)
    except Exception as e:
        print(f"[clients] write failed: {type(e).__name__}: {e}")


def heartbeat_loop():
    """Write heartbeat.json every HEARTBEAT_SECONDS. The file's own mtime is the
    liveness signal; the body carries what a watcher needs to name the process."""
    while True:
        try:
            _write_json_atomic(HEARTBEAT_FILE, {
                "at": datetime.now(TZ).isoformat(),
                "started_at": STARTED_AT, "version": SERVER_VERSION, "pid": os.getpid()})
        except Exception as e:
            print(f"[heartbeat] write failed: {type(e).__name__}: {e}")
        time.sleep(HEARTBEAT_SECONDS)


def health_snapshot():
    """The /health body: cheap, content-free, safe to poll every 15 minutes."""
    last_save = None
    try:
        for item in _load_data().get("items", []):
            ts = item.get("saved_at")
            if ts and (last_save is None or ts > last_save):
                last_save = ts
    except Exception:
        pass
    clients = _load_clients()
    last_contact = max(clients.values()) if clients else None
    try:
        failures = len(_load_failures().get("items", []))
    except Exception:
        failures = None
    try:
        brief_sent = json.loads(BRIEF_SENT_FILE.read_text()).get("at") if BRIEF_SENT_FILE.exists() else None
    except Exception:
        brief_sent = None
    return {"ok": True, "processing": is_processing, "version": SERVER_VERSION,
            "started_at": STARTED_AT, "last_save_at": last_save,
            "last_client_contact_at": last_contact, "clients": clients, "failures": failures,
            "last_brief_sent_at": brief_sent}


# ---------------------------------------------------------------------------
# Self-healing capture: auto-retry failures, reconcile the inbox
# ---------------------------------------------------------------------------

def _reconcile_inbox():
    """Queue inbox URLs that never became items or failures (dropped requests)."""
    try:
        inbox = json.loads(INBOX_FILE.read_text()) if INBOX_FILE.exists() else {"items": []}
    except Exception:
        return []
    saved = {i["url"] for i in _load_data()["items"]}
    failed = {f["url"] for f in _load_failures()["items"]}
    dismissed = _load_dismissed()
    cutoff = datetime.now(TZ) - timedelta(minutes=30)
    orphans = []
    for entry in inbox["items"]:
        if not entry.get("authed"):
            continue   # never auto-process what an unauthenticated peer posted
        raw = entry.get("url", "")
        url = normalize_url(raw)
        if not url or url in saved or url in failed or raw in saved or raw in failed:
            continue
        try:
            received = datetime.fromisoformat(entry.get("received_at", ""))
        except ValueError:
            continue
        gone = dismissed.get(url) or dismissed.get(raw)
        if gone:
            try:
                if received <= datetime.fromisoformat(gone):
                    continue   # the owner deleted it after this capture
            except ValueError:
                continue
        if received < cutoff and url not in orphans:
            orphans.append(url)
    return orphans[:10]


def retry_loop():
    """First sweep RETRY_FIRST_SWEEP_SECONDS after start, then every
    RETRY_INTERVAL_HOURS: retry fetch failures (max MAX_AUTO_RETRIES) and
    re-queue orphaned inbox URLs. Makes capture fire-and-forget. The short
    first delay matters because every deploy restarts the server: with a 6 h
    first sleep, a day with three deploys never swept at all (2026-09-04)."""
    delay = RETRY_FIRST_SWEEP_SECONDS
    while True:
        time.sleep(delay)
        delay = RETRY_INTERVAL_HOURS * 3600
        try:
            picked = datetime.now(TZ).isoformat()
            retryable = [
                f["url"] for f in _load_failures()["items"]
                if f.get("error_type") in ("fetch", "ai") and f.get("retry_count", 0) < MAX_AUTO_RETRIES
            ][:10]
            orphans = _reconcile_inbox()
            queue = retryable + [u for u in orphans if u not in retryable]
            print(f"[retry] Sweep: {len(retryable)} failure(s), {len(orphans)} inbox orphan(s)", flush=True)
            for url in queue:
                retry_link(url, since=picked)
                time.sleep(20)
        except Exception as e:
            at = traceback.extract_tb(e.__traceback__)[-1]
            print(f"[retry] Sweep error: {log_error(e)} in {at.name}, line {at.lineno}")


def build_html(items, failures=None):
    if failures is None:
        failures = _load_failures().get("items", [])
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Content Digest</title>
<link rel="manifest" href="/manifest.webmanifest">
<link rel="icon" href="/assets/favicon.svg" type="image/svg+xml">
<link rel="icon" href="/assets/favicon-32.png" sizes="32x32" type="image/png">
<link rel="apple-touch-icon" href="/assets/apple-touch-icon.png">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="Content Digest">
<meta name="theme-color" content="#1a1a2e">
<style>
  @import url('https://fonts.googleapis.com/css2?family=Montserrat:wght@400;500;600;700&display=swap');
  * {{ margin: 0; padding: 0; box-sizing: border-box; }}
  body {{ font-family: 'Montserrat', -apple-system, system-ui, sans-serif; max-width: 900px; margin: 0 auto; padding: 20px; background: #1a1a2e; color: #e0e0e0; }}
  h1 {{ color: #b17e51; margin-bottom: 4px; font-size: 24px; }}
  h1.brand {{ display: flex; align-items: center; gap: 12px; margin-bottom: 14px; }}
  h1.brand svg {{ height: 34px; width: auto; display: block; }}
  .subtitle {{ color: #888; font-size: 14px; margin-bottom: 20px; }}
  .filters {{ display: flex; gap: 8px; margin-bottom: 20px; flex-wrap: wrap; align-items: center; }}
  .filters button {{ background: #1e1e1e; border: 1px solid #333; color: #aaa; padding: 6px 14px; border-radius: 20px; cursor: pointer; font-size: 13px; }}
  .filters button.active {{ background: #ff9f1c; color: #000; border-color: #ff9f1c; font-weight: 600; }}
  select {{ background: #1e1e1e; border: 1px solid #333; color: #aaa; padding: 6px 10px; border-radius: 8px; font-size: 13px; }}
  .item {{ background: #1a1a1a; border: 1px solid #2a2a2a; border-radius: 12px; padding: 18px; margin-bottom: 14px; position: relative; }}
  .item h3 {{ font-size: 15px; margin-bottom: 6px; }}
  .item h3 a {{ color: #fff; text-decoration: none; }}
  .item h3 a:hover {{ color: #ff9f1c; }}
  .meta {{ font-size: 12px; color: #666; margin-bottom: 8px; }}
  .cat-tag {{ background: #2a2a2a; color: #ff9f1c; padding: 2px 8px; border-radius: 10px; font-size: 11px; margin-right: 8px; }}
  .summary {{ font-size: 13px; color: #bbb; line-height: 1.6; margin-bottom: 10px; }}
  .pending-note {{ font-size: 13px; color: #ff9f1c; line-height: 1.6; margin-bottom: 10px; }}
  .item button.retry-btn {{ background: #1e1e1e; border: 1px solid #ff9f1c; color: #ff9f1c; padding: 6px 14px; border-radius: 6px; cursor: pointer; font-size: 12px; font-family: 'Montserrat', sans-serif; }}
  .item button.retry-btn:hover {{ background: #ff9f1c; color: #000; }}
  .check-note {{ font-size: 11px; color: #b8860b; margin: -4px 0 10px 0; }}
  .tags {{ display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }}
  .tag {{ background: #222; color: #888; padding: 2px 8px; border-radius: 8px; font-size: 11px; }}
  .dismiss {{ position: absolute; top: 12px; right: 12px; background: none; border: none; color: #555; font-size: 18px; cursor: pointer; line-height: 1; }}
  .dismiss:hover {{ color: #ff4444; }}
  #empty-state {{ text-align: center; color: #555; margin-top: 60px; font-size: 15px; }}
  #count {{ color: #666; font-size: 13px; margin-left: 8px; }}
  .search-row {{ display: flex; gap: 8px; margin-bottom: 16px; align-items: center; flex-wrap: wrap; }}
  .search-wrap {{ position: relative; flex: 1; min-width: 180px; }}
  .search-wrap input {{ width: 100%; background: #1e1e1e; border: 1px solid #333; color: #e0e0e0; padding: 7px 14px 7px 34px; border-radius: 20px; font-size: 13px; outline: none; font-family: 'Montserrat', -apple-system, sans-serif; }}
  .search-wrap input:focus {{ border-color: #ff9f1c; }}
  .search-icon {{ position: absolute; left: 11px; top: 50%; transform: translateY(-50%); color: #666; font-size: 13px; pointer-events: none; }}
  .search-clear {{ background: none; border: none; color: #555; font-size: 18px; cursor: pointer; padding: 0 4px; }}
  .search-clear:hover {{ color: #ff4444; }}
  .search-toggle {{ display: flex; gap: 4px; }}
  .search-toggle button {{ background: #1e1e1e; border: 1px solid #333; color: #aaa; padding: 6px 12px; border-radius: 20px; cursor: pointer; font-size: 12px; font-family: 'Montserrat', sans-serif; }}
  .search-toggle button.s-active {{ background: #2a2a2a; color: #ff9f1c; border-color: #ff9f1c; font-weight: 600; }}
  .filters button.failed-btn {{ border-color: #c83232; color: #ff6b6b; }}
  .filters button.failed-btn.active {{ background: #c83232; color: #fff; border-color: #c83232; }}
  .failure-card {{ background: #2a1a1a; border-left: 4px solid #c83232; padding: 16px; border-radius: 8px; margin-bottom: 12px; }}
  .failure-card .url {{ color: #ff9f1c; word-break: break-all; font-size: 13px; margin-bottom: 8px; }}
  .failure-card .meta {{ color: #888; font-size: 12px; margin-bottom: 8px; }}
  .failure-card .reason {{ color: #ff6b6b; font-size: 12px; margin-bottom: 12px; background: #1a0e0e; padding: 8px; border-radius: 4px; font-family: monospace; word-break: break-word; }}
  .failure-card .actions {{ display: flex; gap: 8px; }}
  .failure-card button {{ background: #1e1e1e; border: 1px solid #444; color: #ccc; padding: 6px 14px; border-radius: 6px; cursor: pointer; font-size: 12px; font-family: 'Montserrat', sans-serif; }}
  .failure-card button.retry-btn {{ border-color: #ff9f1c; color: #ff9f1c; }}
  .failure-card button.retry-btn:hover {{ background: #ff9f1c; color: #000; }}
  .failure-card button.delete-btn:hover {{ background: #c83232; color: #fff; border-color: #c83232; }}
  .badge-fetch {{ background: #c83232; color: #fff; padding: 2px 8px; border-radius: 4px; font-size: 10px; text-transform: uppercase; }}
  .badge-ai {{ background: #c87a32; color: #fff; padding: 2px 8px; border-radius: 4px; font-size: 10px; text-transform: uppercase; }}
  .badge-storage {{ background: #6b32c8; color: #fff; padding: 2px 8px; border-radius: 4px; font-size: 10px; text-transform: uppercase; }}
  .badge-quality {{ background: #b8860b; color: #fff; padding: 2px 8px; border-radius: 4px; font-size: 10px; text-transform: uppercase; }}
  .ask-row {{ display: flex; gap: 8px; margin-bottom: 16px; }}
  .ask-row input {{ flex: 1; background: #1e1e1e; border: 1px solid #333; color: #e0e0e0; padding: 9px 14px; border-radius: 10px; font-size: 13px; outline: none; font-family: 'Montserrat', sans-serif; }}
  .ask-row input:focus {{ border-color: #b17e51; }}
  .ask-row button {{ background: #b17e51; border: none; color: #000; padding: 9px 18px; border-radius: 10px; cursor: pointer; font-size: 13px; font-weight: 600; font-family: 'Montserrat', sans-serif; }}
  .ask-row button:disabled {{ opacity: 0.5; cursor: wait; }}
  #ask-answer {{ display: none; background: #16213e; border: 1px solid #2a3a5e; border-radius: 12px; padding: 16px; margin-bottom: 18px; font-size: 13px; line-height: 1.7; color: #cbd5e1; white-space: pre-wrap; }}
  #ask-answer .ask-sources {{ margin-top: 10px; font-size: 12px; }}
  #ask-answer .ask-sources a {{ color: #ff9f1c; text-decoration: none; display: block; margin-top: 4px; }}
  #ask-answer .ask-close {{ float: right; background: none; border: none; color: #555; font-size: 16px; cursor: pointer; }}
</style>
</head>
<body>
<h1 class="brand">{LOGO_SVG if LOGO_SVG else 'Content Digest'} <span id="count"></span></h1>
<div class="ask-row">
  <input type="text" id="ask-input" placeholder="Ask your knowledge base... (e.g. what did I save about Kubernetes?)">
  <button id="ask-btn">Ask</button>
</div>
<div id="ask-answer"></div>
<div class="filters">
  <button class="active" data-cat="All">All</button>
  <button data-cat="Work">Work</button>
  <button data-cat="Learning">Learning</button>
  <button data-cat="News">News</button>
  <button data-cat="Ideas">Ideas</button>
  <button data-cat="Entertainment">Entertainment</button>
  <button data-cat="Tool">Tool</button>
  <button data-cat="Failed" class="failed-btn">Failed ({len(failures)})</button>
  <select id="sort-select">
    <option value="newest">Newest first</option>
    <option value="oldest">Oldest first</option>
    <option value="relevance">By relevance</option>
  </select>
</div>
<div class="search-row">
  <div class="search-wrap">
    <span class="search-icon">&#128269;</span>
    <input type="text" id="search-input" placeholder="Search articles...">
  </div>
  <button class="search-clear" id="search-clear" title="Clear">&times;</button>
  <div class="search-toggle">
    <button class="s-active" data-mode="all">All fields</button>
    <button data-mode="title">Title only</button>
  </div>
</div>
<div id="items-container"></div>
<div id="empty-state" style="display:none">No items saved yet. Add a URL to get started.</div>
<script>
var DATA = {_js(items)};
var FAILURES = {_js(failures)};
var currentFilter = "All";
var currentSort = "newest";
var currentSearch = "";
var searchMode = "all";
var searchDebounce;
function escapeHtml(s) {{
  return String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
}}
function safeHref(u) {{
  // Only http(s) may become a link; anything else (javascript:, data:) is inert.
  return /^https?:[/][/]/i.test(String(u)) ? escapeHtml(u) : "#";
}}
function formatDate(s) {{
  if (!s) return "";
  return s.substring(8,10) + "/" + s.substring(5,7) + "/" + s.substring(0,4) + " " + s.substring(11,13) + ":" + s.substring(14,16);
}}
function pendingNote(p) {{
  // A YouTube card still waiting for its captions, or one that never got them.
  var t = p.next_try_at;
  var next = t ? " Next try: " + t.substring(8,10) + "/" + t.substring(5,7) + " " + t.substring(11,16) + "." : "";
  return `<p class="pending-note">${{escapeHtml(p.note + next)}}</p>
      <button class="retry-btn" onclick="retryLink(this)">Retry</button>`;
}}
function render() {{
  var q = currentSearch.toLowerCase().trim();
  if (currentFilter === "Failed") {{
    var failContainer = document.getElementById("items-container");
    var failEmpty = document.getElementById("empty-state");
    document.getElementById("count").textContent = "(" + FAILURES.length + ")";
    if (FAILURES.length === 0) {{
      failContainer.innerHTML = "";
      failEmpty.textContent = "No failed URLs. Everything you have shared has been processed successfully.";
      failEmpty.style.display = "block";
      return;
    }}
    failEmpty.style.display = "none";
    var filtered = FAILURES.filter(f => {{
      if (!q) return true;
      return (f.url || "").toLowerCase().includes(q) ||
             (f.error_reason || "").toLowerCase().includes(q);
    }});
    if (filtered.length === 0) {{
      failContainer.innerHTML = "";
      failEmpty.textContent = "No failures match: " + q;
      failEmpty.style.display = "block";
      return;
    }}
    failContainer.innerHTML = filtered.map(f => {{
      var firstDate = formatDate(f.first_failed_at);
      var lastDate = formatDate(f.last_failed_at);
      var retryNote = (f.retry_count > 0) ? " | Retried " + f.retry_count + " time(s)" : "";
      var badgeClass = "badge-" + (f.error_type || "fetch");
      return `<div class="failure-card" data-url="${{escapeHtml(f.url)}}">
        <div class="meta"><span class="${{badgeClass}}">${{escapeHtml(f.error_type || "unknown")}}</span> &nbsp; First failed: ${{firstDate}}${{retryNote}}</div>
        <div class="url"><a href="${{safeHref(f.url)}}" target="_blank" rel="noopener" style="color:#ff9f1c;">${{escapeHtml(f.url)}}</a></div>
        <div class="reason">${{escapeHtml(f.error_reason || "No reason recorded")}}</div>
        <div class="actions">
          <button class="retry-btn" onclick="retryLink(this)">Retry</button>
          <button class="delete-btn" onclick="deleteFailure(this)">Delete</button>
        </div>
      </div>`;
    }}).join("");
    return;
  }}
  var items = DATA.filter(i => {{
    if (currentFilter !== "All" && i.category !== currentFilter) return false;
    if (!q) return true;
    if (searchMode === "title") return (i.title || "").toLowerCase().includes(q);
    return (i.title || "").toLowerCase().includes(q) ||
           (i.channel || "").toLowerCase().includes(q) ||
           (i.summary || "").toLowerCase().includes(q) ||
           (i.category || "").toLowerCase().includes(q) ||
           (i.action_points || []).join(" ").toLowerCase().includes(q) ||
           (i.tags || []).join(" ").toLowerCase().includes(q);
  }});
  if (currentSort === "newest") items = items.slice().sort((a,b) => new Date(b.saved_at) - new Date(a.saved_at));
  else if (currentSort === "oldest") items = items.slice().sort((a,b) => new Date(a.saved_at) - new Date(b.saved_at));
  else if (currentSort === "relevance") items = items.slice().sort((a,b) => (b.relevance||0) - (a.relevance||0));
  document.getElementById("count").textContent = "(" + items.length + ")";
  const container = document.getElementById("items-container");
  const empty = document.getElementById("empty-state");
  if (items.length === 0) {{
    container.innerHTML = "";
    empty.textContent = q ? "No articles match: " + q : "No items saved yet. Add a URL to get started.";
    empty.style.display = "block";
    return;
  }}
  empty.style.display = "none";
  container.innerHTML = items.map(item => {{
    const tags = (item.tags || []).map(t => `<span class="tag">${{escapeHtml(t)}}</span>`).join("");
    const date = formatDate(item.saved_at);
    return `<div class="item" data-url="${{escapeHtml(item.url)}}">
      <button class="dismiss" onclick="dismissItem(this)" title="Remove">&times;</button>
      <h3><a href="${{safeHref(item.url)}}" target="_blank" rel="noopener">${{escapeHtml(item.title)}}</a></h3>
      <div class="meta"><span class="cat-tag">${{escapeHtml(item.category)}}</span>${{(item.pending && item.channel) ? escapeHtml(item.channel) + " | " : ""}}${{date}}</div>
      ${{item.pending ? pendingNote(item.pending) : `<p class="summary">${{escapeHtml(item.summary)}}</p>`}}
      ${{(item.summary_checked && (item.summary_checked.missing || []).length) ? `<div class="check-note">Not found in the source text: ${{escapeHtml(item.summary_checked.missing.join(", "))}}</div>` : ""}}
      ${{(item.action_points && item.action_points.length) ? `<div class="action-points"><strong style="color:#ff9f1c;font-size:13px;">Action Pointers</strong><ul style="margin-top:6px;padding-left:18px;color:#ccc;font-size:13px;line-height:1.8">${{item.action_points.map(a => `<li>${{escapeHtml(a)}}</li>`).join("")}}</ul></div>` : ""}}
      <div class="tags">${{tags}}</div>
    </div>`;
  }}).join("");
}}
function askKB() {{
  var input = document.getElementById("ask-input");
  var btn = document.getElementById("ask-btn");
  var panel = document.getElementById("ask-answer");
  var q = input.value.trim();
  if (!q) return;
  btn.disabled = true;
  btn.textContent = "Thinking...";
  panel.style.display = "block";
  panel.textContent = "Searching your knowledge base...";
  fetch("/ask", {{
    method: "POST",
    headers: {{"Content-Type": "application/json"}},
    body: JSON.stringify({{question: q}})
  }}).then(r => r.json()).then(res => {{
    var src = (res.sources || []).map(s => `<a href="${{safeHref(s.url)}}" target="_blank" rel="noopener">&#8594; ${{escapeHtml(s.title)}}</a>`).join("");
    panel.innerHTML = `<button class="ask-close" onclick="this.parentElement.style.display='none'">&times;</button>` +
      escapeHtml(res.answer || "No answer.") +
      (src ? `<div class="ask-sources"><strong style="color:#ff9f1c;">Sources</strong>${{src}}</div>` : "");
  }}).catch(e => {{
    panel.textContent = "Ask failed: " + e;
  }}).finally(() => {{
    btn.disabled = false;
    btn.textContent = "Ask";
  }});
}}
function dismissItem(btn) {{
  const card = btn.closest(".item");
  const url = card.dataset.url;
  const idx = DATA.findIndex(i => i.url === url);
  if (idx !== -1) DATA.splice(idx, 1);
  card.remove();
  document.getElementById("count").textContent = "(" + DATA.length + ")";
  if (DATA.length === 0) document.getElementById("empty-state").style.display = "block";
  fetch("/delete", {{
    method: "POST",
    headers: {{"Content-Type": "application/json"}},
    body: JSON.stringify({{url: url}})
  }}).catch(e => console.warn("Delete sync failed:", e));
}}
function retryLink(btn) {{
  var card = btn.closest("[data-url]");
  var url = card.dataset.url;
  btn.textContent = "Retrying...";
  btn.disabled = true;
  fetch("/retry", {{
    method: "POST",
    headers: {{"Content-Type": "application/json"}},
    body: JSON.stringify({{url: url}})
  }}).then(() => {{
    setTimeout(() => {{ window.location.reload(); }}, 4000);
  }}).catch(e => {{
    btn.textContent = "Retry";
    btn.disabled = false;
    console.warn("Retry failed:", e);
  }});
}}
function deleteFailure(btn) {{
  var card = btn.closest(".failure-card");
  var url = card.dataset.url;
  var idx = FAILURES.findIndex(f => f.url === url);
  if (idx !== -1) FAILURES.splice(idx, 1);
  card.remove();
  var failBtn = document.querySelector(".filters button.failed-btn");
  if (failBtn) failBtn.textContent = "Failed (" + FAILURES.length + ")";
  if (currentFilter === "Failed") document.getElementById("count").textContent = "(" + FAILURES.length + ")";
  fetch("/failures/delete", {{
    method: "POST",
    headers: {{"Content-Type": "application/json"}},
    body: JSON.stringify({{url: url}})
  }}).catch(e => console.warn("Failure delete sync failed:", e));
}}
document.querySelectorAll(".filters button").forEach(btn => {{
  btn.addEventListener("click", () => {{
    document.querySelectorAll(".filters button").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    currentFilter = btn.dataset.cat;
    render();
  }});
}});
document.getElementById("sort-select").addEventListener("change", e => {{ currentSort = e.target.value; render(); }});
document.getElementById("ask-btn").addEventListener("click", askKB);
document.getElementById("ask-input").addEventListener("keydown", e => {{ if (e.key === "Enter") askKB(); }});
document.getElementById("search-input").addEventListener("input", e => {{
  clearTimeout(searchDebounce);
  searchDebounce = setTimeout(() => {{
    currentSearch = e.target.value;
    render();
  }}, 150);
}});
document.getElementById("search-clear").addEventListener("click", () => {{
  currentSearch = "";
  document.getElementById("search-input").value = "";
  render();
}});
document.querySelectorAll(".search-toggle button").forEach(btn => {{
  btn.addEventListener("click", () => {{
    document.querySelectorAll(".search-toggle button").forEach(b => b.classList.remove("s-active"));
    btn.classList.add("s-active");
    searchMode = btn.dataset.mode;
    render();
  }});
}});
render();
</script>
</body>
</html>"""


RETIRED_TRIAGE_HTML = """<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0"><title>Content Digest</title></head>
<body style="background:#1a1a2e;color:#e0e0e0;font-family:-apple-system,sans-serif;padding:40px;max-width:600px;margin:0 auto;">
<h2 style="color:#b17e51;">This link has been retired</h2>
<p>Content Digest no longer asks you to triage saved items one at a time, so this
link changes nothing. Everything you saved is in the knowledge base.</p>
<p style="color:#666;font-size:13px;">You can close this tab.</p>
</body></html>"""


LOCKED_HTML = """<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0"><title>Content Digest</title></head>
<body style="background:#1a1a2e;color:#e0e0e0;font-family:-apple-system,sans-serif;padding:40px;max-width:600px;margin:0 auto;">
<h2 style="color:#b17e51;">Locked</h2>
<p>This knowledge base requires a one-time unlock per device.</p>
<p style="color:#888;font-size:14px;">Paste the auth token from secrets.json. A session cookie
keeps this device signed in afterwards; the token itself is not stored.</p>
<!--notice-->
<!-- POST form to /view so installed PWAs (own cookie jar, no address bar) can
     unlock themselves without leaving the app, and the token never sits in a
     URL (history, synced history, Referer). Leak audit H3, 2026-10. -->
<form method="POST" action="/view" style="display:flex;gap:8px;margin-top:16px;">
  <input type="password" name="token" placeholder="Auth token" autocomplete="off"
         style="flex:1;background:#1e1e1e;border:1px solid #333;color:#e0e0e0;padding:10px 14px;border-radius:10px;font-size:14px;outline:none;">
  <button type="submit"
          style="background:#b17e51;border:none;color:#000;padding:10px 20px;border-radius:10px;font-size:14px;font-weight:600;cursor:pointer;">Unlock</button>
</form>
</body></html>"""

LOCKED_OLD_LINK_NOTICE = ('<p style="color:#e0a060;">This link has the token in it. Links like that no '
                          'longer sign you in. Please sign in below.</p>')
LOCKED_WRONG_TOKEN_NOTICE = '<p style="color:#e0a060;">That token was not accepted. Please try again.</p>'
# A cd_session cookie the server no longer accepts: the token changed since
# this browser signed in, or the extension holds an old token.
LOCKED_STALE_COOKIE_NOTICE = ('<p style="color:#e0a060;">This browser\'s sign-in is out of date (the token '
                              'has changed). Please sign in again. If you came from the Chrome extension, '
                              'update the token in its Settings too.</p>')


class Handler(BaseHTTPRequestHandler):
    # Seconds a socket read or write may wait. Without it a client that
    # declares a body and never sends it holds a thread forever (review of
    # the M4 fix, 2026-10). On a timeout the base class closes the
    # connection without a traceback.
    timeout = 30

    def _bearer_ok(self):
        auth = self.headers.get("Authorization", "")
        return bool(AUTH_TOKEN) and hmac.compare_digest(
            auth.encode(), f"Bearer {AUTH_TOKEN}".encode())

    def _session_cookies(self):
        """Every value the request carries for the session cookie."""
        values = []
        for part in self.headers.get("Cookie", "").split(";"):
            name, _, val = part.strip().partition("=")
            if name == COOKIE_NAME:
                values.append(val)
        return values

    def _cookie_ok(self):
        if not AUTH_TOKEN:
            return False
        expected = _session_cookie_value().encode()
        return any(val and hmac.compare_digest(val.encode(), expected) for val in self._session_cookies())

    def _authed(self):
        return self._bearer_ok() or self._cookie_ok()

    def _note_contact(self):
        """Call only after auth passed. Bearer callers name themselves with
        X-Client (allowlisted, else 'api'); cookie callers are the /view page."""
        if self._bearer_ok():
            _touch_client(self.headers.get("X-Client", "").strip().lower() or "api")
        else:
            _touch_client("view")

    def _same_origin(self):
        origin = self.headers.get("Origin", "")
        site = self.headers.get("Sec-Fetch-Site", "")
        if site and site not in ("same-origin", "none"):
            return False
        if origin:
            from urllib.parse import urlsplit
            if urlsplit(origin).netloc.lower() != (self.headers.get("Host", "") or "").lower():
                return False
        return True

    def _deny(self, code=401, msg="Unauthorized"):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"ok": False, "error": msg}).encode())

    def _locked(self, notice=""):
        self.send_response(401)
        self.send_header("Content-Type", "text/html")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(LOCKED_HTML.replace("<!--notice-->", notice).encode())

    def _sign_in(self, raw):
        """POST /view from the Locked form: a right token sets the session
        cookie and sends the browser to plain /view (303, so a reload does not
        post again). The token arrives in the body, never in a URL."""
        import urllib.parse as _up
        fields = _up.parse_qs(raw.decode("utf-8", errors="replace"))
        supplied = fields.get("token", [""])[0].strip()
        if not (AUTH_TOKEN and supplied
                and hmac.compare_digest(supplied.encode(), AUTH_TOKEN.encode())):
            self._locked(LOCKED_WRONG_TOKEN_NOTICE)
            return
        self.send_response(303)
        self.send_header("Location", "/view")
        self.send_header(
            "Set-Cookie",
            f"{COOKIE_NAME}={_session_cookie_value()}; Path=/; "
            f"Max-Age=31536000; HttpOnly; SameSite=Lax")
        self.end_headers()

    def do_GET(self):
        if not _trusted_source(self.client_address[0]):
            self._deny(403, "Forbidden source")
            return
        path, _, query = self.path.partition("?")
        if path == "/triage":
            # Act / Later / Archive links in briefs sent before decision 14.
            # Triage is retired: the link changes nothing and says so, in a
            # plain page rather than an error.
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(RETIRED_TRIAGE_HTML.encode())
            return
        if path == "/view":
            # A token in the query string never signs in (leak audit H3,
            # 2026-10): old /view?token= links get the sign-in form, and a
            # signed-in browser is sent to plain /view, so the token-bearing
            # URL is not refreshed in history.
            import urllib.parse as _up
            old_link = "token" in _up.parse_qs(query, keep_blank_values=True)
            if not self._cookie_ok():
                # Out of date only if the server has a token to check against.
                stale = bool(AUTH_TOKEN and self._session_cookies())
                self._locked(LOCKED_OLD_LINK_NOTICE if old_link
                             else LOCKED_STALE_COOKIE_NOTICE if stale else "")
                return
            if old_link:
                self.send_response(303)
                self.send_header("Location", "/view")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                return
            _touch_client("view")
            try:
                html = build_html(_load_data()["items"])
                _write_html(html)
            except Exception as e:
                print(f"[view] Rebuild failed ({e}), serving cached")
                html = HTML_FILE.read_text() if HTML_FILE.exists() else "<html><body style='background:#1a1a2e;color:#e0e0e0;font-family:sans-serif;padding:40px'>Content Digest is temporarily unavailable. Try again shortly.</body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(html.encode())
            return
        if path == "/health":
            # Without the token, only "the server answers" (leak audit M4,
            # 2026-10): device contact times, the last save and the start
            # time map the owner's day. With it, the full snapshot; a health
            # poll still never counts as client contact.
            body = health_snapshot() if self._authed() else {"ok": True, "version": SERVER_VERSION}
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")   # the full body is private
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())
            return
        if path == "/failures":
            if not self._authed():
                self._deny()
                return
            self._note_contact()
            failures = _load_failures()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(json.dumps(failures).encode())
            return
        if path == "/manifest.webmanifest":
            manifest = {
                "name": "Content Digest",
                "short_name": "Digest",
                "start_url": "/view",
                "scope": "/",
                "display": "standalone",
                "background_color": "#1a1a2e",
                "theme_color": "#1a1a2e",
                "icons": [
                    {"src": "/assets/icon-192.png", "sizes": "192x192", "type": "image/png"},
                    {"src": "/assets/icon-512.png", "sizes": "512x512", "type": "image/png"},
                    {"src": "/assets/icon-512-maskable.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
                ],
            }
            self.send_response(200)
            self.send_header("Content-Type", "application/manifest+json")
            self.end_headers()
            self.wfile.write(json.dumps(manifest).encode())
            return
        if path.startswith("/assets/"):
            asset_dir = (BASE_DIR / "design" / "web").resolve()
            target = (asset_dir / path[len("/assets/"):]).resolve()
            ctypes = {".png": "image/png", ".svg": "image/svg+xml", ".ico": "image/x-icon"}
            if target.parent == asset_dir and target.is_file() and target.suffix in ctypes:
                self.send_response(200)
                self.send_header("Content-Type", ctypes[target.suffix])
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers()
                self.wfile.write(target.read_bytes())
                return
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(404)
        self.end_headers()

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.end_headers()

    def do_POST(self):
        if not _trusted_source(self.client_address[0]):
            self._deny(403, "Forbidden source")
            return

        # A negative length made rfile.read() wait for the client to hang up,
        # before or without the token (leak audit M4, 2026-10). Check the
        # header before reading anything. A missing length is refused too;
        # without the token that is the plain 401 the daily capture-path
        # check expects from its empty POST /add.
        declared = self.headers.get("Content-Length")
        if declared is None:
            if self._authed():
                self._deny(411, "Content-Length required")
            else:
                self._deny()
            return
        if not re.fullmatch(r"[0-9]+", declared.strip()):
            self._deny(400, "Bad Content-Length")
            return
        # Read the body before the auth check (the auth check itself needs no
        # body, but the /view sign-in form carries the token in it).
        length = int(declared)
        if length > MAX_BODY_BYTES:
            self._deny(413, "Body too large")
            return
        raw = self.rfile.read(length) if length else b""
        # Route on the path alone: "/state?x=1" or "/state/" must not slip
        # past the retired list into the add path (review, 2026-10).
        route = self.path.split("?", 1)[0].rstrip("/") or "/"
        if route == "/view":
            self._sign_in(raw)   # the Locked form; never an ingest
            return
        try:
            body = json.loads(raw) if raw else {}
        except Exception:
            body = {}
        authed = self._authed()

        is_ingest = (route not in ("/delete", "/retry", "/failures/delete", "/ask")
                     and route not in RETIRED_POST_PATHS)

        # EVERY POST endpoint requires auth: bearer token (clients) or the
        # session cookie (the /view UI). Mutating endpoints were previously
        # exempt; that exemption was the core of issue #2.
        # Since 2026-11-25 (fleet security audit HFCD1, H4) the gate runs
        # BEFORE the inbox write: a peer without the token can no longer add
        # entries to inbox.json (any web page open on a tailnet device could
        # post one, and 500 of them pushed every real entry out of the capped
        # file). Trade-off, owner approved: a capture sent with a wrong or
        # stale token is refused with 401 and is not recorded.
        if not authed:
            self._deny()
            return

        # Cookie-authenticated requests come from the /view page and must be
        # same-origin; a bearer token is a deliberate machine credential and
        # is exempt. Origin/Sec-Fetch-Site are set by every modern browser.
        # This check also runs before the inbox write (independent review,
        # 2026-11-25): a page on another origin riding the owner's cookie
        # must not leave an entry the sweep would later fetch.
        if not self._bearer_ok() and not self._same_origin():
            self._deny(403, "Cross-origin request refused")
            return

        # Durable inbox capture: record every authenticated ingest link before
        # the fetch, so a fetch that fails or a dropped request is retried by
        # the inbox sweep (_reconcile_inbox).
        if is_ingest:
            _inbox_url = body.get("url", "").strip()
            if _inbox_url:
                _record_inbox(_inbox_url, authed=True)
        self._note_contact()

        if route in RETIRED_POST_PATHS:
            self.send_response(410)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"ok": False, "status": "retired"}).encode())
            return

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()

        if route == "/delete":
            url = body.get("url", "").strip()
            if url:
                _dismiss(url)   # first: a background try that starts now must see it
                with data_lock:
                    data = _load_data()
                    data["items"] = [i for i in data["items"] if i["url"] != url]
                    _save_data(data)
                _write_html(build_html(data["items"]))
            self.wfile.write(json.dumps({"ok": True}).encode())
            return

        if route == "/failures/delete":
            url = body.get("url", "").strip()
            if url:
                _dismiss(url)
                _remove_failure(url)
                _write_html(build_html(_load_data()["items"]))
            self.wfile.write(json.dumps({"ok": True}).encode())
            return

        if route == "/retry":
            url = body.get("url", "").strip()
            self.wfile.write(json.dumps({"ok": True}).encode())
            if url.startswith(("http://", "https://")):
                threading.Thread(target=retry_link, args=(url,), daemon=True).start()
            return

        if route == "/ask":
            question = str(body.get("question", "")).strip()[:500]
            if not question:
                self.wfile.write(json.dumps({"answer": "Ask a question about your saved items.", "sources": []}).encode())
                return
            result = answer_question(question)
            self.wfile.write(json.dumps(result).encode())
            return

        if route == "/add_sync":
            url = body.get("url", "").strip()
            if not url.startswith(("http://", "https://")):
                self.wfile.write(json.dumps({"status": "invalid", "reason": "Not a valid URL"}).encode())
                return
            result = process_url(url, content=body.get("content"))
            if result is None:
                result = {"status": "unknown"}
            self.wfile.write(json.dumps(result).encode())
            return

        url = body.get("url", "").strip()
        self.wfile.write(json.dumps({"ok": True}).encode())
        if url.startswith(("http://", "https://")):
            threading.Thread(target=process_url, args=(url,), kwargs={"content": body.get("content")}, daemon=True).start()

    def log_message(self, format, *args):
        pass

    def log_request(self, code="-", size="-"):
        """Content-free request log: method, path without query, status, and
        the X-Client header. Never the URL being saved, never a token, and "-"
        for a method or a path this server does not serve. Health
        polls and static assets are skipped so the log stays readable."""
        # The base class answers a request line it cannot parse before it sets
        # path, and an over-long header line before it sets headers.
        path = getattr(self, "path", "-").split("?", 1)[0]
        if path == "/health" or path.startswith("/assets/"):
            return
        if path not in LOGGED_PATHS:
            path = "-"
        method = self.command if hasattr(self, f"do_{self.command}") else "-"
        headers = getattr(self, "headers", None)
        client = headers.get("X-Client", "").strip().lower() if headers else ""
        client = client if client in KNOWN_CLIENTS else ("other" if client else "-")
        print(f"[req] {method} {path} {code} client={client}", flush=True)


if __name__ == "__main__":
    BASE_DIR.mkdir(exist_ok=True)
    _sweep_stray_temp_files()
    try:
        # One-time data migrations (backup first, marker in the data folder).
        # Imported here, not at the top, so even a broken module only logs a
        # line (the host's deploy check compiles migrations.py too since
        # 2026-10-30). A failure never stops capture from starting.
        import migrations
        migrations.run(BASE_DIR, now=datetime.now(TZ), log=lambda m: print(m, flush=True))
    except Exception as e:
        print(f"[migrate] skipped: {type(e).__name__}: {e}", flush=True)
    _self_heal_failures()
    threading.Thread(target=retry_loop, daemon=True).start()
    threading.Thread(target=pending_loop, daemon=True).start()
    threading.Thread(target=backfill_embeddings, daemon=True).start()
    threading.Thread(target=heartbeat_loop, daemon=True).start()
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 7778
    # ThreadingHTTPServer: a slow /ask or /add_sync must never block the
    # iPhone shortcut, the menu bar client, or the Chrome extension.
    addresses = _bind_addresses_from_config()
    servers = _bind_servers(addresses, port, Handler) if addresses else []
    if not servers:
        if addresses:
            print(f"[server] WARNING: none of {addresses} could be bound; falling back to 0.0.0.0 "
                  "so capture stays up (the source allowlist still applies)", flush=True)
        servers = [CaptureServer(("0.0.0.0", port), Handler)]
    bound = ", ".join(f"{s.server_address[0]}:{s.server_address[1]}" for s in servers)
    print(f"[server] Content Digest server v{SERVER_VERSION} starting on {bound}", flush=True)
    for extra in servers[1:]:
        threading.Thread(target=extra.serve_forever, daemon=True).start()
    servers[0].serve_forever()
