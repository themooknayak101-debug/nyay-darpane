#!/usr/bin/env python3
"""
न्याय दर्पण — समाचार संग्राहक

index.html के <script id="nd-config"> ब्लॉक से विषय, कीवर्ड और स्रोत पढ़ता है,
Google News खोज + प्रकाशकों के RSS फ़ीड से ख़बरें लाता है, वर्गीकृत करता है,
दोहराव हटाता है और data/news.json तथा data/status.json लिखता है।

केवल Python मानक लाइब्रेरी — कोई बाहरी निर्भरता नहीं (लंबे समय तक बिना रखरखाव चलने के लिए)।

उपयोग:  python scripts/fetch_news.py
पर्यावरण चर (वैकल्पिक):
  PREV_URL   पिछला news.json (जैसे GitHub Pages पर प्रकाशित) — इतिहास बनाए रखने के लिए
  KEEP_DAYS  कितने दिन की ख़बरें रखें (डिफ़ॉल्ट 7)
"""
import concurrent.futures as cf
import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
KEEP_DAYS = float(os.environ.get("KEEP_DAYS", "7"))
MAX_ITEMS = 5000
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


def _en_pattern(w):
    if w.endswith("*"):
        return r"(?<![a-z])" + re.escape(w[:-1])
    return r"(?<![a-z])" + re.escape(w) + r"(?![a-z])"


MATCHERS = [
    (t["id"], re.compile("|".join(_en_pattern(w) for w in t["en"]), re.I) if t["en"] else None, t["hi"])
    for t in TOPICS
]


def classify(text):
    low = text.lower()
    return [tid for tid, rx, hi in MATCHERS if (rx and rx.search(low)) or any(h in text for h in hi)]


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
def gnews_url(q, lang):
    hi = lang == "hi"
    return "https://news.google.com/rss/search?" + urllib.parse.urlencode(
        {"q": q + " when:1d", "hl": "hi" if hi else "en-IN", "gl": "IN", "ceid": "IN:hi" if hi else "IN:en"}
    )


def make_item(title, url, src, dom, ts, topics, img="", typ="article"):
    ts = int(min(ts or NOW, NOW))
    return {
        "id": id_of(title), "title": title, "url": url, "src": src, "dom": dom,
        "lang": "hi" if is_deva(title) else "en", "ts": ts, "topics": topics,
        "img": img if img.startswith("https://") else "", "type": typ,
    }


def job_gnews(topic, lang):
    raw = fetch(gnews_url(topic["q_" + lang], lang))
    items = []
    for d in parse_feed(raw):
        dom = credible(host_of(d["src_url"]))
        if not dom:
            continue
        title = d["title"]
        if d["src_name"] and title.endswith(" - " + d["src_name"]):
            title = title[: -(len(d["src_name"]) + 3)].strip()
        topics = list(dict.fromkeys([topic["id"]] + classify(title)))
        items.append(make_item(title, d["link"], SOURCES[dom], dom, d["date"], topics))
    return items


def job_feed(feed):
    raw = fetch(feed["url"])
    items = []
    typ = feed.get("type", "article")
    for d in parse_feed(raw):
        topics = classify(d["title"] + " " + clean(d["desc"])[:400])
        if not topics:
            continue
        dom = feed.get("domain") or host_of(d["link"])
        items.append(make_item(d["title"], d["link"], feed["name"], dom, d["date"], topics, d["img"], typ))
    return items


def load_previous():
    prev = []
    path = os.path.join(DATA, "news.json")
    url = os.environ.get("PREV_URL", "").strip()
    if url:
        try:
            prev = json.loads(fetch(url, timeout=20, tries=2)).get("items", [])
            print(f"पिछला डेटा (URL): {len(prev)} ख़बरें")
        except Exception as e:  # noqa: BLE001
            print(f"पिछला डेटा URL से नहीं मिला: {e}")
    if not prev and os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                prev = json.load(f).get("items", [])
            print(f"पिछला डेटा (फ़ाइल): {len(prev)} ख़बरें")
        except Exception as e:  # noqa: BLE001
            print(f"पिछली फ़ाइल पढ़ी नहीं जा सकी: {e}")
    return prev


def merge(prev, fresh):
    allowed = {t["id"] for t in TOPICS}
    out = {}
    for it in prev + fresh:
        if not it.get("title") or not it.get("url"):
            continue
        it["topics"] = [t for t in it.get("topics", []) if t in allowed]
        if not it["topics"]:
            continue
        old = out.get(it["id"])
        if not old:
            out[it["id"]] = it
            continue
        old["topics"] = list(dict.fromkeys(old["topics"] + it["topics"]))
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
    jobs = []
    for t in TOPICS:
        for lang in ("hi", "en"):
            jobs.append((f"Google News: {t['name']} ({'हिंदी' if lang == 'hi' else 'अंग्रेज़ी'})", job_gnews, (t, lang)))
    for f in CFG.get("feeds", []):
        jobs.append((f["name"], job_feed, (f,)))

    fresh, status = [], []
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(fn, *args): name for name, fn, args in jobs}
        for fut in cf.as_completed(futs):
            name = futs[fut]
            try:
                got = fut.result()
                fresh.extend(got)
                status.append({"name": name, "ok": True, "count": len(got)})
            except Exception as e:  # noqa: BLE001
                status.append({"name": name, "ok": False, "count": 0, "error": type(e).__name__ + ": " + str(e)[:120]})

    items = merge(load_previous(), fresh)
    gen = datetime.now(timezone.utc).isoformat(timespec="seconds")
    write_json("news.json", {"generated": gen, "count": len(items), "items": items})
    status.sort(key=lambda s: (s["ok"], s["name"]))
    write_json("status.json", {"generated": gen, "sources": status})
    ok = sum(s["ok"] for s in status)
    print(f"स्रोत सफल: {ok}/{len(status)} · नई प्राप्त: {len(fresh)} · कुल संग्रहित: {len(items)}")
    if ok == 0:
        sys.exit("कोई भी स्रोत उपलब्ध नहीं हुआ")


if __name__ == "__main__":
    main()
