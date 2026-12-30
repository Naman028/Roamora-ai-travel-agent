"""Fixed sentences of the trip planner in the chat, and how a trip's length is read. Not reviewed by fluent speakers yet."""

from __future__ import annotations

import re

LANGUAGES = ("en", "de", "fr", "it", "pt", "hi", "es", "th")
MAX_DAYS = 14

_TEXT: dict[str, tuple[str, ...]] = {
    "trip": (
        "Here is a draft for {city}, {days} days. Tell me what to change.",
        "Hier ist ein Entwurf für {city}, {days} Tage. Sag mir, was ich ändern soll.",
        "Voici une ébauche pour {city}, {days} jours. Dis-moi ce que je dois changer.",
        "Ecco una bozza per {city}, {days} giorni. Dimmi che cosa cambiare.",
        "Aqui está um rascunho para {city}, {days} dias. Diga o que devo mudar.",
        "{city} के लिए {days} दिन की एक रूपरेखा। बताइए, क्या बदलना है।",
        "Aquí tienes un borrador para {city}, {days} días. Dime qué cambio.",
        "นี่คือร่างแผนเที่ยว {city} {days} วัน อยากให้แก้ตรงไหนบอกได้เลย",
    ),
    "trip_day": (
        "Here is a draft for one day in {city}. Tell me what to change.",
        "Hier ist ein Entwurf für einen Tag in {city}. Sag mir, was ich ändern soll.",
        "Voici une ébauche pour une journée à {city}. Dis-moi ce que je dois changer.",
        "Ecco una bozza per un giorno a {city}. Dimmi che cosa cambiare.",
        "Aqui está um rascunho para um dia em {city}. Diga o que devo mudar.",
        "{city} में एक दिन की रूपरेखा। बताइए, क्या बदलना है।",
        "Aquí tienes un borrador para un día en {city}. Dime qué cambio.",
        "นี่คือร่างแผนเที่ยว {city} หนึ่งวัน อยากให้แก้ตรงไหนบอกได้เลย",
    ),
    "sample": (
        "The places are samples, because no place search is connected here.",
        "Die Orte sind Beispiele, weil hier keine Ortssuche angeschlossen ist.",
        "Les lieux sont des exemples, car aucune recherche de lieux n'est connectée ici.",
        "I luoghi sono esempi, perché qui non è collegata una ricerca di luoghi.",
        "Os lugares são exemplos, porque aqui não há busca de lugares conectada.",
        "ये जगहें केवल नमूने हैं, क्योंकि यहाँ जगहों की खोज जुड़ी नहीं है।",
        "Los lugares son ejemplos, porque aquí no hay una búsqueda de lugares conectada.",
        "สถานที่เป็นเพียงตัวอย่าง เพราะยังไม่ได้เชื่อมต่อการค้นหาสถานที่",
    ),
    "ask_days": (
        "How many days do you want to spend in {city}?",
        "Wie viele Tage möchtest du in {city} verbringen?",
        "Combien de jours veux-tu passer à {city} ?",
        "Quanti giorni vuoi passare a {city}?",
        "Quantos dias você quer passar em {city}?",
        "आप {city} में कितने दिन रहना चाहते हैं?",
        "¿Cuántos días quieres pasar en {city}?",
        "อยากอยู่ที่ {city} กี่วัน",
    ),
    "too_long": (
        "I can plan 1 to 14 days at a time. How many of them should I plan?",
        "Ich kann 1 bis 14 Tage auf einmal planen. Wie viele soll ich planen?",
        "Je peux planifier de 1 à 14 jours à la fois. Combien dois-je en planifier ?",
        "Posso pianificare da 1 a 14 giorni alla volta. Quanti ne pianifico?",
        "Posso planejar de 1 a 14 dias por vez. Quantos devo planejar?",
        "मैं एक बार में 1 से 14 दिन की योजना बना सकता हूँ। कितने दिन की बनाऊँ?",
        "Puedo planificar de 1 a 14 días a la vez. ¿Cuántos planifico?",
        "วางแผนได้ครั้งละ 1 ถึง 14 วัน อยากให้วางกี่วัน",
    ),
    "no_places": (
        "I can't reach the place search for {city} right now. Please try again in a minute.",
        "Ich erreiche die Ortssuche für {city} gerade nicht. Bitte versuch es in einer Minute noch einmal.",
        "La recherche de lieux pour {city} ne répond pas pour l'instant. Réessaie dans une minute.",
        "La ricerca dei luoghi per {city} non risponde in questo momento. Riprova tra un minuto.",
        "A busca de lugares para {city} não responde agora. Tente de novo em um minuto.",
        "{city} की जगहों की खोज अभी नहीं हो पा रही। एक मिनट में फिर कोशिश करें।",
        "La búsqueda de lugares para {city} no responde ahora. Inténtalo de nuevo en un minuto.",
        "ตอนนี้ค้นหาสถานที่ใน {city} ไม่ได้ ลองใหม่ในอีกหนึ่งนาที",
    ),
    "sights": (
        "Well-known places in {city}:",
        "Bekannte Orte in {city}:",
        "Lieux connus à {city} :",
        "Luoghi famosi a {city}:",
        "Lugares conhecidos em {city}:",
        "{city} की जानी-मानी जगहें:",
        "Lugares conocidos en {city}:",
        "สถานที่ที่เป็นที่รู้จักใน {city}:",
    ),
    "food": (
        "Places to eat in {city} from the map. I can't rate them:",
        "Restaurants und Cafés in {city} aus der Karte. Bewerten kann ich sie nicht:",
        "Où manger à {city}, d'après la carte. Je ne peux pas les noter :",
        "Dove mangiare a {city}, dalla mappa. Non posso valutarli:",
        "Onde comer em {city}, segundo o mapa. Não posso avaliá-los:",
        "नक्शे के अनुसार {city} में खाने की जगहें। मैं इनकी रेटिंग नहीं दे सकता:",
        "Dónde comer en {city}, según el mapa. No puedo valorarlos:",
        "ร้านอาหารใน {city} จากแผนที่ แต่ให้คะแนนไม่ได้:",
    ),
    "changed": ("Done.", "Erledigt.", "C'est fait.", "Fatto.", "Pronto.", "हो गया।", "Hecho.", "เรียบร้อย"),
    "same": (
        "That changes nothing in your plan.",
        "Das ändert nichts an deinem Plan.",
        "Cela ne change rien à ton programme.",
        "Questo non cambia nulla nel tuo piano.",
        "Isso não muda nada no seu plano.",
        "इससे आपकी योजना में कुछ नहीं बदलता।",
        "Eso no cambia nada en tu plan.",
        "แผนยังเหมือนเดิม",
    ),
    "budget_now": (
        "Budget: {amount} euros.",
        "Budget: {amount} Euro.",
        "Budget : {amount} euros.",
        "Budget: {amount} euro.",
        "Orçamento: {amount} euros.",
        "बजट: {amount} यूरो।",
        "Presupuesto: {amount} euros.",
        "งบประมาณ: {amount} ยูโร",
    ),
    "removed": (
        "Removed: {names}.",
        "Entfernt: {names}.",
        "Retiré : {names}.",
        "Tolto: {names}.",
        "Removido: {names}.",
        "हटाया गया: {names}।",
        "Quitado: {names}.",
        "นำออก: {names}",
    ),
    "added": ("Added: {names}.", "Neu: {names}.", "Ajouté : {names}.", "Aggiunto: {names}.", "Adicionado: {names}.", "जोड़ा गया: {names}।", "Añadido: {names}.", "เพิ่ม: {names}"),
    "moved": (
        "Moved to another day: {names}.",
        "Auf einen anderen Tag verschoben: {names}.",
        "Déplacé à un autre jour : {names}.",
        "Spostato a un altro giorno: {names}.",
        "Movido para outro dia: {names}.",
        "दूसरे दिन पर रखा गया: {names}।",
        "Movido a otro día: {names}.",
        "ย้ายไปวันอื่น: {names}",
    ),
    "undated": (
        "No dates given: opening times and weather are not checked.",
        "Ohne Reisedaten sind Öffnungszeiten und Wetter nicht geprüft.",
        "Sans dates, les horaires d'ouverture et la météo ne sont pas vérifiés.",
        "Senza date, orari di apertura e meteo non sono controllati.",
        "Sem datas, os horários de abertura e o tempo não foram verificados.",
        "तारीखें नहीं दी गईं: खुलने का समय और मौसम जाँचे नहीं गए।",
        "Sin fechas, los horarios de apertura y el tiempo no están comprobados.",
        "ไม่ได้ระบุวันที่ จึงยังไม่ได้ตรวจเวลาเปิดและสภาพอากาศ",
    ),
    "hours_unknown": (
        "Opening times are not known for: {names}.",
        "Öffnungszeiten unbekannt: {names}.",
        "Horaires inconnus pour : {names}.",
        "Orari non noti per: {names}.",
        "Horários desconhecidos para: {names}.",
        "इनके खुलने का समय ज्ञात नहीं: {names}।",
        "Horarios desconocidos de: {names}.",
        "ไม่ทราบเวลาเปิดของ: {names}",
    ),
    "costs_unknown": (
        "Prices of the places are not known, so the budget is not checked against them.",
        "Die Preise der Orte sind nicht bekannt, deshalb ist das Budget nicht damit verglichen.",
        "Les prix des lieux ne sont pas connus, le budget n'est donc pas comparé.",
        "I prezzi dei luoghi non sono noti, quindi il budget non è confrontato.",
        "Os preços dos lugares não são conhecidos, então o orçamento não foi comparado.",
        "जगहों की कीमतें ज्ञात नहीं हैं, इसलिए बजट से तुलना नहीं हुई।",
        "No se conocen los precios de los lugares, así que el presupuesto no se ha comparado.",
        "ไม่ทราบราคาของสถานที่ จึงยังไม่ได้เทียบกับงบ",
    ),
    "other_currency": (
        "The planner can only count in euros, so it did not use your budget in {currency}.",
        "Der Planer rechnet nur in Euro, dein Budget in {currency} ist deshalb nicht berücksichtigt.",
        "Le planificateur ne compte qu'en euros, ton budget en {currency} n'est donc pas pris en compte.",
        "Il pianificatore calcola solo in euro, quindi il budget in {currency} non è considerato.",
        "O planejador só calcula em euros, então o orçamento em {currency} não foi usado.",
        "योजना केवल यूरो में हिसाब करती है, इसलिए {currency} में आपका बजट शामिल नहीं हुआ।",
        "El planificador solo calcula en euros, así que no ha usado tu presupuesto en {currency}.",
        "ระบบคำนวณเป็นยูโรเท่านั้น จึงยังไม่ได้ใช้งบที่เป็น {currency}",
    ),
    "one_city": (
        "I can plan one city at a time, not all of {place}. Which city should I plan?",
        "Ich kann immer nur eine Stadt planen, nicht ganz {place}. Welche Stadt soll ich planen?",
        "Je ne peux planifier qu'une ville à la fois, pas tout le pays ({place}). Quelle ville dois-je planifier ?",
        "Posso pianificare una città alla volta, non tutto il paese ({place}). Quale città pianifico?",
        "Só consigo planejar uma cidade por vez, não o país todo ({place}). Qual cidade devo planejar?",
        "मैं एक बार में एक ही शहर की योजना बना सकता हूँ, पूरे देश ({place}) की नहीं। किस शहर की बनाऊँ?",
        "Solo puedo planificar una ciudad a la vez, no todo el país ({place}). ¿Qué ciudad planifico?",
        "วางแผนได้ครั้งละหนึ่งเมือง ไม่ใช่ทั้งประเทศ ({place}) อยากให้วางแผนเมืองไหน",
    ),
    "one_of_cities": (
        "I can plan one city at a time, not {place} together. Which one should I plan, and for how many days?",
        "Ich kann immer nur eine Stadt planen, nicht {place} zusammen. Welche soll ich planen, und wie viele Tage?",
        "Je ne peux planifier qu'une ville à la fois, pas {place} ensemble. Laquelle dois-je planifier, et pour combien de jours ?",
        "Posso pianificare una città alla volta, non {place} insieme. Quale pianifico, e per quanti giorni?",
        "Só consigo planejar uma cidade por vez, não {place} juntas. Qual devo planejar, e por quantos dias?",
        "मैं एक बार में एक ही शहर की योजना बना सकता हूँ, {place} की एक साथ नहीं। किसकी बनाऊँ, और कितने दिन की?",
        "Solo puedo planificar una ciudad a la vez, no {place} juntas. ¿Cuál planifico, y para cuántos días?",
        "วางแผนได้ครั้งละหนึ่งเมือง ไม่ใช่ {place} พร้อมกัน อยากให้วางเมืองไหน และกี่วัน",
    ),
    "still_one_city": (
        "I still need one city for this trip. Name one, or ask me something else first; I keep your request.",
        "Für diese Reise brauche ich noch eine Stadt. Nenn mir eine oder frag zuerst etwas anderes, ich merke mir deine Anfrage.",
        "Il me faut encore une ville pour ce voyage. Donne-m'en une ou pose d'abord une autre question, je garde ta demande.",
        "Per questo viaggio mi serve ancora una città. Dimmene una o chiedi prima altro, tengo la tua richiesta.",
        "Ainda preciso de uma cidade para esta viagem. Diga uma ou pergunte outra coisa antes, eu guardo o seu pedido.",
        "इस यात्रा के लिए मुझे अभी एक शहर चाहिए। एक शहर बताइए, या पहले कुछ और पूछिए; आपका अनुरोध मुझे याद रहेगा।",
        "Para este viaje todavía necesito una ciudad. Dime una o pregunta antes otra cosa, guardo tu petición.",
        "ทริปนี้ยังต้องระบุหนึ่งเมือง บอกชื่อเมืองมา หรือถามเรื่องอื่นก่อนก็ได้ คำขอเดิมยังเก็บไว้",
    ),
    "draft_kept": (
        'Your trip request for {place} is still open. Say "continue the trip" when you want to go on.',
        "Deine Reiseanfrage für {place} ist noch offen. Schreib „Reise weiterplanen“, wenn es weitergehen soll.",
        "Ta demande de voyage pour {place} reste ouverte. Écris « continuer le voyage » pour la reprendre.",
        'La tua richiesta di viaggio per {place} è ancora aperta. Scrivi "continua il viaggio" per riprenderla.',
        'Seu pedido de viagem para {place} continua aberto. Escreva "continuar a viagem" para retomar.',
        "{place} की यात्रा का आपका अनुरोध अभी खुला है। आगे बढ़ने के लिए लिखें: यात्रा जारी रखें।",
        'Tu petición de viaje para {place} sigue abierta. Escribe "continuar el viaje" para seguir.',
        "คำขอทริป {place} ยังเปิดอยู่ พิมพ์ว่า วางแผนทริปต่อ เมื่ออยากทำต่อ",
    ),
    "switch_city": (
        "Should I plan {city} instead of {old}? I would keep: {kept}. Say yes, or tell me other days or another budget.",
        "Soll ich {city} statt {old} planen? Ich würde übernehmen: {kept}. Sag ja, oder nenn mir andere Tage oder ein anderes Budget.",
        "Dois-je planifier {city} à la place de {old} ? Je garderais : {kept}. Dis oui, ou donne-moi d'autres jours ou un autre budget.",
        "Pianifico {city} al posto di {old}? Terrei: {kept}. Dimmi sì, oppure altri giorni o un altro budget.",
        "Devo planejar {city} em vez de {old}? Eu manteria: {kept}. Diga sim, ou outros dias ou outro orçamento.",
        "क्या {old} की जगह {city} की योजना बनाऊँ? यह वही रहेगा: {kept}। हाँ कहिए, या दूसरे दिन या बजट बताइए।",
        "¿Planifico {city} en lugar de {old}? Mantendría: {kept}. Di sí, o dime otros días u otro presupuesto.",
        "ให้วางแผน {city} แทน {old} ไหม จะคงไว้: {kept} ตอบว่าใช่ หรือบอกจำนวนวันหรืองบใหม่",
    ),
    "days": ("{days} days", "{days} Tage", "{days} jours", "{days} giorni", "{days} dias", "{days} दिन", "{days} días", "{days} วัน"),
    "rest_day": ("Free day", "Freier Tag", "Journée libre", "Giorno libero", "Dia livre", "आराम का दिन", "Día libre", "วันพักผ่อน"),
    "trip_kept": (
        "All right, {city} stays as it is.",
        "Gut, {city} bleibt, wie es ist.",
        "D'accord, {city} reste comme prévu.",
        "Va bene, {city} resta com'è.",
        "Tudo bem, {city} fica como está.",
        "ठीक है, {city} की योजना वैसी ही रहेगी।",
        "De acuerdo, {city} se queda como está.",
        "ได้ แผน {city} ยังเหมือนเดิม",
    ),
    "app": (
        "I can't use the buttons or screens of the app for you, so nothing was changed. I can change the plan itself: tell me the day and what should be different.",
        "Die Knöpfe und Ansichten der App kann ich nicht für dich bedienen, es wurde nichts geändert. Den Plan selbst kann ich ändern: Sag mir den Tag und was anders sein soll.",
        "Je ne peux pas utiliser les boutons ou les écrans de l'application à ta place, rien n'a été modifié. Je peux modifier le programme : dis-moi le jour et ce qui doit changer.",
        "Non posso usare i pulsanti o le schermate dell'app al posto tuo, quindi non è cambiato nulla. Posso cambiare il piano: dimmi il giorno e che cosa modificare.",
        "Não consigo usar os botões ou as telas do aplicativo por você, então nada foi alterado. Posso mudar o plano: diga o dia e o que deve ser diferente.",
        "मैं आपके लिए ऐप के बटन या स्क्रीन नहीं चला सकता, इसलिए कुछ नहीं बदला। योजना मैं बदल सकता हूँ: दिन और बदलाव बताइए।",
        "No puedo usar los botones ni las pantallas de la aplicación por ti, así que no ha cambiado nada. Sí puedo cambiar el plan: dime el día y qué debe ser distinto.",
        "กดปุ่มหรือเปิดหน้าจอของแอปแทนไม่ได้ จึงไม่มีอะไรเปลี่ยน แต่แก้แผนให้ได้ บอกวันและสิ่งที่อยากเปลี่ยนมา",
    ),
    "not_live": (
        "I can't check current opening times, admission or prices for {place}, so I won't guess. Please look at an official website before you go.",
        "Aktuelle Öffnungszeiten, Eintritt oder Preise für {place} kann ich nicht prüfen und rate deshalb nicht. Bitte schau vorher auf die offizielle Website.",
        "Je ne peux pas vérifier les horaires, l'entrée ou les prix actuels pour {place}, donc je ne devine pas. Consulte le site officiel avant d'y aller.",
        "Non posso verificare orari, ingresso o prezzi attuali per {place}, quindi non tiro a indovinare. Controlla il sito ufficiale prima di andare.",
        "Não consigo verificar horários, entrada ou preços atuais de {place}, então não vou adivinhar. Consulte o site oficial antes de ir.",
        "{place} के मौजूदा खुलने का समय, प्रवेश शुल्क या दाम मैं जाँच नहीं सकता, इसलिए अंदाज़ा नहीं लगाऊँगा। जाने से पहले आधिकारिक वेबसाइट देखें।",
        "No puedo comprobar el horario, la entrada ni los precios actuales de {place}, así que no voy a adivinar. Mira su web oficial antes de ir.",
        "ตรวจสอบเวลาเปิด ค่าเข้า หรือราคาปัจจุบันของ {place} ไม่ได้ จึงไม่ขอเดา กรุณาดูเว็บไซต์ทางการก่อนไป",
    ),
    "that": ("that", "das", "cela", "questo", "isso", "उस जगह", "eso", "เรื่องนี้"),
    "empty_days": (
        "I found no more places for day {names}.",
        "Für Tag {names} habe ich keine weiteren Orte gefunden.",
        "Je n'ai pas trouvé d'autres lieux pour le jour {names}.",
        "Non ho trovato altri luoghi per il giorno {names}.",
        "Não encontrei mais lugares para o dia {names}.",
        "दिन {names} के लिए और जगहें नहीं मिलीं।",
        "No he encontrado más lugares para el día {names}.",
        "ไม่พบสถานที่เพิ่มสำหรับวันที่ {names} ของทริป",
    ),
    "estimates": (
        "Visit lengths and travel times are estimates.",
        "Besuchsdauer und Wege sind geschätzt.",
        "Les durées de visite et de trajet sont estimées.",
        "Durata delle visite e spostamenti sono stimati.",
        "A duração das visitas e dos trajetos é estimada.",
        "घूमने और रास्ते का समय अनुमानित है।",
        "La duración de las visitas y los trayectos es estimada.",
        "เวลาเที่ยวและเวลาเดินทางเป็นค่าประมาณ",
    ),
}


def say(key: str, language: str, **values: object) -> str:
    return _TEXT[key][LANGUAGES.index(language) if language in LANGUAGES else 0].format(**values)


_NUMBERS = {
    word: value
    for value, words in enumerate(
        (
            "one ein eine einen eintägige un une uno una um uma एक หนึ่ง",
            "two zwei deux due dois duas दो dos สอง",
            "three drei trois tre três tres तीन สาม",
            "four vier quatre quattro quatro चार cuatro สี่",
            "five fünf cinq cinque cinco पाँच पांच ห้า",
            "six sechs sei seis छह छः หก",
            "seven sieben sept sette sete सात siete เจ็ด",
            "eight acht huit otto oito आठ ocho แปด",
            "nine neun neuf nove नौ nueve เก้า",
            "ten zehn dix dieci dez दस diez สิบ",
        ),
        1,
    )
    for word in words.split()
}
_NUMBER = rf"(?P<n>\d{{1,3}}|{'|'.join(sorted(_NUMBERS, key=len, reverse=True))})"
_DAYS = re.compile(
    rf"(?<![\w.,]){_NUMBER}[\s-]*(?:(?:full|whole|ganze|jours?|giornate)\s+)?(?:days?|tage?n?\b|tägig|jours?|journées?|giorn[oi]|d[ií]as?|दिन|दिवस|วัน)", re.IGNORECASE
)
_NIGHTS = re.compile(rf"(?<![\w.,]){_NUMBER}[\s-]*(?:nights?|nächte?n?|nuits?|nott[ei]|noites?|noches?|रात|คืน)", re.IGNORECASE)
_WEEKS = re.compile(rf"(?<![\w.,]){_NUMBER}[\s-]*(?:weeks?|wochen?|semaines?|settiman[ae]|semanas?|हफ़्त|हफ्त|सप्ताह(?!ांत)|สัปดาห์|อาทิตย์)", re.IGNORECASE)
_A_WEEK = re.compile(r"(?<!\w)(?:a|for the) week\b", re.IGNORECASE)
_WEEKEND = re.compile(r"weekend|wochenende|week-end|fine settimana|fim de semana|fin de semana|सप्ताहांत|वीकेंड|สุดสัปดาห์", re.IGNORECASE)


def _value(match: re.Match[str]) -> int:
    number = match["n"].casefold()
    return int(number) if number.isdigit() else _NUMBERS[number]


def trip_days(message: str) -> int | None:
    """How long a trip the user asks for. Three nights are four days."""
    if match := _DAYS.search(message):
        return _value(match)
    if match := _NIGHTS.search(message):
        return _value(match) + 1
    if _WEEKEND.search(message):
        return 2
    if match := _WEEKS.search(message):
        return _value(match) * 7
    return 7 if _A_WEEK.search(message) else None


def only_a_length(message: str, number: int) -> bool:
    """Whether the number is only said as days or nights: "4 days in Rome" is no group of four."""
    if number not in [_value(match) for length in (_DAYS, _NIGHTS) for match in length.finditer(message)]:
        return False
    rest = re.findall(r"\d+|[^\W\d_]+", _NIGHTS.sub(" ", _DAYS.sub(" ", message)).casefold())
    return number not in [int(word) if word.isdecimal() else _NUMBERS.get(word) for word in rest]


def bare_number(message: str) -> int | None:
    """ "3" or "three" in reply to our own question."""
    word = message.strip(" .!").casefold()
    return int(word) if re.fullmatch(r"\d{1,3}", word) else _NUMBERS.get(word)


def says_number(message: str, number: int | None) -> bool:
    return number in [int(word) if word.isdecimal() else _NUMBERS.get(word) for word in re.findall(r"\d+|[^\W\d_]+", message.casefold())]


_MONEY = {
    "EUR": r"€|\beuros?\b|\beur\b|यूरो|ยูโร",
    "USD": r"(?:\bus)?\$|\bdollars?\b|\busd\b|\bdólares\b|\bdollari\b|डॉलर|ดอลลาร์",
    "GBP": r"£|\bpounds?\b|\bgbp\b|\bpfund\b|पाउंड|ปอนด์",
    "INR": r"₹|\brupe\w+|\brupien\b|\broupies\b|\brúpias\b|\brs\.?(?=\s?\d)|\binr\b|रुपय\w*|रुपए|रुपये|रूपये|रु\.?|รูปี",
    "THB": r"฿|\bbaht\b|\bthb\b|बाट|บาท",
    "CHF": r"\bchf\b|\bfranken\b|\bswiss francs?\b",
    "JPY": r"¥|\byen\b|\bjpy\b|येन|เยน",
}
_AMOUNT = r"(?<![\d.,])(?P<{0}>\d{{1,3}}(?:[.,\s\u202f\u00a0]\d{{3}})+(?!\d)|\d+)(?:[.,]\d{{1,2}}(?!\d))?"
_SUMS = {code: re.compile(rf"(?:{words})\s?{_AMOUNT.format('after')}|{_AMOUNT.format('before')}\s?(?:{words})", re.IGNORECASE) for code, words in _MONEY.items()}
_PER_DAY = re.compile(
    r"(?:a|per|each|/) ?(?:day|night|person)\b|pro (?:tag|nacht|person)|par (?:jour|nuit|personne)|al giorno|a (?:notte|testa|persona)|per (?:notte|persona)|por (?:dia|día|noite|noche|pessoa|persona)"
    r"|al día|प्रति|रोज़|ต่อ(?:วัน|คืน|คน)|วันละ|คืนละ|คนละ",
    re.IGNORECASE,
)


def stated_budget(message: str) -> tuple[int, str] | None:
    """The one amount of money in a message with its currency. Two amounts, or one per day or person, are no total."""
    found = [(int(re.sub(r"\D", "", match["after"] or match["before"])), code) for code, pattern in _SUMS.items() for match in pattern.finditer(message)]
    return found[0] if len(set(found)) == 1 and 0 < found[0][0] <= 10_000_000 and not _PER_DAY.search(message) else None


_YES = re.compile(
    r"\s*(?:yes|yeah|yep|ok(?:ay)?|sure|please do|go ahead|do it|ja\b|gerne|klar|genau|oui|d'accord|vas-y|s[iì]\b|sí\b|va bene|certo|sim\b|claro|pode ser|vale\b|dale|हाँ|हां|जी|ठीक|ใช่|ได้|โอเค|ตกลง|เอาเลย)",
    re.IGNORECASE,
)
_NO = re.compile(r"\s*(?:no\b|nope|nein\b|non\b|não\b|नहीं|ไม่)", re.IGNORECASE)


CONTINUE = re.compile(r"continu|resume|weiter|जारी|वापस|आगे|ต่อ", re.IGNORECASE)  # what "draft_kept" tells the user to say


def yes_or_no(message: str) -> bool | None:
    """The answer to our own question."""
    if len(message.split()) > 6:
        return None
    return False if _NO.match(message) else True if _YES.match(message) else None


# Only changes the ranking of places, so a missed word costs little.
INTERESTS = {
    "museum": re.compile(r"museum|museen|musée|muse[oiu]|galler|galerie|\bart\b|\bkunst|\barte?\b|संग्रहालय|कला|พิพิธภัณฑ์|ศิลปะ", re.IGNORECASE),
    "food": re.compile(r"\bfood|\bessen\b|kulinar|gastronom|nourriture|cuisine|\bcibo\b|cucina|comida|culinári|खाना|खाने|भोजन|อาหาร", re.IGNORECASE),
    "nature": re.compile(r"\bnature\b|\bnatur\b|\bparks?\b|garden|gärten|jardin|natura\b|parchi|giardin|natureza|naturaleza|parques|प्रकृति|पार्क|ธรรมชาติ|สวน", re.IGNORECASE),
    "sight": re.compile(r"histor|geschicht|sehenswürdig|storia|storic|monument|इतिहास|ऐतिहासिक|ประวัติศาสตร์", re.IGNORECASE),
    "shopping": re.compile(r"shopping|einkauf|compras|खरीदारी|ช้อปปิ้ง|\bmarkets?\b|märkte|marchés|mercat|mercad", re.IGNORECASE),
    "view": re.compile(r"\bviews?\b|viewpoint|aussicht|panoram|belvedere|mirador|miradouro|नज़ारे|วิว", re.IGNORECASE),
}
TOPICS = {"museum": "museums", "food": "food", "nature": "parks", "sight": "history", "shopping": "shopping", "view": "views"}  # as the model is asked
RELAXED = re.compile(
    r"relax|slow|entspannt|ruhig|gemütlich|tranquil|détend|rilassat|descansad|relajad|आराम|สบาย|ชิล"
    r"|(?:limited|little|less|not (?:too )?much|minimal|without (?:much|long)) (?:\w+ ){0,2}walk|(?:wenig|kaum|nicht (?:so )?viel) (?:laufen|gehen|zu fuß)|(?:peu|moins) (?:de )?march|march\w+ (?:peu|moins)"
    r"|(?:camminare|caminar|andar|caminhar) (?:poco|pouco|menos|meno)|(?:poco|pouco|menos|meno) (?:a piedi|a pie|a pé|camminare|caminar|andar)|कम (?:पैदल|चलना)|เดินน้อย|ไม่(?:ต้อง)?เดินเยอะ",
    re.IGNORECASE,
)
PRICED = re.compile(
    r"expensive|cheap|\bfree\b(?! (?:day|time|afternoon|morning|evening))|teuer|günstig|billig|kostenlos|gratis|\bch(?:er|ère)s?\b|gratuit|economic|económic|\bcar[oa]s?\b|barat|महँग|महंग|सस्त|मुफ़्त|मुफ्त|แพง|ถูกกว่า|ฟรี",
    re.IGNORECASE,
)
