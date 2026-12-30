"""Example texts in the format of the training texts. Written for the public repository; none of them is training data."""
from __future__ import annotations

from backend.fine_tuning.v2.candidate_data.languages import LANGUAGE_ORDER, ReviewLanguage, parse_questions, parse_travel
from backend.fine_tuning.v2.contracts import LanguageCode

# family | question | answer. ``{w1.temperature}`` cites a fact of the provider; the backend inserts the value.
_QUESTIONS: dict[LanguageCode, str] = {
    "en": """
weather_now | How warm is it in <city> at this moment? | <city> has {w1.condition} and {w1.temperature} at the moment.
weather_coat | Will I be cold in <city> today without a coat? | Today brings {w1.condition} and {w1.temperature}, so take a coat.
hotel_best_rated | Which hotel in <city> has the best reviews from <date> to <out>? | {best.name} has the best reviews: {best.rating}.
flight_price | What would I pay to fly from <origin> to <city> on <date>? | You would pay {f1.price} with {f1.airline} or {f2.price} with {f2.airline}.
restaurants | Where can I have dinner in <city>? | For dinner there is {p1.name} or {p2.name}.
attractions | What is worth seeing in <city>? | Have a look at {p1.name} and {p2.name}.
tipping | Do people tip in <city>? | I have no checked source for that.
trip_weather | - | During your trip: {w1.condition}, {w1.temperature}.
pick | - | I would take {best.name}.
plan_ready | - | Your day plan is done.
plan_changed | - | Only the day you named is different now.
no_data | - | I have no checked data for this, so I leave it open.
""",
    "pt": "weather_coat | Vou passar frio em <city> hoje se não levar casaco? | Hoje: {w1.condition} e {w1.temperature}. Leva um casaco.",
    "hi": """
weather_coat | क्या आज <city> में बिना कोट के ठंड लगेगी? | आज {w1.condition} और {w1.temperature} है, इसलिए कोट ले जाइए।
hotel_best_rated | <date> से <out> तक <city> में किस होटल की समीक्षाएँ सबसे अच्छी हैं? | {best.name} की समीक्षाएँ सबसे अच्छी हैं: {best.rating}।
""",
    "th": """
weather_now | ตอนนี้ที่<city>อุ่นแค่ไหน | ตอนนี้ที่<city> {w1.condition} {w1.temperature}
tipping | คนที่<city>ให้ทิปกันไหม | ฉันไม่มีแหล่งข้อมูลที่ตรวจสอบแล้วในเรื่องนี้
""",
}
QUESTIONS = {language: parse_questions(_QUESTIONS.get(language, "")) for language in LANGUAGE_ORDER}

LANGUAGE_DRAFTS: dict[LanguageCode, ReviewLanguage] = {
    "en": ReviewLanguage(
        conversation=("I prefer quiet places. What can you do for me?", "How do I start planning a holiday?"),
        weather=("How will the weather be while I am there?", "Should I expect rain on those days?"),
        places=("Show me restaurants where my trip goes.", "Show me sights where my trip goes."),
        clarification=("Plan a trip to Newport, I am not sure which one.", "Book that one, though I forgot which hotel it was."),
        budget=("I can spend EUR 0 on a room. Look for a hotel for my trip.", "Can I afford this hotel? It shows no price."),
        grounding=("Take the hotel that fits my budget.", "Take the flight that suits me best."),
        planning=("Put one sight on each day of my trip.", "Give me another activity on the second day and leave the rest."),
        failure=("Look for restaurants where my trip goes.", "What is the forecast for my trip next winter?"),
        question=("Which Newport is it?", "Which hotel was it?"),
        help="I can sort your wishes and tell you which details are still missing.",
    ),
}

# cell | question, and "= cell | answer" for the shared answer of a cell.
_TRAVEL = """
w_now | How warm is it in <city> at this moment?
h_budget | Which hotel can we afford on this trip?
x_weather | Is it windy in <city> at this moment?
ed_replace | On day <day>, put something other than <place>.
ed_add | Give day <day> another sight.
ed_remove | Take <place> out of day <day>.
ed_move | Shift <place> from day <day> to day <day2>.
sel_cheap | We take the cheaper of the two.
= w_now | <city> has {w1.condition} and {w1.temperature} at the moment.
= h_budget | {best.name} stays within your budget with {best.price_total} in total.
= x_weather | The weather service for <city> does not answer, so I leave it open.
= ed_replace | {new.name} now stands in for {old.name}.
= ed_add | {new.name} is now part of that day.
= ed_remove | {old.name} is no longer part of that day.
= ed_move | {old.name} is now on the other day.
= sel_name | Noted: {best.name}.
"""
TRAIN = {language: parse_travel(_TRAVEL if language == "en" else "") for language in LANGUAGE_ORDER}
