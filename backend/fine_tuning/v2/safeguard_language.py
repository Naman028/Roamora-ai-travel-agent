"""Fixed backend replies and price wording in all eight languages.

Not reviewed by fluent speakers yet. OLD and NEW become activity names.
"""

from __future__ import annotations

import re

from backend.fine_tuning.v2.candidate_contracts import GroundingKind
from backend.fine_tuning.v2.contracts import LanguageCode

AFFORDABILITY = re.compile(
    "|".join(
        (
            r"\bafford",
            r"(?:within|in|fits?) (?:my|our) budget",
            r"too expensive for (?:me|us)",
            r"\bleisten\b",
            r"\b(?:in|im|ins) (?:mein(?:em)?|unser(?:em)?)? ?budget\b",
            r"zu teuer für (?:mich|uns)",
            r"(?:puis-je|peut-on|pouvons-nous|peux) .*payer",
            r"me permettre|nous permettre",
            r"(?:dans|respect\w+) (?:mon|notre) budget",
            r"dans (?:mes|nos) moyens",
            r"permetter(?:mi|ci)",
            r"(?:nel|entro il) (?:mio|nostro) budget",
            r"troppo car[oi] per (?:me|noi)",
            r"(?:posso|podemos|consigo|conseguimos) pagar",
            r"\bcai?b\w+ no (?:meu|nosso) bolso",
            r"(?:no|dentro do) (?:meu|nosso) orçamento",
            r"(?:puedo|podemos|podamos) (?:pagar|permitirme|permitirnos)",
            r"(?:en|dentro de) (?:mi|nuestro) presupuesto",
            r"permitirme|permitirnos",
            r"खर्च उठा",
            r"(?:मेरी|हमारी|अपनी) जेब",
            r"(?:मेरे|हमारे) बजट में",
            r"(?:มี|จ่าย).*ไหว",
            r"จ่าย.*ได้ไหม",
            r"อยู่ในงบ",
        )
    )
)
PAYMENT_METHOD = re.compile(r"\bcards?\b|\bcash\b|\bkarte|\bbar\b|\bcarte\b|espèces|\bcarta\b|contanti|cartão|dinheiro|tarjeta|efectivo|कार्ड|नकद|บัตร|เงินสด")
# "Morning" in German and Spanish, and "the day after tomorrow", are not tomorrow.
TOMORROW = re.compile(
    r"(?<!day after )\btomorrow\b|(?<!heute )\bmorgen\b|(?<!après-)(?<!après )\bdemain\b|\bdomani\b"
    r"|(?<!depois de )\bamanhã\b|(?<!pasado )(?<!la )(?<!esta )\bmañana\b|कल|พรุ่งนี้"
)
EUROS = re.compile(r"(?:€|\beur)\s?(\d[\d.,]*)|(\d[\d.,]*)\s?(?:€|eur(?:os?)?\b|यूरो|ยูโร)")
NIGHTLY = re.compile(r"(?:a|per|each) night|nightly|pro nacht|(?:par|la) nuit|a notte|per notte|(?:por|a) noite|प्रति रात|(?:por|la) noche|(?:ต่อ|ละ)คืน|คืนละ")
# "Something cheaper" compares; "moins cher" alone can also mean "cheapest".
COMPARISON = re.compile(
    r"quelque chose|qualcosa|\balgo\b|alguma coisa|\b(?:hay|há|c'è|ci sono|y a-t-il)(?: \w+){0,2} (?:más|mais|più|moins)\b|que (?:celui|ça|cela)|di (?:questo|quello)"
)
CHEAPEST = re.compile(
    "|".join(
        (
            r"cheapest|least expensive|lowest price",
            r"günstigste|billigste|am (?:günstigsten|billigsten)",
            r"moins ch(?:er|ère)",
            r"più economic|meno car[oi]|più conveniente",
            r"mais barat|mais em conta",
            r"सबसे सस्त|सबसे कम दाम",
            r"más barat|más económic|menos caro",
            r"ถูก(?:ที่)?สุด|ราคาต่ำ(?:ที่)?สุด",
        )
    )
)
BEST_RATED = re.compile(
    "|".join(
        (
            r"best[- ]rated|(?:best|highest|top) rating|top[- ]rated|highest[- ]rated",
            r"bestbewertet|am besten bewertet|beste bewertung",
            r"mieux noté|meilleure note",
            r"(?:meglio|più) (?:valutat|votat)|(?:voto|punteggio) (?:migliore|più alto)",
            r"melhor(?:es)? (?:avalia|nota)|mais bem avaliad",
            r"सबसे (?:अच्छी|ऊंची|ऊँची|ज़्यादा|अधिक) रेटिंग",
            r"mejor(?:es)? (?:valorad|puntuad|calificad|valoraci|puntuaci|nota)",
            r"คะแนน(?:รีวิว)?(?:ดี|สูง)(?:ที่)?สุด|รีวิวดีที่สุด",
        )
    )
)
KIND_WORDS = {
    GroundingKind.HOTEL: re.compile(r"h[oô]tel|unterkunft|hébergement|alloggio|hospedagem|alojamiento|होटल|โรงแรม"),
    GroundingKind.FLIGHT: re.compile(r"\bflights?\b|\bfl[uü]ge?|\bvols?\b|\bvol[oi]\b|\bvoos?\b|\bvuelos?\b|उड़ान|फ्लाइट|फ़्लाइट|เที่ยวบิน"),
}

# Anything that can mean a stay or lookup from today on. Without it, a date that starts today was made up by the model.
FROM_TODAY = re.compile(
    r"\btoday\b|tonight|\bnow\b|week|\bthis\b|heute|jetzt|woche|\bdiese|aujourd|maintenant|ce soir|semaine|\bcette\b|\boggi\b|stasera|adesso|settimana|quest[ao]"
    r"|\bhoje\b|agora|semana|\best[ea]s?\b|\bhoy\b|ahora|आज|अभी|हफ़्त|हफ्त|सप्ताह|วันนี้|ตอนนี้|คืนนี้|สัปดาห์|อาทิตย์"
)

# Common short words, to tell the six languages with Latin letters apart.
COMMON_WORDS: dict[LanguageCode, frozenset[str]] = {
    "en": frozenset(
        "in with plan trip day days make show give today tomorrow now rain the is are do does did what which when where how will i my me you for to of and there it can should any from".split()
    ),
    "de": frozenset(
        "in plane reise tag tage zeig mach heute morgen jetzt regnet der die das ist sind ich mein meine mir du was welche welcher wann wo wie wird für nach und es gibt kann ein eine einen im von zum zur auf mit man nicht".split()
    ),
    "fr": frozenset(
        "voyage jour jours prépare planifie fais aujourd hui demain pleuvoir pleuvra le les des est sont je mon ma mes tu quel quelle quels quelles quand où comment pour et il y a-t-il un une du au aux en dans avec que faut-il ce l d qu".split()
    ),
    "it": frozenset(
        "viaggio giorno giorni pianifica organizza oggi domani adesso piove pioverà il lo gli è sono mio mia mi che quale quali quando dove come per e un una di del della al nel in con si cosa c l quanto".split()
    ),
    "pt": frozenset(
        "viagem dia dias planeje faça hoje amanhã agora vai chover chove o os as é são eu meu minha me que qual quais quando onde como para e um uma de do da no na em com se não há você quanto ao dos das".split()
    ),
    "es": frozenset(
        "viaje día días planifica haz hoy mañana ahora llover lloverá llueve el los las es son yo mi mis me qué cuál cuáles cuándo dónde cómo para y un una de del al en con se hay no cuánto por la".split()
    ),
}

# Questions that have a true or false answer somewhere, so memory is not good enough.
FACT_TOPIC = re.compile(
    "|".join(
        (
            r"\btipping\b|\bgratuit|\b(?:leave|give|expect\w*) (?:a |any )?tips?\b|trinkgeld|pourboire|\bmanci[ae]\b|gorjeta|\bpropinas?\b|टिप देन|बख्शीश|ทิป",
            r"\bvisas?\b|\bvisum\b|\bvist[oi]\b|\bvisados?\b|वीज़ा|वीजा|วีซ่า",
            r"\bplugs?\b|\bsockets?\b|steckdose|\bstecker|\bprises?\b|\bprese\b|\btomadas?\b|enchufe|प्लग|ปลั๊ก",
            r"vaccin|impfung|vacina|vacuna|टीके|टीका|วัคซีน",
            r"exchange rate|wechselkurs|taux de change|tasso di cambio|taxa de câmbio|cotação|tipo de cambio|विनिमय दर|อัตราแลกเปลี่ยน",
        )
    )
)
# General advice that depends on no place, rule or timetable. Each topic has a fixed text in _ROWS.
# shortcut: anything not listed is not answered from memory; replace the lists once verified facts can be looked up.
ADVICE_TOPICS = {
    name: re.compile("|".join(words))
    for name, words in {
        "advice_packing": (
            r"what (?:should|do|to)\b.{0,12}\bpack\b",
            r"was\b.*\b(?:einpacken|packe)\b",
            r"dans (?:ma|la) valise",
            r"mett(?:o|ere) in valigia",
            r"\bna mala\b",
            r"en la maleta",
            r"पैक कर",
            r"क्या.*(?:साथ|सामान).*(?:ले जा|रख)",
            r"(?:साथ|सामान).*क्या.*(?:ले जा|रख)",
            r"จัดกระเป๋า|(?:เตรียม|พก|เอา)(?:ของ)?อะไร.*ไป|ต้อง(?:เตรียม|พก)อะไร",
        ),
        "advice_jet_lag": (
            r"(?:get over|beat|recover from).*jet ?lag",
            r"jetlag.*\blos\b",
            r"(?:remettre|récupérer).*décalage horaire",
            r"smalti\w*.*jet ?lag",
            r"recuper\w*.*jet ?lag",
            r"super\w*.*jet ?lag",
            r"जेट ?लैग",
            r"เจ็[ทต]แล็?[กค]",
        ),
        "advice_flight": (
            r"tips for .*flight",
            r"tipps für .*flug",
            r"conseils pour .*\bvol\b",
            r"consigli per .*\bvolo\b",
            r"dicas para .*\bvoo\b",
            r"consejos para .*vuelo",
            r"उड़ान.*सुझाव",
            r"นั่งเครื่อง.*เคล็ดลับ|เคล็ดลับ.*(?:นั่งเครื่อง|เที่ยวบิน)",
        ),
        "advice_food": (
            r"(?:tips?|advice|how (?:do|can|to)|ways?)\b.*\b(?:cheap|affordable|budget|inexpensive)\w*\b.*\b(?:eat|food|restaurants?|meals?)|\beat(?:ing)? (?:out )?(?:cheap|on a budget)",
            r"(?:tipps?|wie)\b.*(?:günstig|billig|preiswert).*(?:essen|restaurant|lokal)",
            r"(?:conseils?|astuces?|comment)\b.*(?:manger|restaurants?).*(?:pas cher|bon marché|petit budget)",
            r"(?:consigli\w*|come)\b.*(?:mangiare|ristoranti).*(?:poco|economic|spendere)",
            r"(?:dicas?|como)\b.*(?:comer|restaurantes?).*(?:barat|em conta|pouco)",
            r"(?:consejos?|trucos?|cómo)\b.*(?:comer|restaurantes?).*(?:barat|económic|poco)",
            r"(?:सस्त).*(?:खान|रेस्).*(?:सुझाव|टिप|कैसे|तरीक)|(?:सुझाव|टिप|कैसे).*सस्त.*(?:खान|रेस्)",
            r"(?:เคล็ดลับ|วิธี|ทำยังไง|แนะนำวิธี).*(?:กิน|ร้านอาหาร|อาหาร).*(?:ถูก|ประหยัด)",
        ),
        "advice_lost_passport": (
            r"(?:lost|stolen|missing|stole|cant find|can't find|cannot find)\b.*\bpassports?|\bpassports?\b.*\b(?:lost|stolen|missing|gone)",
            r"(?:reise)?pass\b.*(?:verloren|gestohlen|geklaut|weg\b)|(?:verlor|verlier).*\b(?:reise)?pass\b",
            r"(?:perdu|volé).*passeport|passeport.*(?:perdu|volé)",
            r"(?:perso|rubato|smarrito).*passaporto|passaporto.*(?:perso|rubato|smarrito)",
            r"(?:perdi|roubaram|perdeu).*passaporte|passaporte.*(?:perdido|roubado|sumiu)",
            r"(?:perdí|perdido|robado|robaron).*pasaporte|pasaporte.*(?:perdido|robado)",
            r"पासपोर्ट.*(?:खो|गुम|चोरी)",
            r"(?:พาสปอร์ต|หนังสือเดินทาง).*(?:หาย|ขโมย)|(?:หาย|ขโมย).*(?:พาสปอร์ต|หนังสือเดินทาง)",
        ),
        "advice_passport": (
            r"keep .*passport safe",
            r"\bpass\b.*sicher",
            r"passeport en sécurité",
            r"al sicuro il passaporto",
            r"passaporte com segurança",
            r"pasaporte seguro",
            r"पासपोर्ट सुरक्षित",
            r"พาสปอร์ต.*ปลอดภัย",
        ),
        "advice_planning": (
            r"before (?:planning|i plan|we plan)",
            r"vor der reiseplanung",
            r"avant de préparer un voyage",
            r"prima di (?:organizzare|pianificare)",
            r"antes de (?:planejar|planificar)",
            r"योजना बनाने से पहले",
            r"ก่อนวางแผน",
        ),
    }.items()
}

_LANGUAGES: tuple[LanguageCode, ...] = ("en", "de", "fr", "it", "pt", "hi", "es", "th")
_ROWS: dict[str, tuple[str, ...]] = {
    "edit_done": (
        "Done. I changed only the day you asked about.",
        "Erledigt. Ich habe nur den gewünschten Tag geändert.",
        "C'est fait. J'ai modifié uniquement le jour demandé.",
        "Fatto. Ho cambiato solo il giorno richiesto.",
        "Pronto. Mudei apenas o dia que você pediu.",
        "हो गया। मैंने केवल वही दिन बदला है जो आपने कहा था।",
        "Listo. He cambiado solo el día que pediste.",
        "เรียบร้อย เปลี่ยนเฉพาะวันที่คุณขอ",
    ),
    "edit_replace": (
        "I replaced OLD with NEW. The other days are unchanged.",
        "Ich habe OLD durch NEW ersetzt. Die anderen Tage bleiben gleich.",
        "J'ai remplacé OLD par NEW. Les autres jours restent inchangés.",
        "Ho sostituito OLD con NEW. Gli altri giorni restano uguali.",
        "Troquei OLD por NEW. Os outros dias continuam iguais.",
        "मैंने OLD की जगह NEW रखा है। बाकी दिन वैसे ही हैं।",
        "He cambiado OLD por NEW. Los demás días siguen igual.",
        "เปลี่ยน OLD เป็น NEW แล้ว วันอื่นยังเหมือนเดิม",
    ),
    "edit_add": (
        "I added NEW to that day.",
        "Ich habe NEW an diesem Tag hinzugefügt.",
        "J'ai ajouté NEW à cette journée.",
        "Ho aggiunto NEW a quel giorno.",
        "Adicionei NEW a esse dia.",
        "मैंने उस दिन में NEW जोड़ दिया है।",
        "He añadido NEW a ese día.",
        "เพิ่ม NEW ในวันนั้นแล้ว",
    ),
    "edit_remove": (
        "I removed OLD from that day.",
        "Ich habe OLD von diesem Tag entfernt.",
        "J'ai retiré OLD de cette journée.",
        "Ho tolto OLD da quel giorno.",
        "Tirei OLD desse dia.",
        "मैंने उस दिन से OLD हटा दिया है।",
        "He quitado OLD de ese día.",
        "นำ OLD ออกจากวันนั้นแล้ว",
    ),
    "edit_move": (
        "I moved OLD to the day you wanted.",
        "Ich habe OLD auf den gewünschten Tag verschoben.",
        "J'ai déplacé OLD au jour souhaité.",
        "Ho spostato OLD nel giorno che volevi.",
        "Passei OLD para o dia que você queria.",
        "मैंने OLD को आपके चाहे हुए दिन पर रख दिया है।",
        "He pasado OLD al día que querías.",
        "ย้าย OLD ไปวันที่คุณต้องการแล้ว",
    ),
    "edit_unclear": (
        "Which activity on which day should I change?",
        "Welche Aktivität an welchem Tag soll ich ändern?",
        "Quelle activité, et quel jour, dois-je modifier ?",
        "Quale attività, e di quale giorno, devo cambiare?",
        "Qual atividade, e de qual dia, devo mudar?",
        "मुझे किस दिन की कौन सी गतिविधि बदलनी है?",
        "¿Qué actividad y de qué día debo cambiar?",
        "ให้เปลี่ยนกิจกรรมไหน ของวันไหน",
    ),
    "edit_empties_day": (
        "That is the only activity on that day. What should replace it?",
        "Das ist die einzige Aktivität an diesem Tag. Was soll sie ersetzen?",
        "C'est la seule activité de cette journée. Par quoi la remplacer ?",
        "È l'unica attività di quel giorno. Con cosa la sostituisco?",
        "É a única atividade desse dia. O que devo colocar no lugar?",
        "उस दिन की यही एकमात्र गतिविधि है। इसकी जगह क्या रखूँ?",
        "Es la única actividad de ese día. ¿Qué pongo en su lugar?",
        "วันนั้นมีกิจกรรมนี้อย่างเดียว จะให้ใส่อะไรแทน",
    ),
    "edit_no_option": (
        "I found no suitable activity for that day, so I changed nothing.",
        "Ich habe für diesen Tag nichts Passendes gefunden und nichts geändert.",
        "Je n'ai rien trouvé d'adapté pour ce jour, je n'ai donc rien modifié.",
        "Non ho trovato nulla di adatto per quel giorno, quindi non ho cambiato niente.",
        "Não encontrei nada adequado para esse dia, então não mudei nada.",
        "उस दिन के लिए कुछ उपयुक्त नहीं मिला, इसलिए मैंने कुछ नहीं बदला।",
        "No encontré nada adecuado para ese día, así que no he cambiado nada.",
        "ไม่พบกิจกรรมที่เหมาะกับวันนั้น จึงยังไม่ได้เปลี่ยนอะไร",
    ),
    "edit_failed": (
        "I could not make that change. Your trip is unchanged.",
        "Ich konnte das nicht ändern. Deine Reise ist unverändert.",
        "Je n'ai pas pu faire cette modification. Ton voyage est inchangé.",
        "Non sono riuscito a fare la modifica. Il viaggio è invariato.",
        "Não consegui fazer essa mudança. Sua viagem continua igual.",
        "यह बदलाव नहीं हो सका। आपकी यात्रा पहले जैसी ही है।",
        "No pude hacer ese cambio. Tu viaje sigue igual.",
        "เปลี่ยนไม่สำเร็จ ทริปของคุณยังเหมือนเดิม",
    ),
    "price_fits": (
        "Yes, this one fits your budget.",
        "Ja, das passt in dein Budget.",
        "Oui, celui-ci entre dans ton budget.",
        "Sì, questo rientra nel tuo budget.",
        "Sim, este cabe no seu orçamento.",
        "हाँ, यह आपके बजट में है।",
        "Sí, este entra en tu presupuesto.",
        "ได้ ตัวเลือกนี้อยู่ในงบของคุณ",
    ),
    "price_over": (
        "No, what I found is over your budget.",
        "Nein, was ich gefunden habe, liegt über deinem Budget.",
        "Non, ce que j'ai trouvé dépasse ton budget.",
        "No, quello che ho trovato supera il tuo budget.",
        "Não, o que encontrei passa do seu orçamento.",
        "नहीं, जो मिला वह आपके बजट से ऊपर है।",
        "No, lo que encontré supera tu presupuesto.",
        "ไม่ได้ ตัวเลือกที่พบเกินงบของคุณ",
    ),
    "price_unknown": (
        "I can't tell whether you can afford it, because I have no verified price to compare with your budget.",
        "Ich kann nicht sagen, ob du es dir leisten kannst, weil mir ein bestätigter Preis zum Vergleich mit deinem Budget fehlt.",
        "Je ne peux pas dire si c'est dans tes moyens, car je n'ai pas de prix vérifié à comparer à ton budget.",
        "Non posso dire se puoi permettertelo, perché non ho un prezzo verificato da confrontare con il tuo budget.",
        "Não dá para saber se cabe no seu bolso, porque não tenho um preço verificado para comparar com o seu orçamento.",
        "मैं नहीं बता सकता कि यह आपके बजट में है या नहीं, क्योंकि तुलना के लिए कोई सत्यापित कीमत नहीं है।",
        "No puedo decir si te lo puedes permitir, porque no tengo un precio verificado para comparar con tu presupuesto.",
        "ยังบอกไม่ได้ว่าอยู่ในงบหรือไม่ เพราะไม่มีราคาที่ยืนยันแล้วมาเทียบกับงบของคุณ",
    ),
    "best_rated": (
        "Of the hotels I found, {BEST.name} has the best rating: {BEST.rating}.",
        "Von den gefundenen Hotels ist {BEST.name} am besten bewertet: {BEST.rating}.",
        "Parmi les hôtels trouvés, {BEST.name} est le mieux noté : {BEST.rating}.",
        "Tra gli hotel trovati, {BEST.name} ha il voto migliore: {BEST.rating}.",
        "Dos hotéis que encontrei, {BEST.name} tem a melhor nota: {BEST.rating}.",
        "मिले हुए होटलों में {BEST.name} की रेटिंग सबसे अच्छी है: {BEST.rating}।",
        "De los hoteles que encontré, {BEST.name} es el mejor valorado: {BEST.rating}.",
        "จากโรงแรมที่พบ {BEST.name} ได้คะแนนดีที่สุด: {BEST.rating}",
    ),
    "cheapest": (
        "Of the hotels I found, {BEST.name} is the cheapest: {BEST.price_per_night} a night.",
        "Von den gefundenen Hotels ist {BEST.name} am günstigsten: {BEST.price_per_night} pro Nacht.",
        "Parmi les hôtels trouvés, {BEST.name} est le moins cher : {BEST.price_per_night} la nuit.",
        "Tra gli hotel trovati, {BEST.name} è il più economico: {BEST.price_per_night} a notte.",
        "Dos hotéis que encontrei, {BEST.name} é o mais barato: {BEST.price_per_night} por noite.",
        "मिले हुए होटलों में {BEST.name} सबसे सस्ता है: {BEST.price_per_night} प्रति रात।",
        "De los hoteles que encontré, {BEST.name} es el más barato: {BEST.price_per_night} por noche.",
        "จากโรงแรมที่พบ {BEST.name} ถูกที่สุด: คืนละ {BEST.price_per_night}",
    ),
    "ask_budget": (
        "What is your budget?",
        "Wie hoch ist dein Budget?",
        "Quel est ton budget ?",
        "Qual è il tuo budget?",
        "Qual é o seu orçamento?",
        "आपका बजट कितना है?",
        "¿Cuál es tu presupuesto?",
        "งบของคุณเท่าไร",
    ),
    "no_planning": (
        "I can't build day plans yet. I can look up weather, hotels and events for you.",
        "Tagespläne kann ich noch nicht erstellen. Wetter, Hotels und Veranstaltungen kann ich für dich nachschauen.",
        "Je ne peux pas encore créer de programme jour par jour. Je peux chercher la météo, des hôtels et des événements.",
        "Non posso ancora creare programmi giorno per giorno. Posso cercare meteo, hotel ed eventi.",
        "Ainda não consigo montar roteiros por dia. Posso consultar o tempo, hotéis e eventos.",
        "मैं अभी दिन-वार योजना नहीं बना सकता। मैं मौसम, होटल और कार्यक्रम देख सकता हूँ।",
        "Todavía no puedo crear planes por días. Puedo consultar el tiempo, hoteles y eventos.",
        "ตอนนี้ยังจัดแผนรายวันไม่ได้ แต่ค้นหาสภาพอากาศ โรงแรม และงานอีเวนต์ให้ได้",
    ),
    "no_facts": (
        "I couldn't get verified information for that, so I won't guess.",
        "Dazu habe ich keine bestätigten Informationen und möchte nicht raten.",
        "Je n'ai pas d'informations vérifiées à ce sujet, et je préfère ne pas deviner.",
        "Non ho informazioni verificate su questo e preferisco non tirare a indovinare.",
        "Não consegui informações verificadas sobre isso, então não vou adivinhar.",
        "इसकी सत्यापित जानकारी नहीं मिली, इसलिए मैं अंदाज़ा नहीं लगाऊँगा।",
        "No tengo información verificada sobre eso y prefiero no adivinar.",
        "ไม่มีข้อมูลที่ยืนยันแล้วในเรื่องนี้ จึงไม่ขอคาดเดา",
    ),
    "no_source": (
        "I don't have a verified source for that, so I won't answer from memory. Please check an official website, for example the operator's or the government's.",
        "Dafür habe ich keine geprüfte Quelle und antworte deshalb nicht aus dem Gedächtnis. Bitte schau auf einer offiziellen Website nach, zum Beispiel beim Betreiber oder bei einer Behörde.",
        "Je n'ai pas de source vérifiée à ce sujet, je préfère donc ne pas répondre de mémoire. Consulte un site officiel, par exemple celui de l'opérateur ou du gouvernement.",
        "Non ho una fonte verificata su questo, quindi non rispondo a memoria. Controlla un sito ufficiale, per esempio quello dell'operatore o del governo.",
        "Não tenho uma fonte verificada sobre isso, então não vou responder de memória. Consulte um site oficial, por exemplo o da operadora ou o do governo.",
        "इसके लिए मेरे पास कोई सत्यापित स्रोत नहीं है, इसलिए मैं याददाश्त से जवाब नहीं दूँगा। कृपया कोई आधिकारिक वेबसाइट देखें, जैसे सेवा देने वाली कंपनी या सरकार की।",
        "No tengo una fuente verificada sobre eso, así que no voy a responder de memoria. Consulta una web oficial, por ejemplo la del operador o la del gobierno.",
        "เรื่องนี้ยังไม่มีแหล่งข้อมูลที่ยืนยันแล้ว จึงไม่ขอตอบจากความจำ กรุณาดูเว็บไซต์ทางการ เช่น ของผู้ให้บริการหรือของรัฐบาล",
    ),
    "advice_packing": (
        "Pack layers, comfortable shoes, a rain jacket, your medicine, your documents and a charger. For cold places add a warm jacket, a hat and gloves; for hot places light clothes and sun cream. Check the forecast shortly before you leave.",
        "Pack Kleidung in Schichten ein, dazu bequeme Schuhe, eine Regenjacke, deine Medikamente, Dokumente und ein Ladegerät. Für kalte Orte kommen warme Jacke, Mütze und Handschuhe dazu, für heiße leichte Kleidung und Sonnencreme. Sieh kurz vor der Abreise in die Wettervorhersage.",
        "Prends des vêtements à superposer, des chaussures confortables, une veste de pluie, tes médicaments, tes papiers et un chargeur. S'il fait froid, ajoute une veste chaude, un bonnet et des gants ; s'il fait chaud, des vêtements légers et de la crème solaire. Regarde la météo juste avant de partir.",
        "Porta vestiti a strati, scarpe comode, una giacca impermeabile, le tue medicine, i documenti e un caricabatterie. Per i posti freddi aggiungi giacca pesante, berretto e guanti; per quelli caldi vestiti leggeri e crema solare. Controlla le previsioni poco prima di partire.",
        "Leve roupas em camadas, sapatos confortáveis, uma capa de chuva, seus remédios, documentos e um carregador. Para lugares frios, inclua casaco quente, gorro e luvas; para lugares quentes, roupas leves e protetor solar. Veja a previsão pouco antes de sair.",
        "परतों में पहनने वाले कपड़े, आरामदायक जूते, रेन जैकेट, अपनी दवाइयाँ, ज़रूरी काग़ज़ात और चार्जर रखें। ठंडी जगह के लिए गर्म जैकेट, टोपी और दस्ताने भी रखें; गर्म जगह के लिए हल्के कपड़े और सनस्क्रीन। निकलने से ठीक पहले मौसम का पूर्वानुमान देख लें।",
        "Lleva ropa por capas, zapatos cómodos, un impermeable, tus medicinas, tus documentos y un cargador. Para sitios fríos añade una chaqueta de abrigo, gorro y guantes; para sitios cálidos, ropa ligera y crema solar. Mira el pronóstico poco antes de salir.",
        "เตรียมเสื้อผ้าที่ใส่ซ้อนกันได้ รองเท้าที่ใส่สบาย เสื้อกันฝน ยาประจำตัว เอกสาร และที่ชาร์จ ถ้าไปที่หนาวให้เพิ่มเสื้อกันหนาว หมวก และถุงมือ ถ้าไปที่ร้อนให้เพิ่มเสื้อผ้าบาง ๆ และครีมกันแดด แล้วเช็กพยากรณ์อากาศอีกครั้งก่อนออกเดินทาง",
    ),
    "advice_jet_lag": (
        "Switch to local time as soon as you arrive: eat and sleep by the local clock and spend time in daylight. Drink enough water, keep naps short and plan an easy first day.",
        "Stell dich gleich nach der Ankunft auf die Ortszeit um: Iss und schlaf nach der Uhr vor Ort und geh ans Tageslicht. Trink genug Wasser, mach nur kurze Nickerchen und plane einen ruhigen ersten Tag.",
        "Passe à l'heure locale dès ton arrivée : mange et dors selon l'horloge locale et sors à la lumière du jour. Bois assez d'eau, fais seulement de courtes siestes et prévois un premier jour tranquille.",
        "Passa subito all'ora locale: mangia e dormi secondo l'orologio del posto e stai alla luce del giorno. Bevi abbastanza acqua, fai solo pisolini brevi e tieni leggero il primo giorno.",
        "Siga o horário local assim que chegar: coma e durma pelo relógio de lá e fique ao ar livre durante o dia. Beba bastante água, tire só cochilos curtos e deixe o primeiro dia leve.",
        "पहुँचते ही वहाँ के समय के हिसाब से चलें: उसी समय से खाएँ और सोएँ, और दिन की रोशनी में बाहर रहें। पानी पर्याप्त पिएँ, दिन में बस थोड़ी देर सोएँ और पहला दिन हल्का रखें।",
        "Adáptate a la hora local en cuanto llegues: come y duerme según el reloj de allí y pasa tiempo a la luz del día. Bebe suficiente agua, haz solo siestas cortas y deja tranquilo el primer día.",
        "ปรับตามเวลาท้องถิ่นทันทีที่ไปถึง กินและนอนตามเวลาที่นั่น และออกไปรับแสงแดดตอนกลางวัน ดื่มน้ำให้พอ งีบแค่สั้น ๆ และจัดวันแรกให้เบา ๆ",
    ),
    "advice_flight": (
        "Wear loose clothes, drink water, and get up and move now and then. A neck pillow, earplugs and a charger help. Keep medicine and documents in your hand luggage.",
        "Trag bequeme Kleidung, trink Wasser und steh ab und zu auf, um dich zu bewegen. Nackenkissen, Ohrstöpsel und Ladegerät helfen. Medikamente und Dokumente gehören ins Handgepäck.",
        "Porte des vêtements amples, bois de l'eau et lève-toi de temps en temps pour bouger. Un coussin de nuque, des bouchons d'oreilles et un chargeur sont utiles. Garde médicaments et papiers en cabine.",
        "Indossa vestiti comodi, bevi acqua e alzati ogni tanto per muoverti. Cuscino da viaggio, tappi per le orecchie e caricabatterie aiutano. Tieni medicine e documenti nel bagaglio a mano.",
        "Use roupas confortáveis, beba água e levante-se de vez em quando para se mexer. Almofada de pescoço, protetores de ouvido e carregador ajudam. Leve remédios e documentos na bagagem de mão.",
        "ढीले कपड़े पहनें, पानी पीते रहें और बीच-बीच में उठकर थोड़ा चलें। गर्दन का तकिया, इयरप्लग और चार्जर काम आते हैं। दवाइयाँ और काग़ज़ात हैंड बैगेज में रखें।",
        "Ponte ropa cómoda, bebe agua y levántate de vez en cuando para moverte. Ayudan una almohada de cuello, tapones para los oídos y un cargador. Lleva las medicinas y los documentos en el equipaje de mano.",
        "ใส่เสื้อผ้าหลวม ๆ ดื่มน้ำ และลุกเดินเป็นระยะ หมอนรองคอ ที่อุดหู และที่ชาร์จช่วยได้มาก เก็บยาและเอกสารไว้ในกระเป๋าถือขึ้นเครื่อง",
    ),
    "advice_food": (
        "Walk a few streets away from the big sights, look for places full of locals, and eat your main meal at lunch, when many places have a cheaper set menu. Markets, bakeries and supermarkets help too. Check the menu with prices before you sit down.",
        "Geh ein paar Straßen von den großen Sehenswürdigkeiten weg, such Lokale mit vielen Einheimischen und iss mittags groß, da gibt es oft ein günstigeres Menü. Auch Märkte, Bäckereien und Supermärkte helfen. Schau dir die Karte mit den Preisen an, bevor du dich setzt.",
        "Éloigne-toi de quelques rues des grands sites, cherche les adresses fréquentées par les habitants et prends ton repas principal à midi, quand il y a souvent un menu moins cher. Les marchés, boulangeries et supermarchés aident aussi. Regarde les prix sur la carte avant de t'asseoir.",
        "Allontanati di qualche strada dalle attrazioni principali, cerca i locali frequentati dalla gente del posto e fai il pasto principale a pranzo, quando spesso c'è un menù più economico. Aiutano anche mercati, panifici e supermercati. Guarda i prezzi sul menù prima di sederti.",
        "Afaste-se algumas ruas das grandes atrações, procure lugares cheios de moradores e faça a refeição principal no almoço, quando muitas vezes há um menu mais barato. Mercados, padarias e supermercados também ajudam. Veja os preços no cardápio antes de sentar.",
        "मशहूर जगहों से कुछ गलियाँ दूर जाएँ, जहाँ स्थानीय लोग खाते हों वहाँ देखें, और मुख्य भोजन दोपहर में करें, तब अक्सर सस्ता मेन्यू मिलता है। बाज़ार, बेकरी और सुपरमार्केट भी मदद करते हैं। बैठने से पहले मेन्यू में दाम देख लें।",
        "Aléjate unas calles de los grandes monumentos, busca sitios llenos de gente local y haz la comida principal a mediodía, cuando suele haber un menú más barato. También ayudan los mercados, las panaderías y los supermercados. Mira los precios de la carta antes de sentarte.",
        "เดินออกห่างจากสถานที่ท่องเที่ยวใหญ่สักสองสามถนน มองหาร้านที่คนท้องถิ่นนั่งเยอะ และกินมื้อหลักตอนกลางวันเพราะมักมีชุดอาหารราคาถูกกว่า ตลาด ร้านเบเกอรี่ และซูเปอร์มาร์เก็ตก็ช่วยได้ ดูราคาในเมนูก่อนนั่ง",
    ),
    "advice_lost_passport": (
        "Report it to the local police and ask for a written report. Then contact your own country's embassy or consulate: only they can tell you how to get a replacement or an emergency travel document. Before you travel on, ask your airline which document it accepts. If you are in danger, call the local emergency number.",
        "Melde es der örtlichen Polizei und lass dir eine schriftliche Bestätigung geben. Wende dich dann an die Botschaft oder das Konsulat deines Landes: Nur dort erfährst du, wie du Ersatz oder ein Notreisedokument bekommst. Frag vor der Weiterreise deine Fluggesellschaft, welches Dokument sie annimmt. Bist du in Gefahr, ruf den örtlichen Notruf.",
        "Signale-le à la police locale et demande une déclaration écrite. Contacte ensuite l'ambassade ou le consulat de ton pays : eux seuls peuvent te dire comment obtenir un remplacement ou un document de voyage d'urgence. Avant de repartir, demande à ta compagnie aérienne quel document elle accepte. En cas de danger, appelle le numéro d'urgence local.",
        "Denuncialo alla polizia locale e chiedi una copia scritta. Poi contatta l'ambasciata o il consolato del tuo paese: solo loro possono dirti come ottenere un sostituto o un documento di viaggio d'emergenza. Prima di ripartire chiedi alla compagnia aerea quale documento accetta. Se sei in pericolo, chiama il numero di emergenza locale.",
        "Comunique à polícia local e peça um registro por escrito. Depois fale com a embaixada ou o consulado do seu país: só eles podem dizer como obter outro passaporte ou um documento de viagem de emergência. Antes de seguir viagem, pergunte à companhia aérea qual documento ela aceita. Se estiver em perigo, ligue para o número de emergência local.",
        "स्थानीय पुलिस को बताएँ और लिखित रिपोर्ट लें। फिर अपने देश के दूतावास या वाणिज्य दूतावास से संपर्क करें: नया पासपोर्ट या आपातकालीन यात्रा दस्तावेज़ कैसे मिलेगा, यह वही बता सकते हैं। आगे यात्रा से पहले एयरलाइन से पूछें कि वह कौन सा दस्तावेज़ मानती है। ख़तरा हो तो स्थानीय आपातकालीन नंबर पर कॉल करें।",
        "Denúncialo a la policía local y pide un informe por escrito. Después contacta con la embajada o el consulado de tu país: solo ellos pueden decirte cómo conseguir otro pasaporte o un documento de viaje de emergencia. Antes de seguir el viaje, pregunta a tu aerolínea qué documento acepta. Si estás en peligro, llama al número de emergencias local.",
        "แจ้งตำรวจท้องที่และขอใบแจ้งความเป็นลายลักษณ์อักษร จากนั้นติดต่อสถานทูตหรือสถานกงสุลของประเทศคุณ เพราะมีเพียงที่นั่นที่บอกได้ว่าจะขอเล่มใหม่หรือเอกสารเดินทางฉุกเฉินอย่างไร ก่อนเดินทางต่อให้ถามสายการบินว่ารับเอกสารแบบใด หากอยู่ในอันตรายให้โทรหมายเลขฉุกเฉินในพื้นที่",
    ),
    "advice_passport": (
        "Keep your passport in a closed inner pocket or the hotel safe, never in a back pocket. Carry a copy separately and keep a photo of it on your phone.",
        "Trag den Pass in einer geschlossenen Innentasche oder lass ihn im Hotelsafe, nie in der Gesäßtasche. Nimm getrennt davon eine Kopie mit und speichere ein Foto auf dem Handy.",
        "Garde ton passeport dans une poche intérieure fermée ou dans le coffre de l'hôtel, jamais dans une poche arrière. Prends une copie à part et garde une photo sur ton téléphone.",
        "Tieni il passaporto in una tasca interna chiusa o nella cassaforte dell'hotel, mai nella tasca posteriore. Porta una copia a parte e tieni una foto sul telefono.",
        "Guarde o passaporte num bolso interno fechado ou no cofre do hotel, nunca no bolso de trás. Leve uma cópia separada e tenha uma foto dele no celular.",
        "पासपोर्ट को अंदर की बंद जेब या होटल की तिजोरी में रखें, पीछे की जेब में कभी नहीं। उसकी एक कॉपी अलग रखें और फ़ोन में एक फ़ोटो भी रखें।",
        "Lleva el pasaporte en un bolsillo interior cerrado o déjalo en la caja fuerte del hotel, nunca en el bolsillo trasero. Lleva una copia aparte y guarda una foto en el móvil.",
        "เก็บพาสปอร์ตไว้ในกระเป๋าด้านในที่ปิดได้หรือในตู้เซฟของโรงแรม อย่าใส่กระเป๋าหลัง พกสำเนาแยกไว้ และเก็บรูปถ่ายไว้ในโทรศัพท์",
    ),
    "advice_planning": (
        "Think about where you want to go, how many days you have, your rough budget, who is coming and whether you like a relaxed or a full programme. Give me the city and the days and I'll make a first draft.",
        "Überleg dir, wohin du willst, wie viele Tage du hast, dein ungefähres Budget, wer mitkommt und ob du es ruhig oder voll magst. Nenn mir Stadt und Tage, dann mache ich einen ersten Entwurf.",
        "Réfléchis à la destination, au nombre de jours, au budget approximatif, aux personnes qui viennent et au rythme que tu aimes. Donne-moi la ville et le nombre de jours et je fais une première ébauche.",
        "Pensa a dove vuoi andare, a quanti giorni hai, al budget approssimativo, a chi viene con te e al ritmo che preferisci. Dimmi città e giorni e preparo una prima bozza.",
        "Pense no destino, em quantos dias você tem, no orçamento aproximado, em quem vai junto e no ritmo que prefere. Diga a cidade e os dias e eu faço um primeiro rascunho.",
        "सोच लें कि कहाँ जाना है, कितने दिन हैं, बजट लगभग कितना है, साथ कौन है और आराम से घूमना है या ज़्यादा जगहें देखनी हैं। शहर और दिन बताइए, मैं पहली रूपरेखा बना दूँगा।",
        "Piensa a dónde quieres ir, cuántos días tienes, tu presupuesto aproximado, quién va contigo y qué ritmo te gusta. Dime la ciudad y los días y preparo un primer borrador.",
        "ลองคิดว่าอยากไปที่ไหน มีกี่วัน งบประมาณคร่าว ๆ ไปกับใคร และชอบเที่ยวสบาย ๆ หรือเที่ยวเต็มวัน บอกเมืองและจำนวนวันมา แล้วจะร่างแผนแรกให้",
    ),
    "ask_option": (
        "Which option do you mean?",
        "Welche Option meinst du?",
        "De quelle option parles-tu ?",
        "Quale opzione intendi?",
        "Qual opção você quer dizer?",
        "आप किस विकल्प की बात कर रहे हैं?",
        "¿A qué opción te refieres?",
        "คุณหมายถึงตัวเลือกไหน",
    ),
    "ask_destination": (
        "Which city do you mean?",
        "Welche Stadt meinst du?",
        "De quelle ville parles-tu ?",
        "Quale città intendi?",
        "Qual cidade você quer dizer?",
        "आप किस शहर की बात कर रहे हैं?",
        "¿A qué ciudad te refieres?",
        "คุณหมายถึงเมืองไหน",
    ),
    "ask_origin": (
        "Where are you travelling from?",
        "Von wo reist du ab?",
        "D'où pars-tu ?",
        "Da dove parti?",
        "De onde você vai sair?",
        "आप कहाँ से यात्रा शुरू करेंगे?",
        "¿Desde dónde viajas?",
        "คุณเดินทางจากที่ไหน",
    ),
    "ask_dates": (
        "Which dates do you mean?",
        "Welche Daten meinst du?",
        "Quelles sont les dates ?",
        "Quali sono le date?",
        "Quais são as datas?",
        "कौन सी तारीखें?",
        "¿Qué fechas?",
        "วันที่เท่าไร",
    ),
    "unsupported": (
        "I can't look that up yet. Please check the provider's official site.",
        "Das kann ich noch nicht abrufen. Bitte schau auf der offiziellen Seite des Anbieters nach.",
        "Je ne peux pas encore chercher cela. Consulte le site officiel du prestataire.",
        "Non posso ancora cercarlo. Controlla il sito ufficiale del fornitore.",
        "Ainda não consigo consultar isso. Veja o site oficial do fornecedor.",
        "मैं अभी यह नहीं खोज सकता। कृपया सेवा की आधिकारिक साइट देखें।",
        "Todavía no puedo consultar eso. Mira la web oficial del proveedor.",
        "ตอนนี้ยังค้นหาเรื่องนี้ไม่ได้ กรุณาดูที่เว็บไซต์ทางการของผู้ให้บริการ",
    ),
    "timeout": (
        "That took too long, so I stopped. Please try again.",
        "Das hat zu lange gedauert, deshalb habe ich abgebrochen. Bitte versuch es noch einmal.",
        "Cela a pris trop de temps, j'ai arrêté. Réessaie, s'il te plaît.",
        "Ci è voluto troppo tempo e mi sono fermato. Riprova.",
        "Demorou demais e eu parei. Tente de novo.",
        "इसमें बहुत समय लगा, इसलिए मैंने रोक दिया। कृपया फिर कोशिश करें।",
        "Tardó demasiado y lo detuve. Inténtalo de nuevo.",
        "ใช้เวลานานเกินไปจึงหยุดไว้ กรุณาลองใหม่",
    ),
    "failed": (
        "I couldn't answer that reliably. Please try again or rephrase it.",
        "Das konnte ich nicht zuverlässig beantworten. Bitte versuch es noch einmal oder formuliere es anders.",
        "Je n'ai pas pu répondre de façon fiable. Réessaie ou reformule ta question.",
        "Non sono riuscito a rispondere in modo affidabile. Riprova o riformula la domanda.",
        "Não consegui responder com segurança. Tente de novo ou reformule.",
        "मैं इसका भरोसेमंद जवाब नहीं दे सका। कृपया फिर कोशिश करें या दूसरे शब्दों में पूछें।",
        "No pude responder de forma fiable. Inténtalo de nuevo o dilo de otra manera.",
        "ตอบเรื่องนี้ให้แน่นอนไม่ได้ กรุณาลองใหม่หรือถามด้วยคำอื่น",
    ),
}
TEXT: dict[str, dict[LanguageCode, str]] = {key: dict(zip(_LANGUAGES, row, strict=True)) for key, row in _ROWS.items()}
