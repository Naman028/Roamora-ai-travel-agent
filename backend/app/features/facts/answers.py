"""Questions about verified facts and their answers in eight languages.

Everything said comes from a published fact or from the sentences below; no model writes any of it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from backend.app.services.location_service import LANGUAGES, Place, country_name, names, plain, stated_region

from .contracts import TOPICS, Fact
from .store import FactStore

# Hindi and Thai words have no reliable word borders in ``\b``.
_ASK: dict[str, str] = {
    "tipping": r"\btipping\b|\bgratuit(?:y|ies)\b|\b(?:leave|give|expect\w*|much)\b.{0,12}\btips?\b(?!(?<=tips) (?:for|on|about|to)\b)|\bdo (?:i|you|we|people) tip\b|\btip (?:in|at|the|waiters?|taxi)\b|(?:%|\bpercent\b) tips?\b|\btips? (?:ok|okay|expected|normal|rude|customary|included)\b"
    r"|\b(?:everyone|everybody|people|they|locals|you) (?:always |usually )?tips?\b|trinkgeld|pourboires?|\bmanc(?:ia|e)\b|gorjetas?|\bpropinas?\b|टिप|बख्शीश|ทิป",
    "electricity": r"\bplugs?\b|\b(?:power |wall )?sockets?\b|\bpower outlets?\b|\bvoltage\b|\bvolts?\b|\b(?:plug|power|travel|electrical) adapt[eo]rs?\b|steckdose|\bstecker|\bspannung\b"
    r"|adattator[ei]\b|\badaptadore?s?\b|\badaptateurs?\b|reiseadapter|\bprises?\b(?! de)|\bprises? (?:électrique|de courant)|\bvoltaggio\b|\btensione\b|\bpres[ae] (?:di corrente|elettric)|\bspin[ae]\b|\btomadas?\b|\bvoltagem\b"
    r"|enchufes?|\bvoltaje\b|प्लग|सॉकेट|वोल्टेज|ปลั๊ก|แรงดันไฟ|เต้ารับ",
    "currency": r"\bcurrency\b|\bwährung|\bdevise\b|\bmonnaie\b|\bvaluta\b|\bmoneta\b|\bmoeda\b|\bmoneda\b|\bwhat money\b|मुद्रा|करेंसी|สกุลเงิน|เงินสกุล|ใช้เงินอะไร|\b(?:welchem|welches) geld\b|\bche soldi\b|\bque dinheiro\b|\bqué dinero\b|\bquel argent\b|कौन.{0,6}(?:पैसा|रुपया)",
    "languages": r"\b(?:what|which) languages?\b|\blanguages? (?:is|are|do)\b|\bofficial languages?\b|\bspeak english\b|\benglish spoken\b|\bwelche sprachen?\b|\bamtssprachen?\b|\bspricht man\b"
    r"|\bquelles? langues?\b|\blangues? (?:officielle|parle)|\bparle-t-on\b|\b(?:che|quali|quale) lingu[ae]\b|\blingu[ae] ufficial|\bsi parla\b|\b(?:que|qual|quais) (?:é )?(?:a |o )?(?:língua|idioma)s?\b"
    r"|\b(?:língua|idioma)s? (?:oficial|se fala)|\bqué (?:idioma|lengua)s?\b|\bidiomas?\b.{0,8}\b(?:hablan?|oficial)|कौन.{0,8}भाषा|भाषा.{0,12}बोल|ภาษาอะไร|ใช้ภาษา|ภาษาราชการ",
    "emergency": r"\bemergency\b.{0,20}\b(?:numbers?|call|phone|contacts?|services?)\b|\b(?:number|call|dial)\b.{0,30}\b(?:police|ambulance|fire brigade|emergency)\b|notruf|notfallnummer"
    r"|\bnuméros? d['’]urgence|\burgences?\b.{0,20}\bnuméro|\bnuméro\b.{0,20}\b(?:police|ambulance|pompiers|secours|urgence)|\bnumer[oi] (?:di |d['’])?emergenz|\bnumero\b.{0,20}\b(?:polizia|ambulanza|emergenz)"
    r"|\bnúmeros? (?:de |da |do )?(?:emergência|emergencias?|polícia|policía|ambulância|ambulancia)|आपातकालीन|इमरजेंसी|(?:पुलिस|एम्बुलेंस).{0,12}नंबर|ฉุกเฉิน|เบอร์.{0,8}(?:ตำรวจ|รถพยาบาล|ดับเพลิง)"
    r"|\bwho (?:do|should|can) (?:i|we) call\b|\bcall (?:the )?(?:police|an ambulance|fire)|\b(?:police|ambulance|fire)\b.{0,12}\bnumber\b|\bnummer\b.{0,30}\b(?:polizei|feuerwehr|krankenwagen|rettung)|\b(?:polizei|feuerwehr|krankenwagen)\b.{0,20}\b(?:nummer|an)\b|\bn[uú]mero\b.{0,25}\b(?:policía|polícia|bomber\w+|ambul[aâ]ncia|vigili)",
    "timezone": r"\btime ?zones?\b|\bwhat time is it\b|\btime difference\b|\b(?:local|current) time\b|zeitzone|\bwie (?:spät|viel uhr)\b|zeitverschiebung|\bzeitunterschied|\bfuseaux? horaires?\b|\bquelle heure (?:est|il)\b"
    r"|\bdécalage horaire\b|\bfus[oi] orari|\bche or[ae] (?:è|sono)\b|\bfusos? horários?\b|\bque horas são\b|\bhuso horario\b|\bzona horaria\b|\bqué hora es\b|\bdiferencia horaria\b"
    r"|टाइम ?ज़?ज?ोन|समय क्षेत्र|कितने बजे|เขตเวลา|กี่โมง|โซนเวลา",
}
_TOPIC = {topic: re.compile(pattern) for topic, pattern in _ASK.items()}
# Amounts of money, visas, safety and symptoms need other sources; a fact must not look like an answer to them.
_OTHER = re.compile(
    r"exchange rate|convert|wechselkurs|umrechn|taux de change|tasso di cambio|cambio valuta|taxa de câmbio|cotação|tipo de cambio|विनिमय दर|อัตราแลกเปลี่ยน"
    r"|\bvisas?\b|\bvisum\b|\bvist[oi]\b|\bvisados?\b|वीज़ा|वीजा|วีซ่า|jet ?lag|जेट ?लैग|เจ็ต ?แล็ก|vaccin|impfung|vacina|vacuna|टीक|วัคซีน"
    r"|emergency (?:exit|visa|fund|room|passport)"
)

_ROWS: dict[str, tuple[str, ...]] = {
    # order: en, de, fr, it, pt, hi, es, th
    "currency": (
        "Currency: {a} ({b}).",
        "Währung: {a} ({b}).",
        "Monnaie : {a} ({b}).",
        "Valuta: {a} ({b}).",
        "Moeda: {a} ({b}).",
        "मुद्रा: {a} ({b})।",
        "Moneda: {a} ({b}).",
        "สกุลเงิน: {a} ({b})",
    ),
    "electricity": (
        "Electricity: {a} V, {b} Hz. Plug types: {c}.",
        "Strom: {a} V, {b} Hz. Steckertypen: {c}.",
        "Électricité : {a} V, {b} Hz. Types de prise : {c}.",
        "Elettricità: {a} V, {b} Hz. Tipi di spina: {c}.",
        "Eletricidade: {a} V, {b} Hz. Tipos de tomada: {c}.",
        "बिजली: {a} V, {b} Hz। प्लग के प्रकार: {c}।",
        "Electricidad: {a} V, {b} Hz. Tipos de enchufe: {c}.",
        "ไฟฟ้า: {a} V, {b} Hz ชนิดปลั๊ก: {c}",
    ),
    "two_grids": (
        "The frequency depends on the part of the country.",
        "Die Frequenz hängt vom Landesteil ab.",
        "La fréquence dépend de la partie du pays.",
        "La frequenza dipende dalla zona del paese.",
        "A frequência depende da parte do país.",
        "आवृत्ति देश के हिस्से पर निर्भर करती है।",
        "La frecuencia depende de la zona del país.",
        "ความถี่ขึ้นอยู่กับภูมิภาคของประเทศ",
    ),
    "tip_not_customary": (
        "Tipping is not customary.",
        "Trinkgeld ist nicht üblich.",
        "Le pourboire n'est pas d'usage.",
        "La mancia non è consueta.",
        "Não é costume dar gorjeta.",
        "टिप देने का रिवाज नहीं है।",
        "No se acostumbra dejar propina.",
        "โดยทั่วไปไม่มีธรรมเนียมให้ทิป",
    ),
    "tip_optional": (
        "Tipping is optional.",
        "Trinkgeld ist freiwillig.",
        "Le pourboire est facultatif.",
        "La mancia è facoltativa.",
        "A gorjeta é opcional.",
        "टिप देना वैकल्पिक है।",
        "La propina es opcional.",
        "การให้ทิปเป็นไปตามความสมัครใจ",
    ),
    "tip_expected": (
        "Tipping is common and expected.",
        "Trinkgeld ist üblich und wird erwartet.",
        "Le pourboire est courant et attendu.",
        "La mancia è comune e attesa.",
        "A gorjeta é comum e esperada.",
        "टिप देना आम है और इसकी उम्मीद की जाती है।",
        "La propina es habitual y se espera.",
        "การให้ทิปเป็นเรื่องปกติและเป็นที่คาดหวัง",
    ),
    "tip_percent": (
        "Usual in restaurants: {a}%.",
        "Im Restaurant üblich: {a} %.",
        "Usage au restaurant : {a} %.",
        "Al ristorante di solito: {a}%.",
        "Habitual em restaurantes: {a}%.",
        "रेस्तरां में आम तौर पर: {a}%।",
        "Habitual en restaurantes: {a} %.",
        "ในร้านอาหารโดยทั่วไป: {a}%",
    ),
    "service_included": (
        "Service is already included in the bill.",
        "Der Service ist in der Rechnung schon enthalten.",
        "Le service est déjà compris dans l'addition.",
        "Il servizio è già incluso nel conto.",
        "O serviço já está incluído na conta.",
        "सेवा शुल्क बिल में पहले से शामिल है।",
        "El servicio ya está incluido en la cuenta.",
        "ค่าบริการรวมอยู่ในบิลแล้ว",
    ),
    "service_sometimes": (
        "Some places add a service charge, so check the bill first.",
        "Manche Lokale berechnen eine Servicegebühr, also zuerst die Rechnung prüfen.",
        "Certains établissements ajoutent des frais de service : vérifiez d'abord l'addition.",
        "Alcuni locali aggiungono il servizio: controlla prima il conto.",
        "Alguns lugares cobram taxa de serviço; confira a conta antes.",
        "कुछ जगहें सेवा शुल्क जोड़ती हैं, इसलिए पहले बिल देखें।",
        "Algunos locales añaden un cargo por servicio; revisa antes la cuenta.",
        "บางร้านคิดค่าบริการเพิ่ม จึงควรดูบิลก่อน",
    ),
    "official": (
        "Official language: {a}.",
        "Amtssprache: {a}.",
        "Langue officielle : {a}.",
        "Lingua ufficiale: {a}.",
        "Língua oficial: {a}.",
        "आधिकारिक भाषा: {a}।",
        "Idioma oficial: {a}.",
        "ภาษาราชการ: {a}",
    ),
    "spoken": (
        "Widely spoken: {a}.",
        "Weit verbreitet: {a}.",
        "Largement parlé : {a}.",
        "Molto parlato: {a}.",
        "Muito falado: {a}.",
        "व्यापक रूप से बोली जाने वाली भाषा: {a}।",
        "Muy hablado: {a}.",
        "ภาษาที่ใช้กันแพร่หลาย: {a}",
    ),
    "regional": (
        "Some regions have further official languages.",
        "Einige Regionen haben weitere Amtssprachen.",
        "Certaines régions ont d'autres langues officielles.",
        "Alcune regioni hanno altre lingue ufficiali.",
        "Algumas regiões têm outras línguas oficiais.",
        "कुछ क्षेत्रों की अन्य आधिकारिक भाषाएँ भी हैं।",
        "Algunas regiones tienen otros idiomas oficiales.",
        "บางภูมิภาคมีภาษาราชการอื่นด้วย",
    ),
    "any": (
        "Emergency number: {a}.",
        "Notruf: {a}.",
        "Numéro d'urgence : {a}.",
        "Numero di emergenza: {a}.",
        "Número de emergência: {a}.",
        "आपातकालीन नंबर: {a}।",
        "Número de emergencias: {a}.",
        "หมายเลขฉุกเฉิน: {a}",
    ),
    "police": ("Police: {a}.", "Polizei: {a}.", "Police : {a}.", "Polizia: {a}.", "Polícia: {a}.", "पुलिस: {a}।", "Policía: {a}.", "ตำรวจ: {a}"),
    "ambulance": ("Ambulance: {a}.", "Rettungsdienst: {a}.", "Ambulance : {a}.", "Ambulanza: {a}.", "Ambulância: {a}.", "एम्बुलेंस: {a}।", "Ambulancia: {a}.", "รถพยาบาล: {a}"),
    "fire": ("Fire brigade: {a}.", "Feuerwehr: {a}.", "Pompiers : {a}.", "Vigili del fuoco: {a}.", "Bombeiros: {a}.", "दमकल: {a}।", "Bomberos: {a}.", "ดับเพลิง: {a}"),
    "tourist_police": (
        "Tourist police: {a}.",
        "Touristenpolizei: {a}.",
        "Police touristique : {a}.",
        "Polizia turistica: {a}.",
        "Polícia turística: {a}.",
        "पर्यटक पुलिस: {a}।",
        "Policía turística: {a}.",
        "ตำรวจท่องเที่ยว: {a}",
    ),
    "timezone": (
        "Local time now: {a}.",
        "Ortszeit jetzt: {a}.",
        "Heure locale actuelle : {a}.",
        "Ora locale adesso: {a}.",
        "Hora local agora: {a}.",
        "अभी स्थानीय समय: {a}।",
        "Hora local ahora: {a}.",
        "เวลาท้องถิ่นขณะนี้: {a}",
    ),
    "difference": (
        "Time difference between {a} and {b}: {c} h.",
        "Zeitunterschied zwischen {a} und {b}: {c} Std.",
        "Décalage horaire entre {a} et {b} : {c} h.",
        "Differenza di orario tra {a} e {b}: {c} h.",
        "Diferença de horário entre {a} e {b}: {c} h.",
        "{a} और {b} के बीच समय का अंतर: {c} घंटे।",
        "Diferencia horaria entre {a} y {b}: {c} h.",
        "เวลาต่างกันระหว่าง{a}กับ{b}: {c} ชั่วโมง",
    ),
    "plug_fits": (
        "Your plug type {a} is used there.",
        "Dein Steckertyp {a} wird dort verwendet.",
        "Ton type de prise {a} est utilisé là-bas.",
        "Il tuo tipo di spina {a} è usato lì.",
        "Seu tipo de tomada {a} é usado lá.",
        "आपका प्लग टाइप {a} वहाँ इस्तेमाल होता है।",
        "Tu tipo de enchufe {a} se usa allí.",
        "ปลั๊กชนิด {a} ของคุณใช้ที่นั่นได้",
    ),
    "plug_differs": (
        "Plug type {a} is not listed there, so you need an adapter.",
        "Der Steckertyp {a} ist dort nicht aufgeführt, du brauchst also einen Adapter.",
        "Le type de prise {a} n'y figure pas : il te faut un adaptateur.",
        "Il tipo di spina {a} non è previsto lì, quindi ti serve un adattatore.",
        "O tipo de tomada {a} não consta lá, então você precisa de um adaptador.",
        "प्लग टाइप {a} वहाँ सूची में नहीं है, इसलिए एडाप्टर चाहिए।",
        "El tipo de enchufe {a} no figura allí, así que necesitas un adaptador.",
        "ที่นั่นไม่มีปลั๊กชนิด {a} จึงต้องใช้อะแดปเตอร์",
    ),
    "volts_fit": (
        "Your device's {a} V covers this voltage.",
        "Die {a} V deines Geräts passen zu dieser Spannung.",
        "Les {a} V de ton appareil couvrent cette tension.",
        "I {a} V del tuo dispositivo coprono questa tensione.",
        "Os {a} V do seu aparelho cobrem essa voltagem.",
        "आपके उपकरण का {a} V इस वोल्टेज के लिए ठीक है।",
        "Los {a} V de tu aparato cubren este voltaje.",
        "{a} V ของอุปกรณ์คุณรองรับแรงดันไฟนี้",
    ),
    "volts_differ": (
        "Your device's {a} V does not cover this voltage. Don't plug it in without a suitable transformer.",
        "Die {a} V deines Geräts decken diese Spannung nicht ab. Schließ es nicht ohne passenden Transformator an.",
        "Les {a} V de ton appareil ne couvrent pas cette tension. Ne le branche pas sans transformateur adapté.",
        "I {a} V del tuo dispositivo non coprono questa tensione. Non collegarlo senza un trasformatore adatto.",
        "Os {a} V do seu aparelho não cobrem essa voltagem. Não ligue sem um transformador adequado.",
        "आपके उपकरण का {a} V इस वोल्टेज के लिए ठीक नहीं है। सही ट्रांसफ़ॉर्मर के बिना इसे न लगाएँ।",
        "Los {a} V de tu aparato no cubren este voltaje. No lo enchufes sin un transformador adecuado.",
        "{a} V ของอุปกรณ์คุณไม่รองรับแรงดันไฟนี้ อย่าเสียบโดยไม่มีหม้อแปลงที่เหมาะสม",
    ),
    "check_device": (
        "Compare this with the voltage and plug type printed on your device.",
        "Vergleiche das mit Spannung und Steckertyp auf deinem Gerät.",
        "Compare avec la tension et le type de prise indiqués sur ton appareil.",
        "Confronta con la tensione e il tipo di spina indicati sul tuo dispositivo.",
        "Compare com a voltagem e o tipo de tomada indicados no seu aparelho.",
        "इसे अपने उपकरण पर लिखे वोल्टेज और प्लग टाइप से मिलाएँ।",
        "Compáralo con el voltaje y el tipo de enchufe indicados en tu aparato.",
        "เทียบกับแรงดันไฟและชนิดปลั๊กที่ระบุบนอุปกรณ์ของคุณ",
    ),
    "languages_limit": (
        "I have no verified information on how well other languages are understood.",
        "Wie gut andere Sprachen verstanden werden, weiß ich nicht aus geprüfter Quelle.",
        "Je n'ai pas d'information vérifiée sur la compréhension d'autres langues.",
        "Non ho informazioni verificate su quanto siano capite altre lingue.",
        "Não tenho informação verificada sobre o quanto outras línguas são entendidas.",
        "दूसरी भाषाएँ कितनी समझी जाती हैं, इस पर मेरे पास सत्यापित जानकारी नहीं है।",
        "No tengo información verificada sobre cuánto se entienden otros idiomas.",
        "ไม่มีข้อมูลที่ตรวจสอบแล้วว่าคนที่นั่นเข้าใจภาษาอื่นมากแค่ไหน",
    ),
    "rest_open": (
        "I have no verified source for the other part of your question.",
        "Für den anderen Teil deiner Frage habe ich keine geprüfte Quelle.",
        "Je n'ai pas de source vérifiée pour l'autre partie de ta question.",
        "Non ho una fonte verificata per l'altra parte della tua domanda.",
        "Não tenho fonte verificada para a outra parte da sua pergunta.",
        "आपके सवाल के दूसरे हिस्से के लिए मेरे पास सत्यापित स्रोत नहीं है।",
        "No tengo una fuente verificada para la otra parte de tu pregunta.",
        "ไม่มีแหล่งข้อมูลที่ตรวจสอบแล้วสำหรับอีกส่วนของคำถาม",
    ),
    "source": (
        "Source: {a} (checked {b})",
        "Quelle: {a} (geprüft {b})",
        "Source : {a} (vérifié le {b})",
        "Fonte: {a} (verificato il {b})",
        "Fonte: {a} (verificado em {b})",
        "स्रोत: {a} (जाँच: {b})",
        "Fuente: {a} (comprobado el {b})",
        "แหล่งที่มา: {a} (ตรวจสอบ {b})",
    ),
    "missing": (
        "I don't have a verified answer on this for {a}, so I won't guess. Please check an official source.",
        "Dazu habe ich für {a} keine geprüfte Angabe und rate nicht. Bitte schau bei einer offiziellen Stelle nach.",
        "Je n'ai pas d'information vérifiée à ce sujet pour {a} et je ne veux pas deviner. Consulte une source officielle.",
        "Non ho un'informazione verificata su questo per {a} e non voglio tirare a indovinare. Controlla una fonte ufficiale.",
        "Não tenho informação verificada sobre isso para {a} e não vou adivinhar. Consulte uma fonte oficial.",
        "{a} के लिए इस बारे में मेरे पास सत्यापित जानकारी नहीं है, इसलिए अंदाज़ा नहीं लगाऊँगा। कृपया आधिकारिक स्रोत देखें।",
        "No tengo información verificada sobre esto para {a} y no quiero adivinar. Consulta una fuente oficial.",
        "ไม่มีข้อมูลที่ตรวจสอบแล้วในเรื่องนี้สำหรับ{a} จึงไม่ขอเดา กรุณาตรวจสอบกับแหล่งข้อมูลทางการ",
    ),
    "which_country": ("For which country?", "Für welches Land?", "Pour quel pays ?", "Per quale paese?", "Para qual país?", "किस देश के लिए?", "¿Para qué país?", "ประเทศไหน"),
}


def say(key: str, language: str, **values: object) -> str:
    return _ROWS[key][LANGUAGES.index(language)].format(**values)


def asked_topics(message: str) -> list[str]:
    """Fact topics the message asks about; none when it is about something the facts cannot settle."""
    text = message.casefold()
    return [] if _OTHER.search(text) else [topic for topic in TOPICS if _TOPIC[topic].search(text)]


def _name(table: str, code: str, language: str) -> str:
    return names()[table][code][LANGUAGES.index(language)]


def _time(zone: str, now: datetime) -> str:
    local = now.astimezone(ZoneInfo(zone))
    offset = local.strftime("%z")
    return f"{local:%H:%M} (UTC{offset[:3]}{'' if offset.endswith('00') else ':' + offset[3:]})"


def fact_sentence(fact: Fact, language: str, now: datetime | None = None) -> str:
    """The fact in words. Every number and name is taken from its value."""
    value, parts = fact.value, []
    if fact.topic == "currency":
        parts = [say("currency", language, a=_name("currencies", value["code"], language), b=value["code"])]
    elif fact.topic == "electricity":
        parts = [say("electricity", language, a=value["voltage"], b="/".join(map(str, value["frequency"])), c=", ".join(value["plugs"]))]
        if len(value["frequency"]) > 1:
            parts.append(say("two_grids", language))
    elif fact.topic == "tipping":
        parts = [say(f"tip_{value['custom']}", language)]
        if value.get("percent"):
            parts.append(say("tip_percent", language, a="–".join(map(str, sorted(set(value["percent"]))))))
        if value.get("service_charge"):
            parts.append(say(f"service_{value['service_charge']}", language))
    elif fact.topic == "languages":
        parts = [
            say(key, language, a=", ".join(_name("spoken", code, language) for code in value[field]))
            for key, field in (("official", "official"), ("spoken", "widely_spoken"))
            if value.get(field)
        ]
        if value.get("regional"):
            parts.append(say("regional", language))
    elif fact.topic == "emergency":
        parts = [say(key, language, a=", ".join(value[key])) for key in ("any", "police", "ambulance", "fire", "tourist_police") if value.get(key)]
    else:
        moment, zones = now or datetime.now(UTC), value["zones"]
        parts = [say("timezone", language, a="; ".join((f"{zone.rpartition('/')[2].replace('_', ' ')} " if len(zones) > 1 else "") + _time(zone, moment) for zone in zones))]
    return " ".join(parts)


def names_place(text: str, names: Iterable[str]) -> bool:
    folded = plain(text)
    return any(re.search(rf"(?<!\w){re.escape(plain(name))}(?!\w)" if plain(name).isascii() else re.escape(plain(name)), folded) for name in names)


def region_country(store: FactStore | None, message: str) -> str | None:
    """Country of a region named in the message, such as Wales or Dubai. "London, Ontario" is not that London."""
    for country, regions in (store.regions() if store else {}).items():
        if any(names_place(message, [name]) and not stated_region(message, name) for name in regions):
            return country
    return None


def regions_of(facts: Sequence[Fact], message: str, place: Place | None) -> set[str]:
    """Regions with a fact that are meant: the one the resolved place lies in, else every one the message names."""
    regional = [fact for fact in facts if fact.region]
    if place:
        here = {
            fact.region
            for fact in regional
            if names_place(f"{place.name} ; {place.region or ''}", (fact.region_names or {}).values())
            or fact.region_area
            and fact.region_area[0] <= place.latitude <= fact.region_area[2]
            and fact.region_area[1] <= place.longitude <= fact.region_area[3]
        }
        if here:
            return here  # type: ignore[return-value]
    return {fact.region for fact in regional if names_place(message, (fact.region_names or {}).values())}  # type: ignore[misc]


# Words of the questions above that belong to one language, for messages too short to tell otherwise.
_WORDS: dict[str, str] = {
    "en": r"\btip(?:ping|s)?\b|\bplug|\bsocket|\bcurrency\b|\blanguage|\bemergency\b|\btime\b|\bpeople\b|\bnumber\b",
    "de": r"trinkgeld|steckdose|\bstecker|spannung|adapter für|währung|sprache|spricht|notruf|notfall|zeitzone|\bspät\b|uhrzeit|\bmuss\b|\bbrauche",
    "fr": r"pourboire|\bprises?\b|monnaie|\blangues?\b|urgence|fuseau|\bheure\b|\bparle|\bquel",
    "it": r"\bmanc[ei]|\bpres[ae]\b|\bspin[ae]\b|\bvaluta\b|\blingu[ae]\b|\bemergenz|\bfuso orario\b|\bche or[ae]\b|\bquale\b|\bsi\b|\bnumero di\b",
    "pt": r"gorjeta|\btomada|\bmoeda\b|\blínguas?\b|emergência|\bhorári|\bhoras\b|\bfala[mr]?\b|\bdevo\b|\bpreciso\b",
    "es": r"[¿¡]|propina|enchufe|\bmoneda\b|\bemergencias\b|\bhorari[ao]\b|\bhay\b|\bcuál\b",
}


def topic_language(message: str) -> str | None:
    """Language shown by the topic words themselves; ``None`` when two languages fit equally well."""
    text = message.casefold()
    scores = sorted(((len(re.findall(pattern, text)), language) for language, pattern in _WORDS.items()), reverse=True)
    return scores[0][1] if scores[0][0] > scores[1][0] else None


def _device(value: dict[str, Any], message: str, language: str) -> str:
    """Compares only what the user wrote about the device. Anything else is left to the user to check."""
    said = []
    if volts := re.search(r"\b(\d{3})(?:\s?(?:-|–|to|bis|à|a|/)\s?(\d{3}))?\s?(?:V\b|volts?\b|Volt\b)", message):
        low, high = int(volts[1]), int(volts[2] or volts[1])
        # Mains voltage is allowed to vary by ten percent, so 220 V and 230 V are the same thing for a device.
        fits = low * 0.9 <= value["voltage"] <= high * 1.1
        said.append(say("volts_fit" if fits else "volts_differ", language, a=f"{low}–{high}" if volts[2] else low))
    if plug := re.search(r"\b(?:type|typ|tipo|टाइप|ชนิด)[ -]?([A-O])\b", message, re.IGNORECASE):
        letter = plug[1].upper()
        said.append(say("plug_fits" if letter in value["plugs"] else "plug_differs", language, a=letter))
    return " ".join(said) or say("check_device", language)


def time_difference(first: Fact, second: Fact, language: str, now: datetime | None = None) -> str | None:
    """Only between two countries with one time zone each."""
    if len(first.value["zones"]) != 1 or len(second.value["zones"]) != 1:
        return None
    moment = now or datetime.now(UTC)
    ahead, behind = (moment.astimezone(ZoneInfo(fact.value["zones"][0])).utcoffset() for fact in (first, second))
    minutes = abs(int((ahead - behind).total_seconds() // 60))  # type: ignore[operator]
    hours = f"{minutes // 60}" + (f":{minutes % 60:02d}" if minutes % 60 else "")
    return say("difference", language, a=_where(first, language), b=_where(second, language), c=hours)


def _where(fact: Fact, language: str) -> str:
    return (fact.region_names or {}).get(language) or country_name(fact.country, language) if fact.region else country_name(fact.country, language)


def fact_line(fact: Fact, language: str, now: datetime | None = None) -> str:
    return f"{_where(fact, language)}: {fact_sentence(fact, language, now)}"


def fact_answer(
    store: FactStore | None, topic: str, country: str, language: str, *, place: Place | None = None, message: str = "", indirect: bool = False, now: datetime | None = None
) -> tuple[str, list[Fact]]:
    """Text and the facts it rests on. ``indirect``: asked in other words, such as "will they understand me?".

    A regional fact replaces the national one for places in that region and is never stretched to the rest of the country.
    """
    facts = (store.find(country, topic) if store else None) or []
    national = [fact for fact in facts if fact.region is None]
    regions = regions_of(facts, message, place)
    if regions:
        chosen = [fact for fact in facts if fact.region in regions]
    elif place:
        chosen = national
    else:
        chosen = facts
    if not chosen:
        return say("missing", language, a=place.label(language) if place else country_name(country, language)), []
    lines = [fact_line(fact, language, now) for fact in chosen]
    if topic == "electricity":
        lines.append(_device(chosen[0].value, message, language))
    if topic == "languages" and indirect and not any(fact.value.get("widely_spoken") for fact in chosen):
        lines.append(say("languages_limit", language))
    # One line per source, however many facts share it.
    seen = {fact.sources[0].url: say("source", language, a=f"{fact.sources[0].authority}, {fact.sources[0].url}", b=fact.verified_on.isoformat()) for fact in chosen}
    return "\n".join([*lines, *seen.values()]), chosen
