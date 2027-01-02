#!/usr/bin/env python3
"""अपने शब्दों वाली नई ख़बरें टेलीग्राम पर (मुफ़्त bot; कोई लाइब्रेरी नहीं)।

ज़रूरी secrets (Settings → Secrets and variables → Actions), कोड या चैट में कभी न लिखें:
  TELEGRAM_TOKEN  @BotFather से मिला token
  TELEGRAM_CHAT   आपका चैट नंबर ("टेलीग्राम जाँच" workflow इसे bot से आपको भेज देता है)
  TELEGRAM_WORDS  एक लाइन में एक नियम: "उन्नाव" या "रामपुरवा, अनिल" (कॉमा वाले में कम से कम दो शब्द मिलने चाहिए)

repo सार्वजनिक है, इसलिए log में शब्द, चैट नंबर या token कभी नहीं छापे जाते।
"""
import base64
import html
import json
import os
import re
import sys
import urllib.error
import urllib.request
import zlib

from fetch_news import CFG, SITE, compile_words, fetch, norm

TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
CHAT = os.environ.get("TELEGRAM_CHAT", "").strip()
WORDS = os.environ.get("TELEGRAM_WORDS", "")
MOST = 10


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
    out = []
    for line in text.splitlines():
        ws = [re.sub(r'[*"|]', "", w).strip() for w in re.split("[,،]", line)]
        ws = list(dict.fromkeys(w for w in ws if len(norm(w).strip()) > 1))[:8]
        if ws:
            out.append((", ".join(ws), [synonym(w) for w in ws]))
    return out[:60]


def match(R, title):
    t = norm(title)
    for name, rx in R:
        if sum(bool(r.search(t)) for r in rx) >= min(2, len(rx)):
            return name
    return None


def message(rows, more=0):
    """rows: (नियम, ख़बर)"""
    by = {}
    for name, it in rows:
        by.setdefault(name, []).append(it)
    out = []
    for name, its in by.items():
        out.append(f"<b>{html.escape(name)}</b>")
        out += [f'• <a href="{html.escape(i["url"])}">{html.escape(i["title"][:220])}</a> ({html.escape(i["src"])})' for i in its]
        out.append("")
    out.append((f"और {more} ख़बरें: " if more else "") + f'<a href="{html.escape(SITE)}">न्याय दर्पण खोलें</a>')
    return "\n".join(out)


def send(text):
    call("sendMessage", chat_id=CHAT, text=text, parse_mode="HTML", link_preview_options={"is_disabled": True})


def alert():
    """हर अपडेट के बाद: NEW में इसी बार पहली बार आई ख़बरें (fetch_news.py से)।"""
    R = rules(WORDS)
    new = json.loads(zlib.decompress(base64.b64decode(os.environ.get("NEW", "")))) if os.environ.get("NEW") else []
    hits = [(m, it) for it in new for m in [match(R, it["title"])] if m]
    print(f"नई {len(new)} में से {len(hits)} आपके नियमों से मिलीं")
    if hits:
        send(message(hits[:MOST], len(hits) - MOST if len(hits) > MOST else 0))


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
    R = rules(WORDS)
    if not R:
        send("न्याय दर्पण जुड़ गया, पर TELEGRAM_WORDS में अभी कोई शब्द नहीं है, इसलिए अलर्ट नहीं आएँगे।")
        return
    items = json.loads(fetch(SITE + "data/news.json", timeout=30, tries=3))["items"]
    hits = [(m, it) for it in items for m in [match(R, it["title"])] if m]
    head = f"न्याय दर्पण जुड़ गया। नियम: {len(R)}। पिछले 7 दिन में इनसे {len(hits)} ख़बरें मिलीं"
    send(head + (", सबसे नई:\n\n" + message(hits[:3]) if hits else "। नई ख़बर आते ही यहाँ संदेश मिलेगा।"))
    print("नमूना भेज दिया गया")


if __name__ == "__main__":
    try:
        check() if "--check" in sys.argv else alert()
    except TgError as e:
        print(f"::error::{e}")
        sys.exit(1)
