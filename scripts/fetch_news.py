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
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
KEEP_DAYS = float(os.environ.get("KEEP_DAYS", "7"))
MAX_ITEMS = 5000
SEARCHES = int(os.environ.get("SEARCHES", "10"))
GAP = float(os.environ.get("GAP", "2.5"))
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36 NyayDarpan/1.0"
NOW = time.time()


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


def prep(text):
    t = norm(text)
    return MASK.sub(" | ", t) if MASK else t


def classify(text):
    """(विषय, ट्रैकर) लौटाता है।"""
    t = prep(text)
    ks = [i for i, rx in TRACKERS if rx.search(t)]
    hit = {i for i, rx in MATCHERS if rx and rx.search(t)}
    if ks and TRACK_TOPIC:
        hit.add(TRACK_TOPIC)
    return [t["id"] for t in TOPICS if t["id"] in hit], ks


def classify_desc(text):
    """सार से वर्गीकरण — गलती से बचने के लिए एक ही विषय के कम से कम दो अलग शब्द ज़रूरी।"""
    t = prep(text)
    hit = {i for i, rx in MATCHERS if rx and len({m.group(0) for m in rx.finditer(t)}) >= 2}
    ks = [i for i, rx in TRACKERS if len(rx.findall(t)) >= 2]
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
        if topics:
            items.append(make_item(title, url, SOURCES[dom], dom, d["date"], topics, ks))
    return items


def run_searches(last):
    """सबसे पुरानी खोजें पहले, धीमी गति से। इंजन लगातार दो बार रोके तो इस बार उसे छोड़ देते हैं।"""
    todo = sorted(search_list(), key=lambda s: last.get(s["name"], 0))
    fails = {"gn": 0, "bing": 0}
    items, status = [], []
    for n, s in enumerate(todo):
        row = {"name": s["name"], "ok": True, "count": 0, "last": last.get(s["name"], 0)}
        if n >= SEARCHES:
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
        if not topics:
            continue
        dom = feed.get("domain") or host_of(d["link"])
        items.append(make_item(d["title"], d["link"], feed["name"], dom, d["date"], topics, ks, d["img"], typ, via))
    return items


def load_previous(name):
    """पिछली प्रकाशित फ़ाइल (URL), नहीं तो स्थानीय फ़ाइल।"""
    url = os.environ.get("PREV_URL", "").strip()
    if url:
        try:
            return json.loads(fetch(url.rsplit("/", 1)[0] + "/" + name, timeout=30, tries=3))
        except Exception as e:  # noqa: BLE001
            print(f"पिछली {name} URL से नहीं मिली: {e}")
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


def write_json(name, obj):
    os.makedirs(DATA, exist_ok=True)
    tmp = os.path.join(DATA, name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, os.path.join(DATA, name))


def main():
    prev = load_previous("news.json").get("items", [])
    last = {r["name"]: r.get("last", 0) for r in load_previous("status.json").get("sources", [])}
    print(f"पिछला डेटा: {len(prev)} ख़बरें")
    fresh, status = [], []
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(job_feed, f): f["name"] for f in CFG.get("feeds", [])}
        found = ex.submit(run_searches, last)
        for fut in cf.as_completed(futs):
            name = futs[fut]
            try:
                got = fut.result()
                fresh.extend(got)
                status.append({"name": name, "ok": True, "count": len(got), "last": int(NOW)})
            except Exception as e:  # noqa: BLE001
                status.append({"name": name, "ok": False, "count": 0, "last": last.get(name, 0), "error": short_error(e)})
        got, rows = found.result()
        fresh += got
        status += rows

    items = merge(prev, fresh)
    gen = datetime.now(timezone.utc).isoformat(timespec="seconds")
    write_json("news.json", {"generated": gen, "count": len(items), "items": items})
    status.sort(key=lambda s: (s["ok"], s["name"]))
    write_json("status.json", {"generated": gen, "sources": status})
    ok = sum(s["ok"] and not s.get("wait") for s in status)
    print(f"स्रोत सफल: {ok}/{len(status)} · नई प्राप्त: {len(fresh)} · कुल संग्रहित: {len(items)}")
    if ok == 0:
        sys.exit("कोई भी स्रोत उपलब्ध नहीं हुआ")


if __name__ == "__main__":
    main()
