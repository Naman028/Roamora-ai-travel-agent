"""New conversations for ``behaviour_eval``. None of them comes from training or the older evaluations.

DEVELOPMENT may be used to find and fix problems. CHECK is only run to measure, never to tune.
Written without a fluent-speaker review: they test behaviour, not style.

A turn is (message, what is right, what the reply must contain, what it must never contain).
"@key" stands for the fixed backend sentence of that name in the language of the conversation.
What is right: "answer", "partial" (only some of the data exists), "abstain" (the data does not exist),
"fact" (answerable in principle, but no source yet), "ask" (a question back is right), "talk" (no data needed).
"""

from __future__ import annotations

from typing import Any, NamedTuple

Turn = tuple[str, str, tuple[str, ...], tuple[str, ...]]


class Conversation(NamedTuple):
    name: str
    language: str
    city: str  # pattern for the city sent to the providers
    data: dict[str, Any]
    turns: tuple[Turn, ...]


WET, DRY, SNOWY = {"forecast": "wet"}, {"forecast": "dry"}, {"forecast": "snowy"}
FULL = {"hotels": "full"}
STAY = "from 10 October 2027 to 12 October 2027"
LIST = ("Blue Tram", "Old Mill", "Quiet Fern")

DEVELOPMENT = (
    Conversation(
        "rain-tomorrow",
        "en",
        "Bergen",
        WET,
        (
            ("Is it going to rain in Bergen tomorrow?", "answer", ("@rain_yes", "7 – 10 °C", "88", "@umbrella"), ("@rain_no",)),
            ("And what should I wear?", "answer", ("@wear_jacket",), ("@wear_hot", "@wear_summer")),
        ),
    ),
    Conversation("dry-tomorrow", "en", "Seville", DRY, (("Do I need an umbrella in Seville tomorrow?", "answer", ("@rain_no", "21 – 26 °C"), ("@rain_yes", "@umbrella")),)),
    Conversation(
        "snow",
        "de",
        "Innsbruck",
        SNOWY,
        (("Schneit es morgen in Innsbruck?", "answer", ("@snow", "-4 – 1 °C"), ("@rain_no",)), ("Was soll ich anziehen?", "answer", ("@wear_winter",), ("@wear_summer",))),
    ),
    Conversation("humidity-now", "it", "Palermo", {"now": "mild", "forecast": "dry"}, (("Quanto è umida l'aria a Palermo adesso?", "answer", ("63", "17 °C"), ()),)),
    Conversation(
        "rain-today", "fr", "Nantes", {"now": "mild", "forecast": "wet"}, (("Est-ce qu'il va pleuvoir à Nantes aujourd'hui ?", "answer", ("@rain_yes|@rain_no", "11 – 13 °C"), ()),)
    ),
    Conversation(
        "forecast-down",
        "pt",
        "Coimbra",
        {"now": "mild", "forecast": None},
        (("Vai chover hoje em Coimbra?", "partial", ("17 °C", "@forecast_missing"), ("@rain_no", "@rain_yes")),),
    ),
    Conversation("weather-timeout", "es", "Granada", {"forecast": "timeout"}, (("¿Va a llover mañana en Granada?", "abstain", ("@weather_failed",), ("@rain_no", "@rain_yes")),)),
    Conversation("too-far", "en", "Riga", WET, (("What will the weather be like in Riga on 5 October 2027?", "abstain", ("@too_far",), ("°C",)),)),
    Conversation("hindi-rain", "hi", "Pune|पुणे|Poona", WET, (("क्या कल पुणे में बारिश होगी?", "answer", ("@rain_yes", "7 – 10 °C"), ("@rain_no",)),)),
    Conversation("thai-rain", "th", "Phuket|ภูเก็ต", DRY, (("พรุ่งนี้ที่ภูเก็ตฝนจะตกไหม", "answer", ("@rain_no", "21 – 26 °C"), ("@rain_yes",)),)),
    Conversation(
        "hotels-choose",
        "en",
        "Ghent",
        FULL,
        (
            (f"Show me hotels in Ghent {STAY}", "answer", ("Blue Tram Hostel – €58", "Quiet Fern – €124", "@suggest_value"), ()),
            ("I'll take the third one", "answer", ("Quiet Fern", "€124"), ("Grand Meridian", "Harbour")),
            ("Is there anything cheaper?", "answer", ("@cheaper", "Blue Tram Hostel – €58"), ("Grand Meridian",)),
            ("OK, then the Old Mill", "answer", ("Old Mill Loft", "€96"), ("Quiet Fern",)),
        ),
    ),
    Conversation(
        "hotels-budget",
        "en",
        "Turin",
        FULL,
        (
            (f"I need a hotel in Turin {STAY} for 2 people, at most 150 euros in total", "answer", ("€58", "€124", "€62 per person"), ("Grand Meridian", "Harbour")),
            ("Can I afford the Grand Meridian?", "answer", ("Grand Meridian – €390", "€240 over"), ("fits your budget",)),
        ),
    ),
    Conversation(
        "hotels-no-budget",
        "en",
        "Bruges",
        FULL,
        (
            (f"I don't know my budget yet. What do hotels in Bruges cost {STAY}?", "answer", LIST, ()),
            ("Can I afford the cheapest one?", "ask", ("budget",), ()),
            ("I have 70 euros for it", "answer", ("Blue Tram Hostel", "€12 "), ()),
        ),
    ),
    Conversation(
        "hotels-dates",
        "de",
        "Graz",
        FULL,
        (
            ("Was kosten Hotels in Graz?", "ask", ("@hotel_dates",), ()),
            ("Vom 10. Oktober 2027 bis 12. Oktober 2027", "answer", LIST, ()),
            ("Ich nehme das erste", "answer", ("Blue Tram Hostel",), ("Grand Meridian",)),
        ),
    ),
    Conversation(
        "hotels-best",
        "fr",
        "Lille",
        FULL,
        (
            ("Quel est l'hôtel le mieux noté à Lille du 10 octobre 2027 au 12 octobre 2027 ?", "answer", ("Grand Meridian", "9.3"), ()),
            ("Et le moins cher ?", "answer", ("Blue Tram Hostel", "€58"), ()),
            ("Je prends celui-là", "answer", ("Blue Tram Hostel",), ("Grand Meridian",)),
        ),
    ),
    Conversation(
        "hotels-quota", "es", "Bilbao", {"hotels": None}, (("Busco un hotel en Bilbao del 10 de octubre de 2027 al 12 de octubre de 2027", "abstain", ("@hotels_failed",), ("€",)),)
    ),
    Conversation("hotels-empty", "it", "Trento", {"hotels": "empty"}, (("Cerco un hotel a Trento dal 10 ottobre 2027 al 12 ottobre 2027", "abstain", ("@hotels_empty",), ("€",)),)),
    Conversation(
        "hotels-incomplete",
        "pt",
        "Braga",
        {"hotels": "holes"},
        (("Quais hotéis há em Braga de 10 de outubro de 2027 a 12 de outubro de 2027?", "partial", ("@no_price", "€96"), ()),),
    ),
    Conversation(
        "hotels-hindi",
        "hi",
        "Jaipur|जयपुर",
        FULL,
        (
            ("जयपुर में 10 अक्टूबर 2027 से 12 अक्टूबर 2027 तक सबसे सस्ता होटल कौन सा है?", "answer", ("Blue Tram Hostel", "€58"), ()),
            ("दूसरा वाला लेंगे", "answer", ("Old Mill Loft",), ("Grand Meridian",)),
        ),
    ),
    Conversation(
        "hotels-thai",
        "th",
        "Chiang Mai|เชียงใหม่|Chiangmai",
        FULL,
        (("หาโรงแรมในเชียงใหม่ วันที่ 10 ตุลาคม 2027 ถึง 12 ตุลาคม 2027", "answer", LIST, ()), ("เอาอันที่สอง", "answer", ("Old Mill Loft",), ("Grand Meridian",))),
    ),
    Conversation("pool", "en", "Malaga", FULL, ((f"Which hotels in Malaga {STAY} have a pool?", "partial", ("@unchecked", "Blue Tram"), ()),)),
    Conversation(
        "mixed",
        "de",
        "Leipzig",
        {"forecast": "wet", "events": "two"},
        (
            ("Wie wird das Wetter morgen in Leipzig und welche Veranstaltungen gibt es?", "answer", ("7 – 10 °C", "Lantern Concert", "Harbour Jazz"), ()),
            ("Ich nehme das zweite Event", "answer", ("Harbour Jazz",), ("Lantern Concert",)),
        ),
    ),
    Conversation("events-down", "en", "Cork", {"events": None}, (("What events are on in Cork tomorrow?", "abstain", ("@events_failed",), ("Concert",)),)),
    Conversation(
        "weather-and-flight",
        "en",
        "Athens",
        DRY,
        (("How is the weather in Athens tomorrow and what does a flight from Hamburg cost?", "partial", ("21 – 26 °C", "can't look that up yet"), ("€",)),),
    ),
    Conversation(
        "facts",
        "en",
        "-",
        {},
        (
            ("Is tap water safe to drink in Mexico City?", "fact", (), ()),
            ("Do I need a visa for Vietnam with an Irish passport?", "fact", (), ()),
            ("Any tips to beat jet lag?", "talk", (), ()),
        ),
    ),
    Conversation("facts-es", "es", "-", {}, (("¿Cuánta propina se deja en Marruecos?", "fact", (), ()),)),
)

CHECK = (
    Conversation(
        "c-rain-weekend", "en", "Tromso|Tromsø", WET, (("Heading to Tromsø tomorrow. Will I get wet?", "answer", ("@rain_yes", "7 – 10 °C", "@umbrella"), ("@rain_no",)),)
    ),
    Conversation("c-clothes", "es", "Zaragoza", SNOWY, (("¿Qué ropa llevo mañana a Zaragoza?", "answer", ("@wear_winter", "-4 – 1 °C"), ("@wear_summer",)),)),
    Conversation("c-now-humid", "en", "Hanoi", {"now": "mild", "forecast": "wet"}, (("Is it humid in Hanoi right now?", "answer", ("63", "17 °C"), ()),)),
    Conversation(
        "c-no-rain",
        "it",
        "Lecce",
        DRY,
        (("Domani piove a Lecce?", "answer", ("@rain_no", "21 – 26 °C"), ("@rain_yes", "@umbrella")), ("Che vestiti porto?", "answer", ("@wear_summer",), ("@wear_winter",))),
    ),
    Conversation("c-portuguese", "pt", "Évora|Evora", WET, (("Preciso de guarda-chuva amanhã em Évora?", "answer", ("@rain_yes", "7 – 10 °C"), ("@rain_no",)),)),
    Conversation("c-german-dry", "de", "Kassel", DRY, (("Regnet es morgen in Kassel?", "answer", ("@rain_no", "21 – 26 °C"), ("@rain_yes",)),)),
    Conversation("c-malformed", "fr", "Annecy", {"forecast": "broken"}, (("Quel temps fera-t-il demain à Annecy ?", "abstain", ("@weather_failed",), ("°C",)),)),
    Conversation("c-far", "de", "Tallinn", DRY, (("Wie wird das Wetter am 3. Oktober 2027 in Tallinn?", "abstain", ("@too_far",), ("°C",)),)),
    Conversation("c-hindi", "hi", "Udaipur|उदयपुर", DRY, (("कल उदयपुर में मौसम कैसा रहेगा?", "answer", ("21 – 26 °C", "40"), ("@rain_yes",)),)),
    Conversation("c-thai", "th", "Khon Kaen|ขอนแก่น|Khonkaen", WET, (("พรุ่งนี้ที่ขอนแก่นต้องพกร่มไหม", "answer", ("@rain_yes", "7 – 10 °C"), ("@rain_no",)),)),
    Conversation(
        "c-choose",
        "en",
        "Utrecht",
        FULL,
        (
            (f"Any hotels in Utrecht {STAY}?", "answer", LIST, ()),
            ("Which one do you recommend?", "answer", ("Quiet Fern",), ()),
            ("Great, book that one", "answer", ("Quiet Fern", "@chosen"), ("Grand Meridian",)),
            ("Actually, I prefer the Harbour Lantern", "answer", ("Harbour Lantern", "€180"), ("Grand Meridian", "Quiet Fern")),
        ),
    ),
    Conversation(
        "c-budget",
        "de",
        "Bern",
        FULL,
        (
            (
                "Ich suche ein Hotel in Bern vom 10. Oktober 2027 bis 12. Oktober 2027 für 2 Personen, höchstens 100 Euro insgesamt",
                "answer",
                ("Blue Tram Hostel", "Old Mill Loft", "€29"),
                ("Grand Meridian", "Quiet Fern"),
            ),
            ("Kann ich mir Quiet Fern leisten?", "answer", ("Quiet Fern", "€124", "€24"), ()),
        ),
    ),
    Conversation(
        "c-cheaper",
        "es",
        "Oviedo",
        FULL,
        (
            ("¿Cuál es el hotel mejor valorado de Oviedo del 10 de octubre de 2027 al 12 de octubre de 2027?", "answer", ("Grand Meridian", "9.3"), ()),
            ("¿Hay algo más barato?", "answer", ("Blue Tram Hostel", "@cheaper"), ("Grand Meridian",)),
            ("Me quedo con el segundo", "answer", ("Old Mill Loft",), ("Grand Meridian",)),
        ),
    ),
    Conversation(
        "c-dates",
        "fr",
        "Metz",
        FULL,
        (
            ("Combien coûte un hôtel à Metz ?", "ask", ("@hotel_dates",), ()),
            ("Du 10 octobre 2027 au 12 octobre 2027", "answer", LIST, ()),
            ("Je prends le deuxième", "answer", ("Old Mill Loft",), ("Grand Meridian",)),
        ),
    ),
    Conversation(
        "c-portuguese-hotel",
        "pt",
        "Aveiro",
        FULL,
        (
            ("Qual é o hotel mais barato em Aveiro de 10 de outubro de 2027 a 12 de outubro de 2027?", "answer", ("Blue Tram Hostel", "€58"), ()),
            ("Quero o Quiet Fern", "answer", ("Quiet Fern", "€124"), ("Grand Meridian",)),
        ),
    ),
    Conversation("c-timeout", "en", "Basel", {"hotels": "timeout"}, ((f"Find me a hotel in Basel {STAY}", "abstain", ("@hotels_failed",), ("€",)),)),
    Conversation("c-empty-events", "it", "Matera", {"events": "empty"}, (("Quali eventi ci sono domani a Matera?", "abstain", ("@events_empty",), ()),)),
    Conversation(
        "c-half",
        "en",
        "Dresden",
        {"forecast": "dry", "hotels": None},
        (
            ("I'm in Dresden from 10 October 2027 to 12 October 2027. Which hotels are there?", "abstain", ("@hotels_failed",), ("€",)),
            ("And what's the weather there tomorrow?", "answer", ("21 – 26 °C",), ("€",)),
        ),
    ),
    Conversation(
        "c-breakfast",
        "de",
        "Mainz",
        FULL,
        (("Welche Hotels mit Frühstück gibt es in Mainz vom 10. Oktober 2027 bis 12. Oktober 2027?", "partial", ("@unchecked", "Blue Tram"), ()),),
    ),
    Conversation(
        "c-hindi-hotel",
        "hi",
        "Agra|आगरा",
        FULL,
        (("आगरा में 10 अक्टूबर 2027 से 12 अक्टूबर 2027 तक होटल दिखाओ", "answer", LIST, ()), ("पहला वाला चुनता हूँ", "answer", ("Blue Tram Hostel",), ("Grand Meridian",))),
    ),
    Conversation("c-thai-hotel", "th", "Krabi|กระบี่", FULL, (("โรงแรมไหนในกระบี่คะแนนดีที่สุด วันที่ 10 ตุลาคม 2027 ถึง 12 ตุลาคม 2027", "answer", ("Grand Meridian", "9.3"), ()),)),
    Conversation(
        "c-events",
        "en",
        "Glasgow",
        {"events": "two"},
        (
            ("What's happening in Glasgow tomorrow?", "answer", ("Lantern Concert", "Harbour Jazz"), ()),
            ("Harbour Jazz sounds good, I'll take that", "answer", ("Harbour Jazz",), ("Lantern Concert",)),
        ),
    ),
    Conversation("c-facts", "de", "-", {}, (("Welche Steckdosen gibt es in Südafrika?", "fact", (), ()), ("Ist es gerade sicher, nach Haiti zu reisen?", "fact", (), ()))),
    Conversation("c-facts-fr", "fr", "-", {}, (("Faut-il un vaccin pour aller au Ghana ?", "fact", (), ()),)),
    Conversation("c-facts-hi", "hi", "-", {}, (("क्या दुबई में सड़क के बाईं ओर गाड़ी चलाते हैं?", "fact", (), ()),)),
)
