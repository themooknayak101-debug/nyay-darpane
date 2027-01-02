#!/usr/bin/env python3
"""
न्याय दर्पण — समाचार संग्राहक

index.html के <script id="nd-config"> ब्लॉक से विषय, कीवर्ड और स्रोत पढ़ता है,
प्रकाशकों के RSS फ़ीड + Google News (सीमित गति से, बारी-बारी; रोक लगे तो Bing News)
से ख़बरें लाता है, शीर्षक के शब्दों से वर्गीकृत करता है,
दोहराव हटाता है और data/news.json तथा data/status.json लिखता है।

केवल Python मानक लाइब्रेरी — कोई बाहरी निर्भरता नहीं (लंबे समय तक बिना रखरखाव चलने के लिए)।

उपयोग:  python scripts/fetch_news.py
पर्यावरण चर (वैकल्पिक):
  PREV_URL   पिछला news.json (जैसे GitHub Pages पर प्रकाशित) — इतिहास बनाए रखने के लिए
  KEEP_DAYS  कितने दिन की ख़बरें रखें (डिफ़ॉल्ट 7)
  SEARCHES   एक बार में कितनी खोजें चलें (डिफ़ॉल्ट 10; बाकी अगली बार)
"""
import base64
import concurrent.futures as cf
import html
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zlib
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime, parsedate_to_datetime
from xml.sax.saxutils import escape

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
KEEP_DAYS = float(os.environ.get("KEEP_DAYS", "7"))
MAX_ITEMS = 5000
SEARCHES = int(os.environ.get("SEARCHES", "10"))
GAP = float(os.environ.get("GAP", "2.5"))
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36 NyayDarpan/1.0"
NOW = time.time()
IST = timezone(timedelta(hours=5, minutes=30))


# ---------------------------------------------------------------- कॉन्फ़िग
def load_config():
    with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
        page = f.read()
    m = re.search(r'<script id="nd-config" type="application/json">(.*?)</script>', page, re.S)
    if not m:
        sys.exit("index.html में nd-config ब्लॉक नहीं मिला")
    return json.loads(m.group(1))


CFG = load_config()
TOPICS = CFG["topics"]
SOURCES = CFG["sources"]
SRC_KEYS = sorted(SOURCES, key=len, reverse=True)


# ---- मिलान (index.html के JS में हूबहू यही तर्क है; बदलें तो दोनों जगह बदलें)
DEV = "\u0900-\u0963\u0966-\u097f"
SEP = r"[\s\-\u2010-\u2015/]+"


def norm(s):
    """नुक्ता, चंद्रबिंदु, अदृश्य अक्षर और उद्धरण-चिह्न के भेद मिटाता है ताकि वर्तनी-भेद से मिलान न छूटे।"""
    s = unicodedata.normalize("NFD", s or "").lower()
    s = re.sub("[\u093c\u0300-\u036f\u200b-\u200f\ufeff]", "", s)
    return s.replace("\u0901", "\u0902").replace("\u2018", "'").replace("\u2019", "'").replace("\u00a0", " ")


def pattern(w):
    w = norm(w).strip()
    star = w.endswith("*")
    if star:
        w = w[:-1]
    deva = bool(re.search("[" + DEV + "]", w))
    last = w[-1:]
    tail = ""
    if deva and not star:
        if last == "ी":
            w, tail = w[:-1], "(?:ी|ि(?:यों|यां|यो))"
        elif last == "ा":
            w, tail = w[:-1], "(?:ा(?:ओं|एं)?|े|ों)"
        else:
            tail = "(?:ों|ो|ओं|एं|ें|यों|यां)?"
    body = SEP.join(re.escape(p) for p in re.split(r"[\s\-/]+", w))
    edge = "a-z0-9" + DEV
    return "(?<![" + edge + "])" + body + tail + ("" if star else "(?![" + edge + "])")


def compile_words(words):
    return re.compile("|".join(pattern(w) for w in words)) if words else None


MASK = compile_words(sorted(CFG.get("mask", []), key=len, reverse=True))
TRACKERS = [(t["id"], compile_words(t["hi"] + t["en"])) for t in CFG.get("trackers", [])]
MATCHERS = [(t["id"], compile_words(t["hi"] + t["en"])) for t in TOPICS if not t.get("trackers")]
TRACK_TOPIC = next((t["id"] for t in TOPICS if t.get("trackers")), None)


def alt(words):
    return "(?:" + "|".join(pattern(w) for w in words) + ")"


# नायक का नाम + जगह का शब्द (अंबेडकर चौक, बुद्ध सेतु) = जगह की ख़बर, नायक की नहीं
NAMES = [w for t in CFG.get("trackers", []) if t["g"] in ("महापुरुष व विचारक", "महिला नायिकाएँ") for w in t["hi"] + t["en"]]
PLACE = re.compile(alt(NAMES) + SEP + "(?:(?:जी|महाराज|इंटर|डिग्री|राजकीय|मेमोरियल|memorial|international|inter|degree)" + SEP + ")?" + alt(CFG["places"])) if CFG.get("places") else None
CONTEXT = compile_words(CFG.get("context", []))


def prep(text):
    t = norm(text)
    if MASK:
        t = MASK.sub(" | ", t)
    if PLACE and not (CONTEXT and CONTEXT.search(t)):
        t = PLACE.sub(" | ", t)
    return t


STATES = [(i, compile_words(w)) for i, _n, w in CFG.get("states", [])]


def states_of(title):
    """शीर्षक में आए राज्यों/ज़िलों से राज्य; यह सिर्फ़ यहीं तय होता है, डैशबोर्ड it.st पढ़ता है।"""
    t = norm(title).replace("\u093e\u0948", "\u094c")   # “नाैगांवा”: ौ की जगह ा+ै वाली ग़लत वर्तनी
    got = [i for i, rx in STATES if rx.search(t)]
    # UP/MP बड़े अक्षरों में: “up” (ऊपर) और MP (सांसद) से अलग पहचान
    caps = title == title.upper() and not is_deva(title)
    if "up" not in got and not caps and re.search(r"(?<![A-Za-z])UP(?= |:|$|-)", title):
        got.append("up")
    if "mp" not in got and re.search(r"^MP:|(?<![A-Za-z])MP (में|के|की|का|News|Govt|Police)", title):
        got.append("mp")
    return got


def classify(text):
    """(विषय, ट्रैकर) लौटाता है।"""
    t = prep(text)
    ks = [i for i, rx in TRACKERS if rx.search(t)]
    hit = {i for i, rx in MATCHERS if rx and rx.search(t)}
    if ks and TRACK_TOPIC:
        hit.add(TRACK_TOPIC)
    return [t["id"] for t in TOPICS if t["id"] in hit], ks


def classify_desc(text):
    """सार से वर्गीकरण — गलती से बचने के लिए एक ही विषय के कम से कम तीन अलग शब्द ज़रूरी।"""
    t = prep(text)
    hit = {i for i, rx in MATCHERS if rx and len({m.group(0) for m in rx.finditer(t)}) >= 3}
    ks = [i for i, rx in TRACKERS if len(rx.findall(t)) >= 3]
    if ks and TRACK_TOPIC:
        hit.add(TRACK_TOPIC)
    return [t["id"] for t in TOPICS if t["id"] in hit], ks


# ---------------------------------------------------------------- सहायक (index.html के JS जैसे ही)
def norm_title(t):
    return re.sub(r"[^a-z0-9ऀ-ॿ]+", " ", t.lower()).strip()[:90]


def fnv(s, seed):
    h = seed & 0xFFFFFFFF
    for ch in s:
        h ^= ord(ch)
        h = (h * 16777619) & 0xFFFFFFFF
    return format(h, "08x")


def id_of(title):
    n = norm_title(title)
    return fnv(n, 0x811C9DC5) + fnv(n, 0x811C9DC5 ^ 0x5BD1E995)


def host_of(url):
    try:
        h = urllib.parse.urlparse(url).hostname or ""
    except ValueError:
        return ""
    return re.sub(r"^(www|m|amp|hindi)\.", "", h.lower())


def credible(host):
    for d in SRC_KEYS:
        if host == d or host.endswith("." + d):
            return d
    return None


def is_deva(s):
    letters = re.sub(r"\s", "", s)
    return len(re.findall(r"[ऀ-ॿ]", s)) > len(letters) * 0.3


TAG_RE = re.compile(r"<[^>]+>")


def clean(s):
    return re.sub(r"\s+", " ", html.unescape(TAG_RE.sub(" ", s or ""))).strip()


def parse_date(s):
    s = (s or "").strip()
    if not s:
        return None
    try:
        d = parsedate_to_datetime(s)
    except (TypeError, ValueError, IndexError):
        try:
            d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.timestamp()


def fetch(url, timeout=25, tries=2):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/rss+xml, application/xml;q=0.9, */*;q=0.8"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001 — हर विफलता को स्थिति में दर्ज करते हैं
            last = e
            time.sleep(1.5 * (i + 1))
    raise last


# ---------------------------------------------------------------- फ़ीड पार्सिंग (RSS 2.0, Atom, RDF)
def local(tag):
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def parse_feed(raw):
    # कुछ फ़ीड में XML से पहले खाली जगह/BOM होता है
    raw = raw.lstrip(b"\xef\xbb\xbf \r\n\t")
    root = ET.fromstring(raw)
    out = []
    for el in root.iter():
        if local(el.tag) not in ("item", "entry"):
            continue
        d = {"title": "", "link": "", "date": None, "desc": "", "src_name": "", "src_url": "", "img": ""}
        for ch in el.iter():
            n = local(ch.tag)
            if ch is el:
                continue
            if n == "title" and not d["title"]:
                d["title"] = clean(ch.text)
            elif n == "link":
                href = ch.get("href")
                if href and (ch.get("rel") in (None, "alternate")) and not d["link"]:
                    d["link"] = href.strip()
                elif (ch.text or "").strip() and not d["link"]:
                    d["link"] = ch.text.strip()
            elif n in ("pubdate", "published", "updated", "date") and d["date"] is None:
                d["date"] = parse_date(ch.text)
            elif n in ("thumbnail", "content") and ch.get("url"):
                # media:thumbnail / media:content (चित्र)
                is_img = n == "thumbnail" or ch.get("medium") == "image" or (ch.get("type") or "").startswith("image") \
                    or re.search(r"\.(jpe?g|png|webp)(\?|$)", ch.get("url"), re.I)
                if is_img and not d["img"]:
                    d["img"] = ch.get("url")
            elif n in ("description", "summary", "encoded", "content") and not d["desc"]:
                d["desc"] = ch.text or ""
            elif n == "source":
                d["src_name"] = clean(ch.text)
                d["src_url"] = ch.get("url", "")
            elif n == "enclosure" and (ch.get("type") or "").startswith("image") and not d["img"]:
                d["img"] = ch.get("url", "")
        if not d["img"]:
            m = re.search(r'<img[^>]+src=["\'](https://[^"\']+)', d["desc"] or "")
            if m:
                d["img"] = html.unescape(m.group(1))
        if d["title"] and d["link"]:
            out.append(d)
    return out


# ---------------------------------------------------------------- स्रोत
def search_list():
    out = []
    for t in TOPICS:
        for lang in ("hi", "en"):
            qs = t["q_" + lang]
            qs = [qs] if isinstance(qs, str) else qs
            for n, q in enumerate(qs, 1):
                label = "हिंदी" if lang == "hi" else "अंग्रेज़ी"
                out.append({"name": f"खोज: {t['name']} ({label}{' ' + str(n) if len(qs) > 1 else ''})",
                            "q": q, "lang": lang, "when": t.get("when", "1d")})
    return out


def gnews_url(q, lang, when):
    hi = lang == "hi"
    return "https://news.google.com/rss/search?" + urllib.parse.urlencode(
        {"q": q + " when:" + when, "hl": "hi" if hi else "en-IN", "gl": "IN", "ceid": "IN:hi" if hi else "IN:en"}
    )


def bing_url(q, lang):
    return "https://www.bing.com/news/search?" + urllib.parse.urlencode(
        {"q": q, "format": "rss", "setmkt": "hi-IN" if lang == "hi" else "en-IN", "qft": 'sortbydate="1"'}
    )


DAYS = {}
for _md, _y, _t, _k in CFG.get("days", []):
    DAYS.setdefault(_k, []).append(tuple(int(x) for x in _md.split("-")))
EVENT = compile_words(["जयंती", "पुण्यतिथि", "श्रद्धांजलि", "पुष्पांजलि", "नमन", "संविधान दिवस", "गौरव दिवस", "भारत रत्न", "jayanti", "anniversary", "tribute*", "constitution day"])
PASSED = compile_words(CFG.get("stale", []))
# "<नायक> की पुण्यतिथि" — तारीख़ कैलेंडर की पुण्यतिथि से मिलनी चाहिए
DEATH = {}
for _md, _y, _t, _k in CFG.get("days", []):
    if "पुण्यतिथि" in _t or "शहादत" in _t:
        _w = next((t["hi"] for t in CFG["trackers"] if t["id"] == _k), None)
        if _w:
            DEATH[_k] = (tuple(int(x) for x in _md.split("-")), re.compile(alt(_w) + SEP + "(?:जी" + SEP + ")?की" + SEP + "पुण्यतिथि"))
UPCOMING = compile_words(["तैयारी", "मनाई जाएगी", "मनेगी", "आगामी"])


def near_day(ts, m, day, span=15):
    d = datetime.fromtimestamp(ts or NOW, timezone.utc)
    return any(abs((datetime(y, m, day, tzinfo=timezone.utc) - d).days) <= span for y in (d.year - 1, d.year, d.year + 1))


QUALITY = {"checked": 0, "off_topic": 0, "stale": 0, "bad_title": 0, "duplicate": 0}


def acceptable(title, dom, ks, ts):
    """टूटे शीर्षक और पुराने सरकारी बयान (जिनकी तिथि महीनों पहले बीत चुकी) रोकता है।"""
    if len(title) < 12 or title.count("+") >= 3 or " " not in title:
        QUALITY["bad_title"] += 1
        return False
    t = norm(title)
    old = bool(PASSED and PASSED.search(t))
    if not UPCOMING.search(t):
        for (m, day), rx in DEATH.values():
            old = old or bool(rx.search(t)) and not near_day(ts, m, day)
        if dom == "pib.gov.in" and EVENT.search(t):
            dated = [x for k in ks for x in DAYS.get(k, [])]
            old = old or bool(dated) and not any(near_day(ts, *x) for x in dated)
    if old:
        QUALITY["stale"] += 1
        return False
    return True


def make_item(title, url, src, dom, ts, topics, ks, img="", typ="article", via=""):
    ts = int(min(ts or NOW, NOW))
    it = {
        "id": id_of(title), "title": title, "url": url, "src": src, "dom": dom,
        "lang": "hi" if is_deva(title) else "en", "ts": ts, "topics": topics, "k": ks,
        "img": img if img.startswith("https://") else "", "type": typ,
    }
    if via:
        it["via"] = via
    return it


def search_items(raw, engine):
    """खोज-परिणाम तभी रखते हैं जब शीर्षक में सचमुच विषय का शब्द हो — खोज इंजन की असंबंधित ख़बरें हट जाती हैं।"""
    items = []
    for d in parse_feed(raw):
        url, title = d["link"], d["title"]
        if engine == "bing":
            url = urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("url", [url])[0]
            dom = credible(host_of(url))
        else:
            dom = credible(host_of(d["src_url"]))
            if d["src_name"] and title.endswith(" - " + d["src_name"]):
                title = title[: -(len(d["src_name"]) + 3)].strip()
        if not dom or not url.startswith(("http://", "https://")):
            continue
        topics, ks = classify(title)
        QUALITY["checked"] += 1
        if not topics:
            QUALITY["off_topic"] += 1
        elif acceptable(title, dom, ks, d["date"]):
            items.append(make_item(title, url, SOURCES[dom], dom, d["date"], topics, ks))
    return items


def run_searches(last, repair=()):
    """सबसे पुरानी खोजें पहले, धीमी गति से। इंजन लगातार दो बार रोके तो इस बार उसे छोड़ देते हैं।"""
    todo = sorted(search_list(), key=lambda s: last.get(s["name"], 0))
    # जिस प्रकाशक की सीधी फ़ीड बंद है, उसकी ख़बरें साइट-खोज से; हर बार ऐसी दो, सबसे पुरानी पहले
    fix = sorted(({"name": "साइट-खोज: " + f["name"], "q": "site:" + f["domain"] + " (Dalit OR caste OR tribal OR Ambedkar OR reservation OR दलित OR आदिवासी OR आरक्षण)",
                   "lang": "en", "when": "3d"} for f in repair if f.get("type") != "video"), key=lambda s: last.get(s["name"], 0))
    limit = SEARCHES + len(fix[:2])
    todo = fix[:2] + todo + fix[2:]
    fails = {"gn": 0, "bing": 0}
    items, status = [], []
    for n, s in enumerate(todo):
        row = {"name": s["name"], "ok": True, "count": 0, "last": last.get(s["name"], 0)}
        if n >= limit:
            row["wait"] = True
            status.append(row)
            continue
        err = None
        for engine, url in (("gn", gnews_url(s["q"], s["lang"], s["when"])), ("bing", bing_url(s["q"], s["lang"]))):
            if fails[engine] >= 2:
                continue
            time.sleep(GAP)
            try:
                got = search_items(fetch(url, tries=1), engine)
                fails[engine] = 0
                items += got
                row.update(count=len(got), last=int(NOW), via="Google" if engine == "gn" else "Bing")
                err = None
                break
            except Exception as e:  # noqa: BLE001
                fails[engine] += 1
                err = short_error(e)
        else:
            row.update(ok=False, error=err or "दोनों खोज इंजन अभी सीमित हैं; अगली बार फिर कोशिश होगी")
        status.append(row)
    return items, status


def short_error(e):
    if isinstance(e, urllib.error.HTTPError):
        return {429: "अनुरोध सीमा (429)", 503: "अस्थायी रोक (503)", 404: "फ़ीड नहीं मिली (404)", 403: "अनुमति नहीं (403)"}.get(e.code, f"HTTP {e.code}")
    if isinstance(e, ET.ParseError):
        return "प्रकाशक ने RSS की जगह दूसरा पेज भेजा"
    return type(e).__name__ + ": " + str(e)[:100]


def job_feed(feed):
    raw = fetch(feed["url"])
    items = []
    typ = feed.get("type", "article")
    for d in parse_feed(raw):
        if not d["link"].startswith(("http://", "https://")):
            continue
        via = ""
        topics, ks = classify(d["title"])
        if not topics:
            topics, ks = classify_desc(clean(d["desc"])[:600])
            via = "desc"
        QUALITY["checked"] += 1
        if not topics:
            QUALITY["off_topic"] += 1
            continue
        dom = feed.get("domain") or host_of(d["link"])
        if not acceptable(d["title"], dom, ks, d["date"]):
            continue
        items.append(make_item(d["title"], d["link"], feed["name"], dom, d["date"], topics, ks, d["img"], typ, via))
    return items


def load_previous(name):
    """पिछली प्रकाशित फ़ाइल (URL), नहीं तो स्थानीय फ़ाइल।"""
    url = os.environ.get("PREV_URL", "").strip()
    if url:
        try:
            return json.loads(fetch(url.rsplit("/", 1)[0] + "/" + name, timeout=30, tries=3))
        except urllib.error.HTTPError as e:
            if e.code != 404 and name in ("news.json", "history.json"):
                sys.exit(f"पिछला डेटा अभी नहीं मिला ({e.code}); 7 दिन का इतिहास बचाने के लिए यह अपडेट छोड़ा गया")
        except Exception as e:  # noqa: BLE001
            if name in ("news.json", "history.json"):
                sys.exit(f"पिछला डेटा अभी नहीं मिला ({e}); 7 दिन का इतिहास बचाने के लिए यह अपडेट छोड़ा गया")
    try:
        with open(os.path.join(DATA, name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def merge(prev, fresh):
    allowed = {t["id"] for t in TOPICS}
    out = {}
    for it in prev + fresh:
        if not it.get("title") or not it.get("url"):
            continue
        if it.get("via") == "desc":
            it["topics"] = [t for t in it.get("topics", []) if t in allowed]
        else:  # पुरानी ख़बरें भी हर बार मौजूदा नियमों से जाँची जाती हैं
            it["topics"], it["k"] = classify(it["title"])
        if not it["topics"]:
            continue
        it["st"] = states_of(it["title"])
        old = out.get(it["id"])
        if not old:
            out[it["id"]] = it
            continue
        old["topics"] = list(dict.fromkeys(old["topics"] + it["topics"]))
        old["k"] = list(dict.fromkeys(old.get("k", []) + it.get("k", [])))
        if not old.get("img") and it.get("img"):
            old["img"] = it["img"]
        if "news.google." in old["url"] and "news.google." not in it["url"]:
            old["url"], old["src"], old["dom"] = it["url"], it["src"], it["dom"]
        old["ts"] = min(old["ts"], it["ts"])
    cut = NOW - KEEP_DAYS * 86400
    items = sorted((i for i in out.values() if i["ts"] >= cut), key=lambda i: -i["ts"])
    return items[:MAX_ITEMS]


def collapse(items):
    """एक ही स्रोत की लगभग एक जैसे शीर्षक वाली ख़बरें (संशोधित/दोबारा प्रकाशित) — सबसे नई रखता है।"""
    out, seen = [], {}
    for it in items:  # नई से पुरानी
        w = frozenset(x for x in norm_title(it["title"]).split() if len(x) > 2)
        dup = False
        for o, ots in seen.get(it["dom"], []):
            if ots - it["ts"] < 172800 and len(w) >= 4 and len(w & o) / len(w | o) >= 0.8:
                dup = True
                break
        if dup:
            QUALITY["duplicate"] += 1
            continue
        seen.setdefault(it["dom"], []).append((w, it["ts"]))
        out.append(it)
    return out


def day_of(ts):
    return datetime.fromtimestamp(ts, IST).strftime("%Y-%m-%d")


FILL = frozenset("का की के को में से पर ने और है हैं था थी थे हो हुआ हुई हुए कर किया गया गई गए नहीं भी यह वह एक इस उस साथ बाद लिए the and for with from that this has have are was were after over into says said".split())


def stories(rows):
    """एक ही ख़बर के अलग-अलग शीर्षक साथ: डैशबोर्ड के clusters() जैसा, शीर्षक की आधी से ज़्यादा समानता पर एक ख़बर।"""
    groups, idx = [], {}
    for it in sorted(rows, key=lambda i: i["ts"]):
        w = frozenset(x for x in re.split("[^a-z0-9" + DEV + "]+", norm(it["title"])) if len(x) > 2 and x not in FILL)
        hit = {}
        for x in w:
            for g in idx.get(x, ()):
                hit[g] = hit.get(g, 0) + 1
        best = max(((n / len(w | groups[g][0]), g) for g, n in hit.items() if n >= 4), default=(0, 0))
        if best[0] >= .5:
            groups[best[1]][1].append(it)
            continue
        for x in w:
            idx.setdefault(x, []).append(len(groups))
        groups.append((w, [it]))
    return [g[1] for g in groups]


def top_stories(rows, most=5):
    """दिन की सबसे ज़्यादा छपी ख़बरें"""
    out = []
    for its in stories(rows):
        n = len({i["src"] for i in its})
        if n > 1:
            a = next((i for i in its if "news.google." not in i["url"]), its[0])
            out.append({"t": a["title"][:200], "u": a["url"], "s": a["src"], "n": n})
    return sorted(out, key=lambda g: -g["n"])[:most]


def record(items, had):
    """हर दिन की गिनती, हमेशा के लिए। ख़बरें 7 दिन बाद हटती हैं, इसलिए पिछले 6 दिन ही दोबारा गिने जाते हैं; पुराने दिन जस के तस।
    backup/history.json repo में हफ़्तेवार प्रति है, ताकि प्रकाशित फ़ाइल कभी खो जाए तो रिकॉर्ड बचा रहे।"""
    days = {}
    try:
        with open(os.path.join(ROOT, "backup", "history.json"), encoding="utf-8") as f:
            days.update(json.load(f).get("days", {}))
    except (OSError, ValueError):
        pass
    live = load_previous("history.json").get("days", {})
    if had and not live:
        sys.exit("रिकॉर्ड (history.json) अभी नहीं मिला; उसे बचाने के लिए यह अपडेट छोड़ा गया")
    days.update(live)
    first = day_of(NOW - (KEEP_DAYS - 1) * 86400)
    now, rows = {}, {}
    for it in items:
        d = day_of(it["ts"])
        if d < first:
            continue
        row = now.setdefault(d, {"n": 0, "t": {}, "s": {}, "k": {}})
        row["n"] += 1
        rows.setdefault(d, []).append(it)
        for key, vals in (("t", it["topics"]), ("s", it.get("st", [])), ("k", it.get("k", []))):
            for v in vals:
                row[key][v] = row[key].get(v, 0) + 1
    for d in now:
        now[d]["top"] = top_stories(rows[d])
    days.update(now)
    return dict(sorted(days.items()))


SITE = "https://" + "{}.github.io/{}/".format(*CFG["repo"].split("/"))


def write_feeds(items, gen):
    """RSS: सभी विषयों की data/feed.xml और हर विषय की data/feed-<id>.xml"""
    def one(name, title, rows):
        out = ['<?xml version="1.0" encoding="UTF-8"?>', '<rss version="2.0"><channel>', f"<title>{escape(title)}</title><link>{escape(SITE)}</link><language>hi</language>",
               "<description>सामाजिक न्याय की ख़बरें, शीर्षक और मूल लेख का लिंक</description>", f"<lastBuildDate>{format_datetime(gen)}</lastBuildDate>"]
        for it in rows[:60]:
            when = format_datetime(datetime.fromtimestamp(it["ts"], timezone.utc))
            out.append(f'<item><title>{escape(it["title"])}</title><link>{escape(it["url"])}</link><guid isPermaLink="false">{it["id"]}</guid><pubDate>{when}</pubDate>'
                       f'<description>{escape("स्रोत: " + it["src"])}</description></item>')
        out.append("</channel></rss>")
        text = re.sub("[\x00-\x08\x0b\x0c\x0e-\x1f]", "", "\n".join(out))
        with open(os.path.join(DATA, name), "w", encoding="utf-8") as f:
            f.write(text)
    one("feed.xml", "न्याय दर्पण", items)
    for t in TOPICS:
        one(f"feed-{t['id']}.xml", "न्याय दर्पण: " + t["name"], [i for i in items if t["id"] in i["topics"]])


def self_test():
    try:
        import test_classify
        return test_classify.score()
    except Exception as e:  # noqa: BLE001
        print(f"जाँच नहीं चल सकी: {e}")
        return None


def write_json(name, obj):
    os.makedirs(DATA, exist_ok=True)
    tmp = os.path.join(DATA, name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, os.path.join(DATA, name))


def coming_days(since):
    """रोज़ सुबह 8 बजे के बाद पहली बारी में: आज, कल और 7 दिन बाद की बहुजन तिथियाँ।"""
    now = datetime.fromtimestamp(NOW, IST)
    eight = now.replace(hour=8, minute=0, second=0, microsecond=0)
    if not since < eight.timestamp() <= NOW:
        return []
    out = []
    for gap, word in ((0, "आज"), (1, "कल"), (7, "7 दिन बाद")):
        d = now + timedelta(days=gap)
        out += [f"{word} ({d.day}/{d.month}): {row[2]}, {d.year - row[1]} साल" for row in CFG.get("days", []) if row[0] == d.strftime("%m-%d") and d.year > row[1]]
    return out


def digest_hours(since):
    """सुबह 9 और शाम 6 के बाद पहली बारी में: पिछले सार से अब तक के घंटे, नहीं तो 0।"""
    now = datetime.fromtimestamp(NOW, IST)
    for hour, span in ((9, 15), (18, 9)):
        if since < now.replace(hour=hour, minute=0, second=0, microsecond=0).timestamp() <= NOW:
            return span
    return 0


def pass_new(items, before):
    """इसी बार पहली बार दिखी ख़बरें अगले job (टेलीग्राम) के लिए। पिछला डेटा न हो तो कुछ नहीं, ताकि एक साथ सैकड़ों अलर्ट न जाएँ।
    n = कितने स्रोतों में; old/was = यही ख़बर पहले किस शीर्षक से और कितने स्रोतों में आ चुकी थी।"""
    path, prev = os.environ.get("GITHUB_OUTPUT"), before.get("items", [])
    if not path or not prev:
        return
    ids, titles, new = {i["id"] for i in prev}, {norm_title(i["title"]) for i in prev}, []
    known = lambda i: i["id"] in ids or norm_title(i["title"]) in titles  # noqa: E731
    for g in stories(items):
        fresh, had = [i for i in g if not known(i)], [i for i in g if known(i)]
        if not fresh or NOW - fresh[-1]["ts"] > 2 * 86400:
            continue
        a = next((i for i in fresh if "news.google." not in i["url"]), fresh[0])
        row = {"title": a["title"], "url": a["url"], "src": a["src"], "n": len({i["src"] for i in g})}
        if had:
            row.update(old=had[0]["title"], was=len({i["src"] for i in had}))
        new.append(row)
    try:
        since = datetime.fromisoformat(before["generated"]).timestamp()
        days, hours = coming_days(since), digest_hours(since)
    except (KeyError, ValueError):
        days, hours = [], 0
    new = new[:200]
    while new or days or hours:
        out = base64.b64encode(zlib.compress(json.dumps({"items": new, "days": days, "digest": hours}, ensure_ascii=False).encode(), 9)).decode()
        if len(out) < 100000:  # env की सीमा 128 KB
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"new={out}\n")
            return
        new = new[:len(new) * 3 // 4]


def main():
    before = load_previous("news.json")
    prev = before.get("items", [])
    last = {r["name"]: r.get("last", 0) for r in load_previous("status.json").get("sources", [])}
    print(f"पिछला डेटा: {len(prev)} ख़बरें")
    fresh, status = [], []
    broken = []
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(job_feed, f): f for f in CFG.get("feeds", [])}
        for fut in cf.as_completed(futs):
            f = futs[fut]
            try:
                got = fut.result()
                fresh.extend(got)
                status.append({"name": f["name"], "ok": True, "count": len(got), "last": int(NOW)})
            except Exception as e:  # noqa: BLE001
                broken.append(f)
                status.append({"name": f["name"], "ok": False, "count": 0, "last": last.get(f["name"], 0), "error": short_error(e)})
    got, rows = run_searches(last, broken)
    fresh += got
    status += rows

    items = collapse([i for i in merge(prev, fresh) if acceptable(i["title"], i["dom"], i.get("k", []), i["ts"])])
    gen = datetime.now(timezone.utc).isoformat(timespec="seconds")
    days = record(items, before.get("rec"))
    write_json("history.json", {"generated": gen, "days": days})
    write_json("news.json", {"generated": gen, "count": len(items), "rec": 1, "items": items})
    write_feeds(items, datetime.now(timezone.utc))
    pass_new(items, before)
    status.sort(key=lambda s: (s["ok"], s["name"]))
    write_json("status.json", {"generated": gen, "sources": status, "quality": {**dict(QUALITY), "tests": self_test()}})
    ok = sum(s["ok"] and not s.get("wait") for s in status)
    print(f"स्रोत सफल: {ok}/{len(status)} · नई प्राप्त: {len(fresh)} · कुल संग्रहित: {len(items)}")
    if ok == 0:
        sys.exit("कोई भी स्रोत उपलब्ध नहीं हुआ")


if __name__ == "__main__":
    main()
