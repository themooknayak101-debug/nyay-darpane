#!/usr/bin/env python3
"""अपने शब्दों वाली नई ख़बरें टेलीग्राम पर (मुफ़्त bot; कोई लाइब्रेरी नहीं)।

ज़रूरी secrets (Settings → Secrets and variables → Actions), कोड या चैट में कभी न लिखें:
  TELEGRAM_TOKEN  @BotFather से मिला token
  TELEGRAM_CHAT   आपका चैट नंबर ("टेलीग्राम जाँच" workflow इसे bot से आपको भेज देता है)
  TELEGRAM_WORDS  (वैकल्पिक) निजी शब्द, एक लाइन में एक नियम: "उन्नाव" या "रामपुरवा, अनिल" (कॉमा वाले में कम से कम दो शब्द मिलने चाहिए)

मुख्य सूची repo की telegram-words.txt में है; लिखने का तरीक़ा उसी फ़ाइल में।

repo सार्वजनिक है, इसलिए log में शब्द, चैट नंबर या token कभी नहीं छापे जाते।
"""
import base64
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import zlib
from datetime import datetime

from fetch_news import CFG, IST, ROOT, SITE, compile_words, fetch, norm, stories

TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
CHAT = os.environ.get("TELEGRAM_CHAT", "").strip()
WORDS = os.environ.get("TELEGRAM_WORDS", "")
PER, MOST = 10, 30   # एक संदेश में, और एक बारी में ज़्यादा से ज़्यादा
BIG = 3              # इतने स्रोतों में छपी ख़बर सूची के बाहर हो तब भी आती है
SHOW = 8             # सार में हर शीर्षक की इतनी ख़बरें
MINE, WIDE = "📌 आपके शब्द", "🔥 कई अख़बारों में"


class TgError(Exception):
    pass


def call(method, **data):
    """त्रुटि में सिर्फ़ टेलीग्राम का कारण; पता (जिसमें token है) कभी नहीं।"""
    req = urllib.request.Request(f"https://api.telegram.org/bot{TOKEN}/{method}", json.dumps(data).encode(), {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return json.load(r)["result"]
    except urllib.error.HTTPError as e:
        why = {401: "token ग़लत है", 404: "token ग़लत है", 400: "चैट नंबर ग़लत है, या संदेश में गड़बड़ी", 403: "bot को चैट की अनुमति नहीं; उसे खोलकर Start दबाएँ", 429: "टेलीग्राम ने थोड़ी देर रुकने को कहा"}
        raise TgError(f"{e.code}: {why.get(e.code, 'टेलीग्राम की त्रुटि')}") from None
    except Exception as e:  # noqa: BLE001
        raise TgError("टेलीग्राम तक नहीं पहुँचा: " + type(e).__name__) from None


def synonym(w):
    """नायक/आंदोलन का कोई एक नाम लिखें तो उसकी हिंदी-अंग्रेज़ी सारी वर्तनियाँ चलती हैं (डैशबोर्ड जैसा)।"""
    n = norm(w).strip()
    for g in [t["hi"] + t["en"] for t in CFG.get("trackers", [])] + CFG.get("synonyms", []):
        plain = [x for x in g if not x.endswith("*")]
        if any(norm(x) == n for x in plain):
            return compile_words(plain)
    return compile_words([w])


def rules(text):
    """निजी शब्द (secret) → [(शीर्षक, [regex], कम से कम कितने, वर्जित)]"""
    out = []
    for line in text.splitlines():
        ws = [re.sub(r'[*"|]', "", w).strip() for w in re.split("[,،]", line)]
        ws = list(dict.fromkeys(w for w in ws if len(norm(w).strip()) > 1))[:8]
        if ws:
            out.append((MINE, [synonym(w) for w in ws], min(2, len(ws)), None))
    return out[:60]


def listed(text):
    """telegram-words.txt → वही रूप; ग़लत लाइन पर साफ़ त्रुटि, ताकि नियम चुपचाप बेकार न हो।"""
    groups, out, head = {}, [], "अलर्ट"

    def words(part, n):
        ws = []
        for w in (x.strip() for x in part.split("|")):
            if w.startswith("@"):
                if w not in groups:
                    sys.exit(f"telegram-words.txt लाइन {n}: {w} नाम का समूह ऊपर नहीं लिखा")
                ws += groups[w]
            elif w:
                ws.append(w)
        if not ws:
            sys.exit(f"telegram-words.txt लाइन {n}: ख़ाली समूह")
        return list(dict.fromkeys(ws))

    for n, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            head = line[1:-1].strip()
        elif line.startswith("@") and "=" in line:
            name, part = line.split("=", 1)
            groups[name.strip()] = words(part, n)
        else:
            yes, _, no = line.partition("!")
            rx = [compile_words(words(p, n)) for p in yes.split(" + ")]
            out.append((head, rx, len(rx), compile_words(words(no, n)) if no.strip() else None))
    return out


def all_rules():
    with open(os.path.join(ROOT, "telegram-words.txt"), encoding="utf-8") as f:
        return rules(WORDS) + listed(f.read())


def match(R, title):
    """पहले मिले नियम का (क्रम, शीर्षक), नहीं तो None"""
    t = norm(title)
    for i, (name, rx, need, no) in enumerate(R):
        if sum(bool(r.search(t)) for r in rx) >= need and not (no and no.search(t)):
            return i, name
    return None


def message(rows, more=0, link=True):
    """rows: (नियम, ख़बर)"""
    by = {}
    for name, it in rows:
        by.setdefault(name, []).append(it)
    out = []
    for name, its in by.items():
        out.append(f"<b>{html.escape(name)}</b>")
        out += [f'• <a href="{html.escape(i["url"])}">{html.escape(i["title"][:220])}</a> ({html.escape(i["src"])}{", " + str(i["n"]) + " स्रोत" if i.get("n", 1) > 1 else ""})' for i in its]
        out.append("")
    if not link:
        return "\n".join(out)
    out.append((f"और {more} ख़बरें: " if more else "") + f'<a href="{html.escape(SITE)}">न्याय दर्पण खोलें</a>')
    return "\n".join(out)


def send(text):
    quiet = not 6 <= datetime.now(IST).hour < 23   # रात में बिना आवाज़
    call("sendMessage", chat_id=CHAT, text=text, parse_mode="HTML", link_preview_options={"is_disabled": True}, disable_notification=quiet)


def pick(R, new):
    """नई ख़बरों में से तुरंत भेजने लायक, सूची के क्रम में। ~ वाले नियम सार में जाते हैं, पर कई स्रोतों में छपें तो तुरंत।"""
    def now(title):
        m = match(R, title)
        return m if m and not m[1].startswith("~") else None
    hits = []
    for it in new:
        m = now(it["title"])
        if it.get("old"):   # यही ख़बर दूसरे स्रोत से पहले आ चुकी है
            seen = now(it["old"]) or it["was"] >= BIG
            m = None if seen else m or ((len(R), WIDE) if it["n"] >= BIG else None)
        elif not m and it["n"] >= BIG:
            m = (len(R), WIDE)
        if m:
            hits.append((*m, it))
    return [(name, it) for _i, name, it in sorted(hits, key=lambda h: (h[0], -h[2]["n"]))]


def alert():
    """हर अपडेट के बाद: NEW में इसी बार पहली बार आई ख़बरें और आने वाली तिथियाँ (fetch_news.py से)।"""
    raw = os.environ.get("NEW")
    data = json.loads(zlib.decompress(base64.b64decode(raw))) if raw else {}
    new, days, hours = data.get("items", []), data.get("days", []), data.get("digest", 0)
    hits = pick(all_rules(), new)
    print(f"नई {len(new)} में से {len(hits)} भेजनी हैं; तिथियाँ {len(days)}")
    if days:
        send("<b>📅 ग्राफ़िक की तैयारी</b>\n" + "\n".join(f"• {html.escape(d)}" for d in days))
    rows = hits[:MOST]
    for i in range(0, len(rows), PER):
        if i:
            time.sleep(1.2)
        send(message(rows[i:i + PER], len(hits) - MOST if i + PER >= len(rows) and len(hits) > MOST else 0))
    if hours:
        digest(all_rules(), hours)


def digest(R, hours):
    """सुबह-शाम का सार: ~ वाले नियमों की पिछले कुछ घंटों की ख़बरें, हर शीर्षक में सबसे ज़्यादा छपी पहले।"""
    data = json.loads(fetch(SITE + "data/news.json", timeout=30, tries=3))["items"]
    by, order = {}, []
    for g in stories([i for i in data if i["ts"] >= time.time() - hours * 3600]):
        a = next((i for i in g if "news.google." not in i["url"]), g[0])
        n, m = len({i["src"] for i in g}), match(R, a["title"])
        if m and m[1].startswith("~") and n < BIG:
            by.setdefault(m[1][1:].strip(), []).append({**a, "n": n})
    for name, *_x in R:
        k = name[1:].strip()
        if name.startswith("~") and k in by and k not in order:
            order.append(k)
    parts = []
    for k in order:
        L = sorted(by[k], key=lambda i: (-i["n"], -i["ts"]))
        parts.append(message([(k + (f" ({len(L)} में से {SHOW})" if len(L) > SHOW else ""), i) for i in L[:SHOW]], link=False))
    print(f"सार: {sum(map(len, by.values()))} ख़बरें")
    if not parts:
        return
    out = [f"<b>🗞️ पिछले {hours} घंटे का सार</b>\n"]
    for p in parts:
        if len(re.sub("<[^>]+>", "", out[-1])) + len(re.sub("<[^>]+>", "", p)) > 3600 or out[-1].count("<a ") + p.count("<a ") > 30:
            out.append("")
        out[-1] += "\n" + p
    for t in out:
        time.sleep(1.2)
        send(t.strip())


def count():
    """सूची की परख: पिछले 7 दिन की असली ख़बरों पर हर नियम की गिनती। कुछ भेजता नहीं; निजी शब्द नहीं पढ़ता।"""
    with open(os.path.join(ROOT, "telegram-words.txt"), encoding="utf-8") as f:
        text = f.read()
    R = listed(text)
    lines = [x.strip() for x in text.splitlines() if x.strip() and x.strip()[0] not in "#[" and not (x.strip()[0] == "@" and "=" in x)]
    items = json.loads(fetch(SITE + "data/news.json", timeout=30, tries=3))["items"]
    got, rest = {}, []
    for s in stories(items):
        m = match(R, s[0]["title"])
        (got.setdefault(m[0], []) if m else rest).append(s)
    days = max(1, (max(i["ts"] for i in items) - min(i["ts"] for i in items)) / 86400)
    n = sum(map(len, got.values()))
    q = sum(len(v) for i, v in got.items() if not R[i][0].startswith("~"))
    print(f"{len(items)} ख़बरें, {n + len(rest)} अलग-अलग मामले, {days:.1f} दिन। रोज़ औसतन: तुरंत {q / days:.0f}, सार में {(n - q) / days:.0f}, बाहर {len(rest) / days:.0f}")
    for i, (name, *_x) in enumerate(R):
        print(f"\n{len(got.get(i, [])):4}  {name} | {lines[i][:70]}")
        for s in got.get(i, [])[:6]:
            print("        ·", s[0]["title"][:130])
    print(f"\n==== सूची के बाहर {len(rest)} ====")
    for s in sorted(rest, key=lambda s: -len({i['src'] for i in s}))[:170]:
        print(len({i["src"] for i in s}), s[0]["title"][:130])


def check():
    """हाथ से चलने वाली जाँच: चैट नंबर बताना या नमूना भेजना।"""
    if not TOKEN:
        sys.exit("TELEGRAM_TOKEN नाम का secret नहीं मिला")
    if not CHAT:
        ids = {u["message"]["chat"]["id"] for u in call("getUpdates", timeout=0) if u.get("message", {}).get("chat", {}).get("type") == "private"}
        if not ids:
            sys.exit("bot को अभी किसी ने संदेश नहीं भेजा: टेलीग्राम में अपना bot खोलकर Start दबाएँ, फिर यह दोबारा चलाएँ")
        for i in ids:
            call("sendMessage", chat_id=i, text=f"आपका चैट नंबर: {i}\nइसे GitHub में TELEGRAM_CHAT नाम के secret में डालें।")
        print("चैट नंबर टेलीग्राम पर भेज दिया गया")
        return
    R = all_rules()
    items = json.loads(fetch(SITE + "data/news.json", timeout=30, tries=3))["items"]
    hits = [(m[1].lstrip("~"), it) for it in items for m in [match(R, it["title"])] if m]
    head = f"न्याय दर्पण जुड़ गया। नियम: {len(R)}। पिछले 7 दिन में इनसे {len(hits)} ख़बरें मिलीं"
    send(head + (", सबसे नई:\n\n" + message(hits[:3]) if hits else "। नई ख़बर आते ही यहाँ संदेश मिलेगा।"))
    print("नमूना भेज दिया गया")


if __name__ == "__main__":
    try:
        count() if "--count" in sys.argv else check() if "--check" in sys.argv else alert()
    except TgError as e:
        print(f"::error::{e}")
        sys.exit(1)
