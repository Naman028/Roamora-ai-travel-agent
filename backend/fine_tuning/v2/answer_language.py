"""Sentences and question words for answers the backend writes from provider data.

Not reviewed by fluent speakers yet. Values in braces come from providers or are calculated.
"""

from __future__ import annotations

import re

from backend.fine_tuning.v2.contracts import LanguageCode

_LANGUAGES: tuple[LanguageCode, ...] = ("en", "de", "fr", "it", "pt", "hi", "es", "th")
_ROWS: dict[str, tuple[str, ...]] = {
    # Weather
    "now": ("Right now", "Im Moment", "En ce moment", "In questo momento", "Neste momento", "अभी", "Ahora mismo", "ตอนนี้"),
    "today": ("Rest of today", "Restlicher Tag heute", "Reste de la journée", "Resto di oggi", "Resto de hoje", "आज बाकी दिन", "Resto de hoy", "ช่วงที่เหลือของวันนี้"),
    "tomorrow": ("Tomorrow", "Morgen", "Demain", "Domani", "Amanhã", "कल", "Mañana", "พรุ่งนี้"),
    "humidity": ("humidity {x}%", "Luftfeuchtigkeit {x} %", "humidité {x} %", "umidità {x}%", "umidade {x}%", "नमी {x}%", "humedad {x} %", "ความชื้น {x}%"),
    "wind": ("wind {x} km/h", "Wind {x} km/h", "vent {x} km/h", "vento {x} km/h", "vento {x} km/h", "हवा {x} किमी/घंटा", "viento {x} km/h", "ลม {x} กม./ชม."),
    "chance": (
        "chance of rain or snow up to {x}%",
        "Regen- oder Schneewahrscheinlichkeit bis {x} %",
        "risque de pluie ou de neige jusqu'à {x} %",
        "probabilità di pioggia o neve fino al {x}%",
        "chance de chuva ou neve de até {x}%",
        "बारिश या बर्फ़ की संभावना {x}% तक",
        "probabilidad de lluvia o nieve de hasta el {x} %",
        "โอกาสฝนหรือหิมะสูงสุด {x}%",
    ),
    "rain_yes": (
        "Yes, rain is expected ({x}).",
        "Ja, es wird Regen erwartet ({x}).",
        "Oui, de la pluie est prévue ({x}).",
        "Sì, è prevista pioggia ({x}).",
        "Sim, há previsão de chuva ({x}).",
        "हाँ, बारिश की संभावना है ({x})।",
        "Sí, se espera lluvia ({x}).",
        "ใช่ คาดว่าจะมีฝน ({x})",
    ),
    "rain_no": (
        "No, no rain is forecast ({x}).",
        "Nein, es ist kein Regen vorhergesagt ({x}).",
        "Non, aucune pluie n'est prévue ({x}).",
        "No, non è prevista pioggia ({x}).",
        "Não, não há previsão de chuva ({x}).",
        "नहीं, बारिश का पूर्वानुमान नहीं है ({x})।",
        "No, no se prevé lluvia ({x}).",
        "ไม่ ไม่มีพยากรณ์ฝน ({x})",
    ),
    "snow": (
        "Snow is expected ({x}).",
        "Es wird Schnee erwartet ({x}).",
        "De la neige est prévue ({x}).",
        "È prevista neve ({x}).",
        "Há previsão de neve ({x}).",
        "बर्फ़बारी की संभावना है ({x})।",
        "Se espera nieve ({x}).",
        "คาดว่าจะมีหิมะ ({x})",
    ),
    "wet_maybe": (
        "Rain or snow is possible ({x}).",
        "Regen oder Schnee ist möglich ({x}).",
        "De la pluie ou de la neige est possible ({x}).",
        "Pioggia o neve sono possibili ({x}).",
        "Pode chover ou nevar ({x}).",
        "बारिश या बर्फ़बारी हो सकती है ({x})।",
        "Es posible que llueva o nieve ({x}).",
        "อาจมีฝนหรือหิมะ ({x})",
    ),
    "snow_no": (
        "No, no snow is forecast ({x}).",
        "Nein, es ist kein Schnee vorhergesagt ({x}).",
        "Non, aucune neige n'est prévue ({x}).",
        "No, non è prevista neve ({x}).",
        "Não, não há previsão de neve ({x}).",
        "नहीं, बर्फ़बारी का पूर्वानुमान नहीं है ({x})।",
        "No, no se prevé nieve ({x}).",
        "ไม่ ไม่มีพยากรณ์หิมะ ({x})",
    ),
    "source": (
        "Source: OpenWeather, {x}",
        "Quelle: OpenWeather, {x}",
        "Source : OpenWeather, {x}",
        "Fonte: OpenWeather, {x}",
        "Fonte: OpenWeather, {x}",
        "स्रोत: OpenWeather, {x}",
        "Fuente: OpenWeather, {x}",
        "ที่มา: OpenWeather, {x}",
    ),
    "wear_winter": (
        "Wear a warm winter coat, a hat and gloves.",
        "Zieh einen warmen Wintermantel, Mütze und Handschuhe an.",
        "Mets un manteau d'hiver chaud, un bonnet et des gants.",
        "Metti un cappotto invernale caldo, berretto e guanti.",
        "Use um casaco de inverno quente, gorro e luvas.",
        "गर्म सर्दियों का कोट, टोपी और दस्ताने पहनें।",
        "Ponte un abrigo de invierno, gorro y guantes.",
        "ควรใส่เสื้อโค้ทกันหนาว หมวก และถุงมือ",
    ),
    "wear_jacket": (
        "Wear a warm jacket.",
        "Zieh eine warme Jacke an.",
        "Mets une veste chaude.",
        "Metti una giacca calda.",
        "Use uma jaqueta quente.",
        "गर्म जैकेट पहनें।",
        "Ponte una chaqueta abrigada.",
        "ควรใส่แจ็กเก็ตอุ่น ๆ",
    ),
    "wear_light": (
        "A light jacket or jumper is enough.",
        "Eine leichte Jacke oder ein Pullover genügt.",
        "Une veste légère ou un pull suffit.",
        "Basta una giacca leggera o un maglione.",
        "Uma jaqueta leve ou um suéter é suficiente.",
        "हल्की जैकेट या स्वेटर काफ़ी है।",
        "Basta con una chaqueta ligera o un jersey.",
        "ใส่แจ็กเก็ตบาง ๆ หรือสเวตเตอร์ก็พอ",
    ),
    "wear_summer": (
        "Light clothes are enough.",
        "Leichte Kleidung genügt.",
        "Des vêtements légers suffisent.",
        "Bastano vestiti leggeri.",
        "Roupas leves são suficientes.",
        "हल्के कपड़े काफ़ी हैं।",
        "Basta con ropa ligera.",
        "ใส่เสื้อผ้าบาง ๆ ก็พอ",
    ),
    "wear_hot": (
        "Wear light, airy clothes and drink enough water.",
        "Trag leichte, luftige Kleidung und trink genug Wasser.",
        "Porte des vêtements légers et bois assez d'eau.",
        "Indossa vestiti leggeri e bevi abbastanza acqua.",
        "Use roupas leves e beba bastante água.",
        "हल्के, हवादार कपड़े पहनें और पर्याप्त पानी पिएँ।",
        "Lleva ropa ligera y bebe suficiente agua.",
        "ใส่เสื้อผ้าบางเบาระบายอากาศ และดื่มน้ำให้พอ",
    ),
    "umbrella": (
        "Take an umbrella or a rain jacket.",
        "Nimm einen Regenschirm oder eine Regenjacke mit.",
        "Prends un parapluie ou une veste de pluie.",
        "Porta un ombrello o una giacca impermeabile.",
        "Leve um guarda-chuva ou uma capa de chuva.",
        "छाता या रेनकोट साथ रखें।",
        "Lleva un paraguas o un chubasquero.",
        "พกร่มหรือเสื้อกันฝนไปด้วย",
    ),
    "forecast_ends": (
        "The forecast only reaches {x}, so I can't say anything about later days.",
        "Die Vorhersage reicht nur bis {x}; über spätere Tage kann ich nichts sagen.",
        "Les prévisions s'arrêtent au {x}, je ne peux rien dire des jours suivants.",
        "Le previsioni arrivano solo al {x}: sui giorni dopo non posso dire nulla.",
        "A previsão só vai até {x}, então não posso dizer nada sobre os dias seguintes.",
        "पूर्वानुमान केवल {x} तक है, उसके बाद के दिनों के बारे में नहीं बता सकता।",
        "El pronóstico solo llega hasta el {x}; no puedo decir nada de los días siguientes.",
        "พยากรณ์มีถึงวันที่ {x} เท่านั้น จึงบอกวันหลังจากนั้นไม่ได้",
    ),
    "forecast_missing": (
        "I couldn't get a forecast, so I can't say what comes next.",
        "Ich habe keine Vorhersage bekommen und kann nicht sagen, was noch kommt.",
        "Je n'ai pas obtenu de prévisions, je ne peux donc pas dire la suite.",
        "Non ho ricevuto previsioni, quindi non posso dire come continua.",
        "Não consegui a previsão, então não posso dizer o que vem depois.",
        "पूर्वानुमान नहीं मिला, इसलिए आगे का मौसम नहीं बता सकता।",
        "No he obtenido el pronóstico, así que no puedo decir qué viene después.",
        "ไม่ได้รับข้อมูลพยากรณ์ จึงบอกอากาศช่วงถัดไปไม่ได้",
    ),
    "too_far": (
        "The forecast only covers about the next five days, so I can't say yet. Ask me again closer to the date.",
        "Die Vorhersage reicht nur etwa fünf Tage, deshalb kann ich das noch nicht sagen. Frag mich kurz vorher noch einmal.",
        "Les prévisions ne couvrent qu'environ cinq jours, je ne peux donc pas encore le dire. Redemande-moi plus près de la date.",
        "Le previsioni coprono solo circa cinque giorni, quindi non posso ancora dirlo. Richiedimelo più vicino alla data.",
        "A previsão cobre só cerca de cinco dias, então ainda não posso dizer. Pergunte de novo mais perto da data.",
        "पूर्वानुमान केवल लगभग अगले पाँच दिनों का है, इसलिए अभी नहीं बता सकता। तारीख़ के पास फिर पूछें।",
        "El pronóstico solo cubre unos cinco días, así que aún no puedo decirlo. Pregúntame de nuevo más cerca de la fecha.",
        "พยากรณ์ครอบคลุมราวห้าวันข้างหน้าเท่านั้น จึงยังบอกไม่ได้ ลองถามอีกครั้งเมื่อใกล้ถึงวัน",
    ),
    "weather_failed": (
        "I couldn't get weather data for {city}. Please check the name or try again later.",
        "Ich habe keine Wetterdaten für {city} bekommen. Bitte prüf den Namen oder versuch es später noch einmal.",
        "Je n'ai pas obtenu de données météo pour {city}. Vérifie le nom ou réessaie plus tard.",
        "Non ho ricevuto dati meteo per {city}. Controlla il nome o riprova più tardi.",
        "Não consegui dados do tempo para {city}. Confira o nome ou tente mais tarde.",
        "{city} के मौसम का डेटा नहीं मिला। कृपया नाम जाँचें या बाद में कोशिश करें।",
        "No he obtenido datos del tiempo para {city}. Revisa el nombre o inténtalo más tarde.",
        "ไม่ได้รับข้อมูลอากาศของ {city} กรุณาตรวจชื่อเมืองหรือลองใหม่ภายหลัง",
    ),
    # Places
    "which_place": (
        "There is more than one {city}. Which one do you mean?",
        "Es gibt mehrere Orte namens {city}. Welchen meinst du?",
        "Il existe plusieurs {city}. Laquelle veux-tu dire ?",
        "Ci sono più località chiamate {city}. Quale intendi?",
        "Existe mais de um lugar chamado {city}. Qual deles?",
        "{city} नाम की एक से ज़्यादा जगहें हैं। आप किसके बारे में पूछ रहे हैं?",
        "Hay más de un lugar llamado {city}. ¿Cuál quieres decir?",
        "มีสถานที่ชื่อ {city} มากกว่าหนึ่งแห่ง หมายถึงที่ไหน",
    ),
    "which_city": (
        "Which city in {country}?",
        "Welche Stadt meinst du? Land: {country}.",
        "Quelle ville ? Pays : {country}.",
        "Quale città? Paese: {country}.",
        "Qual cidade? País: {country}.",
        "{country} में कौन सा शहर?",
        "¿Qué ciudad? País: {country}.",
        "เมืองไหนใน{country}",
    ),
    "no_place": (
        "I couldn't find {city}, so I won't guess. Please check the spelling or add the country.",
        "Ich konnte {city} nicht finden und rate nicht. Bitte prüf die Schreibweise oder nenn das Land dazu.",
        "Je n'ai pas trouvé {city} et je ne veux pas deviner. Vérifie l'orthographe ou ajoute le pays.",
        "Non ho trovato {city} e non voglio tirare a indovinare. Controlla come si scrive o aggiungi il paese.",
        "Não encontrei {city} e não vou adivinhar. Confira a grafia ou diga o país.",
        "{city} नहीं मिला और मैं अंदाज़ा नहीं लगाऊँगा। कृपया वर्तनी जाँचें या देश बताएँ।",
        "No encontré {city} y no quiero adivinar. Revisa cómo se escribe o añade el país.",
        "ไม่พบ {city} และจะไม่เดา กรุณาตรวจตัวสะกดหรือระบุประเทศ",
    ),
    "place_down": (
        "I can't look up places right now, so I won't guess which {city} you mean. Please try again later.",
        "Ich kann gerade keine Orte nachschlagen und rate nicht, welches {city} du meinst. Bitte versuch es später noch einmal.",
        "Je ne peux pas rechercher de lieux pour le moment et je ne veux pas deviner pour {city}. Réessaie plus tard.",
        "Ora non posso cercare luoghi e non voglio tirare a indovinare per {city}. Riprova più tardi.",
        "Não consigo procurar lugares agora e não vou adivinhar qual {city}. Tente mais tarde.",
        "अभी जगहें नहीं खोज सकता, इसलिए {city} के बारे में अंदाज़ा नहीं लगाऊँगा। बाद में कोशिश करें।",
        "Ahora no puedo buscar lugares y no quiero adivinar qué {city} es. Inténtalo más tarde.",
        "ตอนนี้ค้นหาสถานที่ไม่ได้ จึงไม่เดาว่า {city} คือที่ไหน กรุณาลองใหม่ภายหลัง",
    ),
    # Prices and hotels
    "total_one": (
        "{total} in total (1 night)",
        "insgesamt {total} (1 Nacht)",
        "{total} au total (1 nuit)",
        "{total} in totale (1 notte)",
        "{total} no total (1 noite)",
        "कुल {total} (1 रात)",
        "{total} en total (1 noche)",
        "รวม {total} (1 คืน)",
    ),
    "total_many": (
        "{total} in total ({n} nights, about {night} a night)",
        "insgesamt {total} ({n} Nächte, etwa {night} pro Nacht)",
        "{total} au total ({n} nuits, environ {night} la nuit)",
        "{total} in totale ({n} notti, circa {night} a notte)",
        "{total} no total ({n} noites, cerca de {night} por noite)",
        "कुल {total} ({n} रातें, लगभग {night} प्रति रात)",
        "{total} en total ({n} noches, unos {night} por noche)",
        "รวม {total} ({n} คืน ประมาณคืนละ {night})",
    ),
    "per_person": (
        "about {x} per person",
        "etwa {x} pro Person",
        "environ {x} par personne",
        "circa {x} a persona",
        "cerca de {x} por pessoa",
        "लगभग {x} प्रति व्यक्ति",
        "unos {x} por persona",
        "ประมาณคนละ {x}",
    ),
    "taxes_in": (
        "including {x} taxes and fees",
        "davon {x} Steuern und Gebühren",
        "dont {x} de taxes et frais",
        "incluse tasse e spese di {x}",
        "incluindo {x} de taxas",
        "जिसमें {x} कर और शुल्क शामिल हैं",
        "incluidos {x} de tasas y cargos",
        "รวมภาษีและค่าธรรมเนียม {x}",
    ),
    "no_price": (
        "no price available",
        "kein Preis verfügbar",
        "prix non disponible",
        "prezzo non disponibile",
        "preço não disponível",
        "कीमत उपलब्ध नहीं",
        "precio no disponible",
        "ไม่มีข้อมูลราคา",
    ),
    "rating": ("rating {x}", "Bewertung {x}", "note {x}", "voto {x}", "nota {x}", "रेटिंग {x}", "puntuación {x}", "คะแนน {x}"),
    "cheapest": (
        "Cheapest of the hotels I found: {x}",
        "Das günstigste der gefundenen Hotels: {x}",
        "Le moins cher des hôtels trouvés : {x}",
        "Il più economico degli hotel trovati: {x}",
        "O mais barato dos hotéis encontrados: {x}",
        "मिले होटलों में सबसे सस्ता: {x}",
        "El más barato de los hoteles encontrados: {x}",
        "โรงแรมที่ถูกที่สุดจากที่พบ: {x}",
    ),
    "best_rated": (
        "Best rated of the hotels I found: {x}",
        "Das am besten bewertete der gefundenen Hotels: {x}",
        "Le mieux noté des hôtels trouvés : {x}",
        "Il più votato degli hotel trovati: {x}",
        "O mais bem avaliado dos hotéis encontrados: {x}",
        "मिले होटलों में सबसे अच्छी रेटिंग: {x}",
        "El mejor valorado de los hoteles encontrados: {x}",
        "โรงแรมที่คะแนนดีที่สุดจากที่พบ: {x}",
    ),
    "next": ("Next best: {x}", "Danach kommt: {x}", "Ensuite : {x}", "Subito dopo: {x}", "Em seguida: {x}", "उसके बाद: {x}", "Después: {x}", "รองลงมา: {x}"),
    "hotels": ("Hotels I found:", "Gefundene Hotels:", "Hôtels trouvés :", "Hotel trovati:", "Hotéis encontrados:", "मिले हुए होटल:", "Hoteles encontrados:", "โรงแรมที่พบ:"),
    "suggest_value": (
        "My suggestion: {x}. It has the best rating in the cheaper half of the list.",
        "Mein Vorschlag: {x}. Es hat die beste Bewertung in der günstigeren Hälfte der Liste.",
        "Ma suggestion : {x}. C'est la meilleure note de la moitié la moins chère de la liste.",
        "Il mio consiglio: {x}. Ha il voto migliore nella metà più economica della lista.",
        "Minha sugestão: {x}. Tem a melhor nota na metade mais barata da lista.",
        "मेरा सुझाव: {x}। सूची के सस्ते आधे हिस्से में इसकी रेटिंग सबसे अच्छी है।",
        "Mi sugerencia: {x}. Tiene la mejor nota de la mitad más barata de la lista.",
        "ขอแนะนำ: {x} เพราะคะแนนดีที่สุดในครึ่งที่ถูกกว่าของรายการ",
    ),
    "suggest_budget": (
        "My suggestion: {x}. It has the best rating within your budget.",
        "Mein Vorschlag: {x}. Es hat die beste Bewertung innerhalb deines Budgets.",
        "Ma suggestion : {x}. C'est la meilleure note dans ton budget.",
        "Il mio consiglio: {x}. Ha il voto migliore nel tuo budget.",
        "Minha sugestão: {x}. Tem a melhor nota dentro do seu orçamento.",
        "मेरा सुझाव: {x}। आपके बजट में इसकी रेटिंग सबसे अच्छी है।",
        "Mi sugerencia: {x}. Tiene la mejor nota dentro de tu presupuesto.",
        "ขอแนะนำ: {x} เพราะคะแนนดีที่สุดในงบของคุณ",
    ),
    "choose": (
        "Tell me a number or a name to choose one.",
        "Nenn mir eine Nummer oder einen Namen, um eine Option zu wählen.",
        "Donne-moi un numéro ou un nom pour choisir.",
        "Dimmi un numero o un nome per scegliere.",
        "Diga um número ou um nome para escolher.",
        "चुनने के लिए नंबर या नाम बताएँ।",
        "Dime un número o un nombre para elegir.",
        "บอกหมายเลขหรือชื่อเพื่อเลือกได้เลย",
    ),
    "guests": (
        "Guests: {n}. Local taxes or fees may be added.",
        "Gäste: {n}. Örtliche Steuern oder Gebühren können dazukommen.",
        "Voyageurs : {n}. Des taxes ou frais locaux peuvent s'ajouter.",
        "Ospiti: {n}. Possono aggiungersi tasse o spese locali.",
        "Hóspedes: {n}. Podem ser cobradas taxas locais.",
        "मेहमान: {n}. स्थानीय कर या शुल्क अलग से लग सकते हैं।",
        "Huéspedes: {n}. Pueden añadirse tasas o cargos locales.",
        "จำนวนผู้เข้าพัก: {n} อาจมีภาษีหรือค่าธรรมเนียมท้องถิ่นเพิ่ม",
    ),
    "assumed_guest": (
        "I searched for one guest. Tell me if there are more of you.",
        "Ich habe für einen Gast gesucht. Sag mir, wenn ihr mehr seid.",
        "J'ai cherché pour une personne. Dis-moi si vous êtes plusieurs.",
        "Ho cercato per una persona. Dimmi se siete di più.",
        "Pesquisei para uma pessoa. Avise se forem mais.",
        "मैंने एक मेहमान के लिए खोजा है। ज़्यादा लोग हों तो बताएँ।",
        "He buscado para una persona. Dime si sois más.",
        "ค้นหาสำหรับผู้เข้าพักหนึ่งคน ถ้ามีมากกว่านี้บอกได้เลย",
    ),
    "left_over": (
        "{x} of your budget is left.",
        "Von deinem Budget bleiben {x} übrig.",
        "Il reste {x} de ton budget.",
        "Del tuo budget restano {x}.",
        "Sobram {x} do seu orçamento.",
        "आपके बजट में से {x} बचते हैं।",
        "Te quedan {x} de tu presupuesto.",
        "เหลืองบอีก {x}",
    ),
    "over_by": (
        "It is {x} over your budget.",
        "Es liegt {x} über deinem Budget.",
        "C'est {x} au-dessus de ton budget.",
        "Supera il tuo budget di {x}.",
        "Passa {x} do seu orçamento.",
        "यह आपके बजट से {x} ज़्यादा है।",
        "Supera tu presupuesto en {x}.",
        "เกินงบของคุณ {x}",
    ),
    "cheaper": (
        "Cheaper options:",
        "Günstigere Optionen:",
        "Options moins chères :",
        "Opzioni più economiche:",
        "Opções mais baratas:",
        "सस्ते विकल्प:",
        "Opciones más baratas:",
        "ตัวเลือกที่ถูกกว่า:",
    ),
    "none_cheaper": (
        "I found nothing cheaper in this search. Other dates may help.",
        "In dieser Suche habe ich nichts Günstigeres gefunden. Andere Daten könnten helfen.",
        "Je n'ai rien trouvé de moins cher dans cette recherche. D'autres dates peuvent aider.",
        "In questa ricerca non ho trovato nulla di più economico. Altre date possono aiutare.",
        "Não achei nada mais barato nesta busca. Outras datas podem ajudar.",
        "इस खोज में इससे सस्ता कुछ नहीं मिला। दूसरी तारीख़ें मदद कर सकती हैं।",
        "No encontré nada más barato en esta búsqueda. Otras fechas pueden ayudar.",
        "ไม่พบตัวเลือกที่ถูกกว่าในการค้นหานี้ ลองเปลี่ยนวันที่อาจช่วยได้",
    ),
    "stay_only": (
        "This compares only the hotel, not the whole trip.",
        "Das vergleicht nur das Hotel, nicht die ganze Reise.",
        "Cela ne compare que l'hôtel, pas tout le voyage.",
        "Questo confronta solo l'hotel, non tutto il viaggio.",
        "Isso compara só o hotel, não a viagem toda.",
        "यह केवल होटल की तुलना है, पूरी यात्रा की नहीं।",
        "Esto compara solo el hotel, no todo el viaje.",
        "เทียบเฉพาะโรงแรม ไม่ใช่ทั้งทริป",
    ),
    "unchecked": (
        "I can't check features such as pool, breakfast or location with this data.",
        "Ausstattung wie Pool, Frühstück oder Lage kann ich mit diesen Daten nicht prüfen.",
        "Je ne peux pas vérifier la piscine, le petit-déjeuner ou l'emplacement avec ces données.",
        "Con questi dati non posso verificare piscina, colazione o posizione.",
        "Com estes dados não posso verificar piscina, café da manhã ou localização.",
        "इस डेटा से मैं पूल, नाश्ता या जगह जैसी सुविधाएँ नहीं जाँच सकता।",
        "Con estos datos no puedo comprobar piscina, desayuno o ubicación.",
        "ข้อมูลนี้ตรวจสอบสระว่ายน้ำ อาหารเช้า หรือทำเลไม่ได้",
    ),
    "hotels_failed": (
        "The hotel search isn't available right now, so I have no hotels or prices for {city}. I can still check the weather or events there.",
        "Die Hotelsuche ist gerade nicht verfügbar, deshalb habe ich keine Hotels oder Preise für {city}. Wetter oder Veranstaltungen dort kann ich trotzdem nachschauen.",
        "La recherche d'hôtels n'est pas disponible pour le moment, je n'ai donc ni hôtels ni prix pour {city}. Je peux quand même regarder la météo ou les événements.",
        "La ricerca hotel non è disponibile ora, quindi non ho hotel né prezzi per {city}. Posso comunque controllare meteo o eventi.",
        "A busca de hotéis não está disponível agora, então não tenho hotéis nem preços para {city}. Ainda posso ver o tempo ou os eventos.",
        "होटल खोज अभी उपलब्ध नहीं है, इसलिए {city} के होटल या कीमतें नहीं हैं। मैं वहाँ का मौसम या कार्यक्रम देख सकता हूँ।",
        "La búsqueda de hoteles no está disponible ahora, así que no tengo hoteles ni precios para {city}. Aún puedo mirar el tiempo o los eventos.",
        "ตอนนี้ค้นหาโรงแรมไม่ได้ จึงไม่มีรายชื่อหรือราคาของ {city} แต่ยังดูอากาศหรืออีเวนต์ให้ได้",
    ),
    "hotels_empty": (
        "I found no hotels in {city} for those dates. Other dates may help.",
        "Für diese Daten habe ich in {city} keine Hotels gefunden. Andere Daten könnten helfen.",
        "Je n'ai trouvé aucun hôtel à {city} pour ces dates. D'autres dates peuvent aider.",
        "Non ho trovato hotel a {city} per quelle date. Altre date possono aiutare.",
        "Não encontrei hotéis em {city} nessas datas. Outras datas podem ajudar.",
        "उन तारीख़ों के लिए {city} में कोई होटल नहीं मिला। दूसरी तारीख़ें मदद कर सकती हैं।",
        "No encontré hoteles en {city} para esas fechas. Otras fechas pueden ayudar.",
        "ไม่พบโรงแรมใน {city} สำหรับวันดังกล่าว ลองเปลี่ยนวันที่อาจช่วยได้",
    ),
    "hotel_dates": (
        "Which dates do you mean? Prices depend on them. If you're still open, name any two dates and I'll show you what hotels cost.",
        "Welche Daten meinst du? Davon hängen die Preise ab. Wenn du noch offen bist, nenn mir zwei beliebige Daten und ich zeige dir, was Hotels kosten.",
        "Quelles sont les dates ? Les prix en dépendent. Si tu hésites encore, donne-moi deux dates au choix et je te montre les prix.",
        "Quali sono le date? I prezzi dipendono da quelle. Se non hai ancora deciso, dimmi due date qualsiasi e ti mostro i prezzi.",
        "Quais são as datas? Os preços dependem delas. Se ainda não decidiu, diga duas datas quaisquer e eu mostro os preços.",
        "कौन सी तारीख़ें? कीमतें उन्हीं पर निर्भर हैं। अगर तय नहीं है, तो कोई भी दो तारीख़ें बताएँ और मैं कीमतें दिखाऊँगा।",
        "¿Qué fechas? Los precios dependen de ellas. Si aún no lo sabes, dime dos fechas cualesquiera y te enseño los precios.",
        "วันที่เท่าไร ราคาขึ้นอยู่กับวันที่ ถ้ายังไม่แน่ใจ บอกวันที่คร่าว ๆ สองวัน แล้วจะแสดงราคาให้ดู",
    ),
    # Events
    "events": (
        "Events I found:",
        "Gefundene Veranstaltungen:",
        "Événements trouvés :",
        "Eventi trovati:",
        "Eventos encontrados:",
        "मिले हुए कार्यक्रम:",
        "Eventos encontrados:",
        "อีเวนต์ที่พบ:",
    ),
    "events_failed": (
        "I couldn't reach the event search, so I can't say what's on in {city}. Please try again later.",
        "Die Veranstaltungssuche ist gerade nicht erreichbar, deshalb kann ich nichts zu {city} sagen. Bitte versuch es später noch einmal.",
        "La recherche d'événements ne répond pas, je ne peux donc rien dire pour {city}. Réessaie plus tard.",
        "La ricerca eventi non risponde, quindi non posso dire cosa c'è a {city}. Riprova più tardi.",
        "A busca de eventos não respondeu, então não posso dizer o que há em {city}. Tente mais tarde.",
        "कार्यक्रम खोज से जवाब नहीं मिला, इसलिए {city} के बारे में नहीं बता सकता। बाद में कोशिश करें।",
        "La búsqueda de eventos no responde, así que no puedo decir qué hay en {city}. Inténtalo más tarde.",
        "ติดต่อระบบค้นหาอีเวนต์ไม่ได้ จึงบอกไม่ได้ว่ามีอะไรใน {city} กรุณาลองใหม่ภายหลัง",
    ),
    "events_empty": (
        "I searched, but found no events in {city} for those dates.",
        "Ich habe gesucht, aber für diese Daten keine Veranstaltungen in {city} gefunden.",
        "J'ai cherché, mais je n'ai trouvé aucun événement à {city} pour ces dates.",
        "Ho cercato, ma non ho trovato eventi a {city} per quelle date.",
        "Procurei, mas não encontrei eventos em {city} nessas datas.",
        "मैंने खोजा, लेकिन उन तारीख़ों के लिए {city} में कोई कार्यक्रम नहीं मिला।",
        "He buscado, pero no encontré eventos en {city} para esas fechas.",
        "ค้นหาแล้ว แต่ไม่พบอีเวนต์ใน {city} สำหรับวันดังกล่าว",
    ),
    # Choosing
    "chosen": (
        "Noted: {x}. Nothing is booked.",
        "Notiert: {x}. Es ist nichts gebucht.",
        "C'est noté : {x}. Rien n'est réservé.",
        "Annotato: {x}. Non è stato prenotato nulla.",
        "Anotado: {x}. Nada foi reservado.",
        "नोट कर लिया: {x}। कुछ भी बुक नहीं हुआ है।",
        "Anotado: {x}. No se ha reservado nada.",
        "จดไว้แล้ว: {x} ยังไม่มีการจองใด ๆ",
    ),
    "expired": (
        "My last list is out of date, so I won't use its prices. Ask me to search again.",
        "Meine letzte Liste ist veraltet, deshalb nutze ich ihre Preise nicht mehr. Bitte mich, neu zu suchen.",
        "Ma dernière liste n'est plus à jour, je n'utilise donc plus ses prix. Demande-moi de relancer la recherche.",
        "La mia ultima lista non è più aggiornata, quindi non uso più quei prezzi. Chiedimi di cercare di nuovo.",
        "Minha última lista está desatualizada, então não uso mais esses preços. Peça para eu buscar de novo.",
        "मेरी पिछली सूची पुरानी हो गई है, इसलिए उसकी कीमतें नहीं दूँगा। मुझे फिर से खोजने को कहें।",
        "Mi última lista ya no está actualizada, así que no uso esos precios. Pídeme que busque de nuevo.",
        "รายการล่าสุดเก่าเกินไปแล้ว จึงไม่ใช้ราคานั้น บอกให้ค้นหาใหม่ได้เลย",
    ),
}
ANSWER: dict[str, dict[LanguageCode, str]] = {key: dict(zip(_LANGUAGES, row, strict=True)) for key, row in _ROWS.items()}

RAIN = re.compile(
    "|".join(
        (
            r"\brain|\bumbrella|\bwet\b|\bshower",
            r"\bregn|\bregen|\bnass\b",
            r"\bpleu|\bpluie|parapluie",
            r"\bpiov|\bpioggi|ombrello",
            r"\bchov|\bchuv",
            r"बारिश|छाता|छतरी",
            r"\bllov|\blluev|\blluvi|paraguas",
            r"ฝน|ร่ม",
        )
    )
)
SNOW = re.compile(r"\bsnow|\bschnee|\bschnei|\bneig|\bnev[ei]|\bnieve|\bnieva|बर्फ|หิมะ")
HUMIDITY = re.compile(r"\bhumid|luftfeucht|\bschwül|\bumid|\bhumed|\bmoite|\bafos[ao]\b|नमी|उमस|ความชื้น|อบอ้าว")
WIND = re.compile(r"\bwind|\bvent[oe]?s?\b|\bvient|हवा|ลมแรง|ลม(?:เป็น|พัด)")
CLOTHES = re.compile(
    "|".join(
        (
            r"\bcoat|\bjacket|\bwear|\bcloth|\bpack\b",
            r"\bjacke|mantel|anziehen|kleidung|einpacken",
            r"manteau|\bveste|habille|vêtement|m'habiller",
            r"\bgiacc|cappotto|vestir|vestiti|indoss",
            r"casaco|jaqueta|roupa",
            r"कोट|जैकेट|कपड़|पहन",
            r"abrigo|chaqueta|\bropa|ponerme",
            r"เสื้อ|แต่งตัว|ใส่อะไร",
        )
    )
)
# "Better than this one", not "the cheapest".
CHEAPER = re.compile(
    r"\bcheaper|less expensive|günstiger(?!e hälfte)|billiger|moins cher(?! des)|più economic[oi]\b|meno car[oi]|mais barat[oa]s?\b|और सस्त|इससे सस्त|más barat[oa]s?\b|más económic|ถูกกว่า"
)
FEATURES = re.compile(
    "|".join(
        (
            r"\bpool\b|breakfast|parking|\bcentral|city cent|downtown|near |pets?\b|wheelchair|\bspa\b|\bgym\b|sea view",
            r"frühstück|parkplatz|zentral|innenstadt|\bnähe\b|haustier|barrierefrei",
            r"piscine|petit[- ]déj|proche|près d|centre-ville|animaux",
            r"piscina|colazione|parcheggio|vicino|\bcentro\b|animali",
            r"café da manhã|estacionamento|perto d",
            r"पूल|नाश्ता|पार्किंग|पास|केंद्र",
            r"desayuno|aparcamiento|cerca d|mascotas",
            r"สระว่ายน้ำ|อาหารเช้า|ที่จอดรถ|ใกล้|ใจกลาง",
        )
    )
)
EVENT_WORDS = re.compile(r"\bevents?\b|concert|\bshows?\b|veranstaltung|konzert|événement|\bevento?i?s?\b|कार्यक्रम|อีเวนต์|คอนเสิร์ต")
TAKE = re.compile(
    "|".join(
        (
            r"\btake\b|\bchoose\b|\bpick\b|\bgo with\b|\bbook\b|\bselect\b|\bi(?:'ll| will| want to) (?:have|take)",
            r"\bnimm|\bnehme|\bwähl|\bbuche?\b",
            r"\bprend|\bprenons|\bchoisi|\bréserve",
            r"\bprend[oi]|\bscel[gt]|\bscegli|\bprenot",
            r"\bfico com|\bescolh|\bpego\b|\breserv[ae]\b|\bquero o\b",
            r"\belij|\belig|\bescoj|\bescog|\bme quedo|\bcoge\b|\bcojo\b",
            r"चुन|ले लेते|लेंगे|लूँगा|लूंगी|लो\b|बुक",
            r"เอา|เลือก|จอง",
        )
    )
)
RECOMMENDED = re.compile(r"recommend|suggest|empfohl|empfiehl|vorgeschlag|vorschlag|recommand|suggér|suggest|consigli|raccomand|recomend|suger|सुझा|แนะนำ")
# A day of the trip is not a place in the list.
_DAY = re.compile(r"\bdays?\b|\btage?\b|\btags\b|\bjours?\b|\bjournée|\bgiorn[oi]\b|\bdias?\b|\bdías?\b|दिन|วันที่|วันแรก")
_POSITIONS: tuple[str, ...] = (
    r"\bfirst\b|\b1st\b|\berste[nrs]?\b|\bpremi(?:er|ère)\b|\bprim[oa]\b|\bprimeir[oa]\b|\bprimer[oa]?\b|पहल[ाीे]|แรก|ที่หนึ่ง",
    r"\bsecond\b|\b2nd\b|\bzweite[nrs]?\b|\bdeuxième\b|\bseconde\b|\bsecond[oa]\b|\bsegund[oa]\b|दूसर[ाीे]|ที่สอง",
    r"\bthird\b|\b3rd\b|\bdritte[nrs]?\b|\btroisième\b|\bterz[oa]\b|\bterceir[oa]\b|\btercer[oa]?\b|तीसर[ाीे]|ที่สาม",
    r"\bfourth\b|\b4th\b|\bvierte[nrs]?\b|\bquatrième\b|\bquart[oa]\b|\bcuart[oa]\b|चौथ[ाीे]|ที่สี่",
    r"\bfifth\b|\b5th\b|\bfünfte[nrs]?\b|\bcinquième\b|\bquint[oa]\b|पाँचव|पांचव|ที่ห้า",
)
_LAST = re.compile(r"\blast (?:one|hotel|option|event)|\bletzte[nrs]?\b|\bderni(?:er|ère)\b|\bultim[oa]\b|\búltim[oa]\b|आख़िरी|आखिरी|สุดท้าย")
_NUMBER = re.compile(r"(?:\bnumber|\bno\.?|\boption|\bnr\.?|\bnummer|\bnuméro|\bnumero|\bnúmero|\bn[º°]|#|नंबर|विकल्प|หมายเลข|ข้อ|อันที่|ตัวเลือกที่)\s?(\d{1,2})\b|^\s?(\d)\s?[.!]?$")


def asked_position(message: str) -> int | None:
    """1 for "the first one", -1 for the last, ``None`` when no single position is named."""
    text = message.casefold()
    if _DAY.search(text):
        return None
    if number := _NUMBER.search(text):
        return int(number[1] or number[2])
    found = [place for place, words in enumerate(_POSITIONS, 1) if re.search(words, text)]
    if _LAST.search(text):
        found.append(-1)
    return found[0] if len(found) == 1 else None
