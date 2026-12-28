#!/usr/bin/env python3
"""वर्गीकरण की जाँच। कीवर्ड बदलने के बाद चलाएँ:  python scripts/test_classify.py"""
import sys
from fetch_news import classify

# (शीर्षक, ज़रूर हों, बिल्कुल न हों) — ट्रैकर "k:" से शुरू
CASES = [
    ("आदिवासियों के 32% आरक्षण के लिए कोर्ट जाएगी सरकार", "adivasi reservation", ""),
    ("Ambedkar Nagar News: छह लाख की रंगदारी में तीन आरोपी", "", "dalit bahujan"),
    ("अंबेडकरनगर में सड़क हादसा", "", "dalit bahujan"),
    ("Ambedkar Nagar News: अंबेडकर प्रतिमा पर माल्यार्पण", "bahujan k:ambedkar", ""),
    ("यूपी: धीरेंद्र शास्त्री की कथा में पहुंचे योगी", "", "women"),
    ("मकान में प्लास्टर के दौरान राजमिस्त्री की मौत", "", "women"),
    ("आदिवासी बुद्धिजीवी मंच की याचिका पर सुनवाई", "adivasi", "bahujan"),
    ("CM Vijay, leaders pay tributes to MGR, Periyar", "bahujan k:periyar", ""),
    ("Periyar river water level rises", "", "bahujan"),
    ("ओशो की किताबों पर चर्चा", "bahujan k:osho", ""),
    ("Osho’s ashram in Pune sees protest", "k:osho", ""),
    ("Asisat Oshoala scores twice", "", "bahujan"),
    ("गौतम बुद्ध नगर में नई मेट्रो लाइन", "", "bahujan"),
    ("Gautam Buddha Nagar police arrest two", "", "bahujan"),
    ("भगवान बुद्ध के अवशेष भारत लौटे", "k:buddha", ""),
    ("बौद्ध धम्म मानने के बावजूद जाति क्यों?", "k:buddhism", "k:buddha"),
    ("Sant Kabir Nagar News: पुलिस ने चलाया अभियान", "", "bahujan"),
    ("संतकबीरनगर: सीएम योगी ने साधा निशाना", "", "bahujan"),
    ("सावित्रीबाई फुले जयंती पर कार्यक्रम", "k:savitri", "k:jphule"),
    ("Kabir Khan's next film announced", "", "bahujan"),
    ("शिक्षकों ने ज्योतिबा फुले को याद किया", "k:jphule", ""),
    ("गोरखपुर में बनेगा 855 आवासीय प्लॉट, EWS-LIG आवास भी शामिल", "", "reservation"),
    ("EWS आरक्षण के सरलीकरण के लिए कार्यक्रम", "reservation", ""),
    ("Train reservation chart to be ready earlier", "", "reservation"),
    ("महिला से दुष्कर्म, आरक्षक को सजा", "women", "reservation"),
    ("Women’s rights groups protest", "women", ""),
    ("ख़िलाफ़ महिलाओं के ख़िलाफ़ हिंसा बढ़ी", "women", ""),
    ("SC/ST एक्ट केस में दर्ज", "dalit", ""),
    ("एससी/एसटी एक्ट में मामला", "dalit", ""),
    ("In a first, 23 transgender candidates clear KPSC prelims", "transgender", "women"),
    ("श्रीलंका के खिलाफ पहले T20 मैच में भारी पड़ी गलती", "", "transgender minority"),
    ("जातिगत जनगणना पर राहुल का बयान", "census", ""),
    ("Tata buys minority stake in startup", "", "minority"),
    ("Christian Horner returns to F1", "", "minority"),
    ("Attacks on Christians rise", "minority", ""),
    ("17 अतिपिछड़ी जातियों को SC प्रमाणपत्र देने की मांग", "obc", ""),
    ("अतिपिछड़ा वर्ग सम्मेलन", "obc", ""),
    ("मायावती बोलीं- साजिश बर्दाश्त नहीं", "k:mayawati", ""),
    ("कोरेगांव भीमा में शौर्य दिवस की तैयारी", "k:bhima", ""),
    ("Savitribai Phule Pune University exam dates", "", "bahujan"),
    ("दलितों पर अत्याचार बढ़े", "dalit", ""),
    ("Congress urges 50% BC quota in local bodies", "obc reservation", ""),
    ("Govt cuts LPG quota for hotels", "", "reservation"),
    ("शहीद चंद्रशेखर आजाद को श्रद्धांजलि", "", "bahujan"),
    ("Chandrashekhar Azad will be CM face: Owaisi", "k:bhimarmy", ""),
    ("ट्रक की चपेट में आया बाइक सवार: अंबेडकर चौक के पास हादसा", "", "dalit bahujan"),
    ("गौतम-बुद्ध सेतु पर भारी वाहनों की आवाजाही बंद", "", "bahujan"),
    ("New cruise explores Periyar’s forested banks", "", "bahujan"),
    ("धनबाद के बिरसा मुंडा पार्क में उमड़ी भीड़", "", "bahujan"),
    ("फुलेरा में आग लगी: ज्योतिबा फूले सर्किल के पास", "", "bahujan"),
    ("Homage paid to MGR, Periyar on death anniversary", "k:periyar", ""),
]


def main():
    bad = 0
    for title, need, never in CASES:
        topics, ks = classify(title)
        got = set(topics) | {"k:" + k for k in ks}
        miss, extra = set(need.split()) - got, set(never.split()) & got
        if miss or extra:
            bad += 1
            print("✗", title, "| छूटा:", miss or "-", "| गलत:", extra or "-", "| मिला:", got)
    print(f"{len(CASES) - bad}/{len(CASES)} सही")
    sys.exit(bool(bad))


if __name__ == "__main__":
    main()
