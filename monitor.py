"""Check official exam pages and send new links to Telegram."""
import datetime, hashlib, io, json, os, re, sys, time
import urllib.parse, urllib.request
from xml.etree import ElementTree
from html.parser import HTMLParser

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCES = os.path.join(HERE, "sources.json")
STATE = os.path.join(HERE, "state.json")
UA = "Mozilla/5.0 (X11; Linux x86_64) ExamAlertBot/1.0"
BLOCKS = {"li", "tr", "p", "h1", "h2", "h3", "h4"}
VAGUE = re.compile(r"^\W*(click( here)?|here|view|download|read more|more|pdf|details|link|new)?\W*(\(?[\d.]+\s*[KM]B\)?)?\W*$", re.I)
ALERT_AFTER = 4  # failed runs in a row (about one day)

class Links(HTMLParser):
    """Collects (href, link text, text of the surrounding list item or row)."""
    def __init__(self):
        super().__init__()
        self.links, self.block, self.pending, self.cur, self.skip = [], [], [], None, 0
    def flush(self):
        context = " ".join(" ".join(self.block).split())
        self.links += [(h, t, context) for h, t in self.pending]
        self.block, self.pending = [], []
    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag in BLOCKS:
            self.flush()
        elif tag == "a":
            a = dict(attrs)
            self.cur = [a.get("href") or "", [a.get("title") or ""], []]
    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        elif tag == "a" and self.cur:
            href, title, parts = self.cur
            text = " ".join(" ".join(parts).split()) or title[0].strip()
            self.pending.append((href, text))
            self.cur = None
        elif tag in BLOCKS:
            self.flush()
    def handle_data(self, data):
        if self.skip:
            return
        self.block.append(data)
        if self.cur:
            self.cur[2].append(data)

def feed_items(xml, keywords=None):
    """Reads an RSS news feed."""
    items = {}
    for item in ElementTree.fromstring(xml.encode()).iter("item"):
        title = " ".join((item.findtext("title") or "").split())[:250]
        url = (item.findtext("link") or "").strip()
        if title and url and (not keywords or re.search(keywords, title, re.I)):
            items[hashlib.sha1(title.lower().encode()).hexdigest()[:16]] = (title, url)
    return items

def extract(html, base, keywords=None):
    if html.lstrip().startswith(("<?xml", "<rss")):
        return feed_items(html, keywords)
    p = Links()
    p.feed(html)
    p.close()
    p.flush()
    items = {}
    for href, text, context in p.links:
        href = href.strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        url = urllib.parse.urljoin(base, href)
        title = text
        if VAGUE.match(title) or len(title) < 12:
            title = context if len(context) > len(title) else title
        title = title[:250]
        if len(title) < 8:
            continue
        if keywords and not re.search(keywords, title + " " + urllib.parse.unquote(url), re.I):
            continue
        key = hashlib.sha1((url + "|" + title.lower()).encode()).hexdigest()[:16]
        items[key] = (title, url)
    return items

def fetch(url):
    url = urllib.parse.quote(url, safe=":/?&=%#+,;@()")
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/rss+xml"})
    for attempt in (1, 2):
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                raw = r.read(5_000_000)
                return raw.decode(r.headers.get_content_charset() or "utf-8", "replace"), r.geturl()
        except Exception:
            if attempt == 2:
                raise
            time.sleep(5)

def send(text):
    token, chat = os.environ["TELEGRAM_BOT_TOKEN"], os.environ["TELEGRAM_CHAT_ID"]
    api = os.environ.get("TELEGRAM_API", "https://api.telegram.org")
    data = urllib.parse.urlencode({"chat_id": chat, "text": text, "disable_web_page_preview": "true"}).encode()
    try:
        with urllib.request.urlopen(f"{api}/bot{token}/sendMessage", data, timeout=30) as r:
            r.read()
    except Exception as e:
        # Never print the URL: it contains the bot token.
        raise RuntimeError(f"Telegram send failed: {getattr(e, 'code', type(e).__name__)}") from None
    time.sleep(1)

MAX_FILE = 45_000_000  # Telegram bots can upload up to 50 MB
MAX_FILES = 10  # per site in one run

SUBJECT = re.compile(r"econom|\bIES\b|\bDEPR\b|अर्थशास्त्र", re.I)
DATES = re.compile(r"last date|closing date|deadline|date of (the )?(exam|examination|interview|test)|"
                   r"(exam|examination|interview) (date|will be held)|extended|admit card", re.I)

def read_pdf(data):
    """Short note on what the PDF says, using plain keyword matching."""
    try:
        import pypdf
        pages = pypdf.PdfReader(io.BytesIO(data)).pages
        text = "\n".join(p.extract_text() or "" for p in pages[:30])
    except Exception:
        return "⚠️ Could not read this file. Please open it."
    lines = [" ".join(x.split()) for x in text.splitlines() if x.strip()]
    if len(" ".join(lines)) < 50:
        return "⚠️ Scanned or image file, no text to check. Please open it."
    found = [x for x in lines if SUBJECT.search(x)]
    note = "✅ Mentions Economics" if found else "➖ No Economics mention found"
    if len(pages) > 30:
        note += " (first 30 pages checked)"
    dates = [x for x in lines if DATES.search(x)]
    for label, group in (("Economics", found), ("Dates", dates)):
        if group:
            note += f"\n\n{label}:\n" + "\n".join("• " + x[:150] for x in list(dict.fromkeys(group))[:3])
    return note

def send_pdf(title, url):
    """Download a PDF and upload it to Telegram. The link is already sent, so failure is only logged."""
    try:
        safe = urllib.parse.quote(url, safe=":/?&=%#+,;@()")
        with urllib.request.urlopen(urllib.request.Request(safe, headers={"User-Agent": UA}), timeout=60) as r:
            data = r.read(MAX_FILE + 1)
        if len(data) > MAX_FILE or not data.startswith(b"%PDF"):
            print(f"[skip file] not a PDF or too large: {url}")
            return
        name = urllib.parse.unquote(urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1])
        name = re.sub(r"[^\w.-]+", "_", name)[-80:] or "notice"
        if not name.lower().endswith(".pdf"):
            name += ".pdf"
        mark = "----examalert" + hashlib.sha1(data).hexdigest()
        body = b""
        for field, value in (("chat_id", os.environ["TELEGRAM_CHAT_ID"]), ("caption", (title[:200] + "\n\n" + read_pdf(data))[:1000])):
            body += f'--{mark}\r\nContent-Disposition: form-data; name="{field}"\r\n\r\n{value}\r\n'.encode()
        body += (f'--{mark}\r\nContent-Disposition: form-data; name="document"; filename="{name}"\r\n'
                 "Content-Type: application/pdf\r\n\r\n").encode() + data + f"\r\n--{mark}--\r\n".encode()
        api = os.environ.get("TELEGRAM_API", "https://api.telegram.org")
        req = urllib.request.Request(f"{api}/bot{os.environ['TELEGRAM_BOT_TOKEN']}/sendDocument", body,
                                     {"Content-Type": f"multipart/form-data; boundary={mark}"})
        with urllib.request.urlopen(req, timeout=120) as r:
            r.read()
        time.sleep(1)
    except Exception as e:
        # Only the type and code: an error message could contain the bot token.
        print(f"[skip file] {getattr(e, 'code', type(e).__name__)}: {url}")

def chunks(header, lines, limit=3800):
    msg = header
    for line in lines:
        if len(msg) + len(line) + 2 > limit:
            yield msg
            msg = header
        msg += "\n\n" + line
    yield msg

def save(state):
    with open(STATE, "w") as f:
        json.dump(state, f, indent=1, sort_keys=True)

def main(dry=False):
    with open(SOURCES) as f:
        sources = json.load(f)
    try:
        with open(STATE) as f:
            state = json.load(f)
    except FileNotFoundError:
        state = {}
    out = print if dry else send
    first_run = not state
    status = []
    for s in sources:
        name = s["name"]
        st = state.setdefault(name, {"seen": [], "fails": 0, "ready": False})
        try:
            html, final = fetch(s["url"])
            items = extract(html, final, s.get("keywords"))
            if not extract(html, final):
                raise ValueError("page has no readable links")
        except Exception as e:
            st["fails"] += 1
            reason = f"{type(e).__name__}: {e}"[:150]
            print(f"[fail] {name}: {reason}")
            status.append(f"❌ {name}: {reason}")
            if st["fails"] == ALERT_AFTER:
                out(f"⚠️ I have not been able to check {name} for {ALERT_AFTER} runs. Please check it yourself:\n{s['url']}\n{reason}")
            continue
        if st["fails"] >= ALERT_AFTER:
            out(f"✅ {name} is reachable again.")
        st["fails"] = 0
        new = {k: v for k, v in items.items() if k not in st["seen"]}
        print(f"[ok] {name}: {len(items)} matching, {len(new)} new")
        status.append(f"✅ {name}: {len(items)} items")
        if st["ready"] and new:
            lines = [f"• {t}\n{u}" for t, u in new.values()]
            if s.get("max") and len(lines) > s["max"]:
                lines = lines[:s["max"]] + [f"({len(lines) - s['max']} more not shown)"]
            for msg in chunks(f"🔔 {name}", lines):
                out(msg)
            pdfs = [(t, u) for t, u in new.values() if urllib.parse.urlsplit(u).path.lower().endswith(".pdf")]
            for t, u in pdfs[:MAX_FILES]:
                if dry:
                    print("would send file:", u)
                else:
                    send_pdf(t, u)
        # Reached only if sending worked, so a failed send is retried next run.
        st["seen"] = (st["seen"] + list(new))[-2000:]
        st["ready"] = True
        if not dry:
            save(state)
    today = datetime.date.today()
    last = state.get("_heartbeat")
    if first_run:
        for msg in chunks("🤖 Exam alert bot is running. From now on you get only new items.", status):
            out(msg)
        state["_heartbeat"] = today.isoformat()
    elif not last or (today - datetime.date.fromisoformat(last)).days >= 7:
        for msg in chunks("🗓 Weekly check-in", status):
            out(msg)
        state["_heartbeat"] = today.isoformat()
    if not dry:
        save(state)

if __name__ == "__main__":
    main(dry="--dry-run" in sys.argv)
