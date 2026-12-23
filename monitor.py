"""Check official exam pages and send new links to Telegram."""
import datetime, hashlib, json, os, re, sys, time
import urllib.parse, urllib.request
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

def extract(html, base, keywords=None):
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
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html"})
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
            for msg in chunks(f"🔔 {name}", [f"• {t}\n{u}" for t, u in new.values()]):
                out(msg)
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
