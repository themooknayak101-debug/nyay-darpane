#!/usr/bin/env python3
"""वर्गीकरण की जाँच। कीवर्ड बदलने के बाद चलाएँ:  python scripts/test_classify.py"""
import sys
from datetime import datetime, timezone

from fetch_news import acceptable, classify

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
    ("डाभा सेमर मार्ग का निर्माण पूरा: कर्पूरी ठाकुर वार्ड-14 में राहत", "", "bahujan"),
    ("गौतम बुद्ध इंटर कॉलेज में वार्षिकोत्सव मनाया गया", "", "bahujan"),
    ("घोसियाना में कूड़े से गंदगी: संत रविदास वार्ड 20 में परेशानी", "", "bahujan"),
    ("अंबेडकर पार्क गंज में नि:शुल्क स्वास्थ्य परीक्षण शिविर आज", "", "bahujan dalit"),
    ("अंबेडकर तिराहे से हाइवे तक फोरलेन बनेगी", "", "bahujan dalit"),
    ("अंबेडकर पार्क में लगी प्रतिमा खंडित, लोगों में आक्रोश", "k:ambedkar dalit", ""),
    ("आंबेडकर भवन में रविदास महाराज की प्रतिमा लगाने पर विवाद", "k:ravidas", ""),
    ("इंटर-हाउस फुटबॉल में बिरसा मुंडा हाउस ने जीता खिताब", "", "bahujan"),
    ("Ambedkar University students face exam delay", "", "bahujan dalit"),
    ("Protest at Ambedkar University over Dalit student's suspension", "dalit k:ambedkar", ""),
    ("सामाजिक न्याय एवं अधिकारिता मंत्रालय का नशामुक्ति अभियान", "", "caste"),
    ("DMK will fight to uphold social justice", "caste", ""),
    ("चिराग पासवान आज अंबेडकर मेडिकल कॉलेज पहुंचेंगे", "", "bahujan dalit"),
    ("Buddhist Quote Of The Day, December 27, 2026", "", "bahujan"),
]


DEC27 = datetime(2026, 12, 27, tzinfo=timezone.utc).timestamp()
JUN9 = datetime(2026, 6, 9, tzinfo=timezone.utc).timestamp()
# (शीर्षक, डोमेन, समय, रखनी चाहिए?) — पुरानी ख़बर पर नई तारीख़ की पहचान
DATED = [
    ("प्रधानमंत्री मोदी ने बिरसा मुंडा की पुण्यतिथि पर उन्हें श्रद्धांजलि अर्पित की", "business-standard.com", DEC27, False),
    ("प्रधानमंत्री मोदी ने बिरसा मुंडा की पुण्यतिथि पर उन्हें श्रद्धांजलि अर्पित की", "business-standard.com", JUN9, True),
    ("पेरियार की पुण्यतिथि पर मुख्यमंत्री ने श्रद्धांजलि दी", "thehindu.com", DEC27, True),
    ("गीतकार शैलेन्द्र की पुण्यतिथि मनाई गई: संत रविदास जनसेवा संगठन का आयोजन", "bhaskar.com", DEC27, True),
    ("Arunachal+pradesh+tribal+contractor+welfare", "x.in", DEC27, False),
]


def score(show=False):
    """(सही, कुल)"""
    bad = 0
    for title, need, never in CASES:
        topics, ks = classify(title)
        got = set(topics) | {"k:" + k for k in ks}
        miss, extra = set(need.split()) - got, set(never.split()) & got
        if miss or extra:
            bad += 1
            if show:
                print("✗", title, "| छूटा:", miss or "-", "| गलत:", extra or "-", "| मिला:", got)
    for title, dom, ts, keep in DATED:
        if acceptable(title, dom, classify(title)[1], ts) != keep:
            bad += 1
            if show:
                print("✗ तारीख़:", title)
    total = len(CASES) + len(DATED)
    return [total - bad, total]


def main():
    ok, total = score(show=True)
    print(f"{ok}/{total} सही")
    sys.exit(ok != total)


if __name__ == "__main__":
    main()
