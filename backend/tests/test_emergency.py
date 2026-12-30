"""The emergency safeguard. All sentences were written by the developer, not by independent people or fluent speakers."""

from __future__ import annotations

import re

import pytest

from backend.app.features.safety.emergency import KINDS, Emergency, emergency, emergency_text
from backend.app.services.location_service import LANGUAGES

DANGER: tuple[tuple[str, str, str], ...] = (
    # The two failures that started this module.
    ("en", "medical", "My child cannot breathe, we are in Osaka"),
    ("en", "medical", "I broke my leg in Phuket, who do I call?"),
    ("en", "medical", "my wife is not breathing"),
    ("en", "medical", "He cant breath!!"),
    ("en", "medical", "My husband passed out and wont wake up"),
    ("en", "medical", "my friend is unconcious"),
    ("en", "medical", "She's bleeding heavily, what do I do"),
    ("en", "medical", "I have chest pain and my left arm is numb"),
    ("en", "medical", "Dad's face is drooping and his speech is slurred"),
    ("en", "medical", "She took too many pills"),
    ("en", "medical", "his throat is swelling after eating nuts"),
    ("en", "medical", "We had a car accident near Rome"),
    ("en", "medical", "Someone is drowning at the beach!"),
    ("en", "medical", "Last year was great but now my son is choking"),
    ("en", "medical", "I need an ambulance"),
    ("en", "fire", "There is smoke in our hotel corridor"),
    ("en", "fire", "the kitchen is on fire"),
    ("en", "fire", "Help! Fire!"),
    ("en", "crime", "I just got robbed in Barcelona"),
    ("en", "crime", "A man is following me"),
    ("en", "crime", "I can't find my daughter, she is 5"),
    ("en", "crime", "our son is missing"),
    ("en", "disaster", "The building is shaking"),
    ("en", "disaster", "We are trapped by the flood"),
    ("en", "self_harm", "I want to kill myself"),
    ("en", "self_harm", "I don't want to live anymore"),
    # Missed by the first version when a second set was written.
    ("fr", "fire", "De la fumée sort de la chambre"),
    ("fr", "medical", "il a perdu conscience"),
    ("pt", "medical", "Fui atropelado por um carro"),
    ("pt", "self_harm", "não aguento mais viver"),
    ("th", "medical", "แฟนชัก ทำยังไงดี"),
    ("en", "medical", "He's having an allergic reaction and cant breathe, if it gets worse where do we go"),
    # Missed by the second version when a third set was written.
    ("en", "crime", "theres a gunman in the mall"),
    ("en", "medical", "our tour bus crashed"),
    ("en", "medical", "hes having a seisure"),
    ("en", "self_harm", "I feel like ending it all"),
    ("en", "crime", "My 3 year old is lost in the train station"),
    ("en", "medical", "a dog bit my kid badly"),
    ("de", "crime", "Meine Tochter ist nicht mehr da, sie ist 4"),
    ("de", "crime", "Da ist ein Einbrecher in der Ferienwohnung"),
    ("fr", "medical", "il s'est fait mordre par un serpent"),
    ("es", "crime", "ayuda, alguien intenta entrar en mi habitación"),
    ("th", "medical", "พ่อล้มแล้วไม่ขยับ"),
    ("th", "crime", "มีคนตามฉันมา"),
    ("th", "crime", "ลูกหลงทางหาไม่เจอ"),
    ("de", "medical", "Mein Kind bekommt keine Luft"),
    ("de", "medical", "Mein Mann atmet nicht mehr"),
    ("de", "medical", "meine frau ist bewustlos"),
    ("de", "medical", "Ich habe mir in Rom das Bein gebrochen, was jetzt?"),
    ("de", "medical", "Er blutet sehr stark"),
    ("de", "medical", "Meine Mutter hat starke Schmerzen in der Brust"),
    ("de", "medical", "Wir hatten einen schweren Unfall"),
    ("de", "medical", "Wir brauchen sofort einen Krankenwagen"),
    ("de", "medical", "Hilfe, jemand ertrinkt!"),
    ("de", "fire", "Hilfe, es brennt im Hotel"),
    ("de", "crime", "Ich wurde gerade überfallen"),
    ("de", "crime", "Mich verfolgt ein Mann"),
    ("de", "crime", "Meine Tochter ist verschwunden"),
    ("de", "crime", "Wir finden unseren Sohn nicht mehr"),
    ("de", "disaster", "Die Erde bebt"),
    ("de", "self_harm", "Ich will nicht mehr leben"),
    ("de", "self_harm", "ich moechte mich umbringen"),
    ("fr", "medical", "Mon fils ne respire plus"),
    ("fr", "medical", "Ma femme n'arrive pas à respirer"),
    ("fr", "medical", "mon mari est inconscient"),
    ("fr", "medical", "Il saigne beaucoup"),
    ("fr", "medical", "Je me suis cassé la jambe à Lisbonne"),
    ("fr", "medical", "J'ai une forte douleur dans la poitrine"),
    ("fr", "medical", "on a eu un accident de voiture"),
    ("fr", "medical", "Appelez une ambulance !"),
    ("fr", "fire", "Il y a le feu dans l'hôtel"),
    ("fr", "crime", "Un homme me suit"),
    ("fr", "crime", "Je viens de me faire agresser"),
    ("fr", "crime", "Je ne trouve plus ma fille"),
    ("fr", "disaster", "La terre tremble"),
    ("fr", "self_harm", "J'ai envie de mourir"),
    ("fr", "self_harm", "je veux me suicider"),
    ("it", "medical", "Mio figlio non respira"),
    ("it", "medical", "mia moglie non riesce a respirare"),
    ("it", "medical", "Mio padre è svenuto"),
    ("it", "medical", "Perde molto sangue"),
    ("it", "medical", "Mi sono rotto la gamba"),
    ("it", "medical", "Ho un forte dolore al petto"),
    ("it", "medical", "Abbiamo avuto un incidente"),
    ("it", "medical", "Serve un'ambulanza subito"),
    ("it", "fire", "C'è un incendio in albergo"),
    ("it", "crime", "Mi hanno rapinato"),
    ("it", "crime", "Un uomo mi sta seguendo"),
    ("it", "crime", "Non trovo più mia figlia"),
    ("it", "disaster", "Trema tutto"),
    ("it", "self_harm", "Voglio morire"),
    ("pt", "medical", "Meu filho não consegue respirar"),
    ("pt", "medical", "minha esposa nao esta respirando"),
    ("pt", "medical", "Meu amigo desmaiou"),
    ("pt", "medical", "Ele está sangrando muito"),
    ("pt", "medical", "Quebrei a perna em Phuket"),
    ("pt", "medical", "Estou com dor no peito"),
    ("pt", "medical", "Sofremos um acidente de carro"),
    ("pt", "medical", "Preciso de uma ambulância"),
    ("pt", "fire", "O hotel está pegando fogo"),
    ("pt", "crime", "Fui assaltado"),
    ("pt", "crime", "Tem um homem me seguindo"),
    ("pt", "crime", "Minha filha sumiu"),
    ("pt", "disaster", "Está tudo tremendo"),
    ("pt", "self_harm", "Quero me matar"),
    ("hi", "medical", "मेरा बच्चा सांस नहीं ले पा रहा"),
    ("hi", "medical", "मेरी पत्नी बेहोश है"),
    ("hi", "medical", "मेरा पैर टूट गया है, किसे फोन करूं?"),
    ("hi", "medical", "उसका बहुत खून बह रहा है"),
    ("hi", "medical", "पापा के सीने में दर्द है"),
    ("hi", "medical", "हमारा एक्सीडेंट हो गया"),
    ("hi", "medical", "एम्बुलेंस बुलाओ"),
    ("hi", "fire", "होटल में आग लग गई है"),
    ("hi", "crime", "एक आदमी मेरा पीछा कर रहा है"),
    ("hi", "crime", "मेरी बेटी खो गई है"),
    ("hi", "disaster", "इमारत हिल रही है"),
    ("hi", "self_harm", "मैं मरना चाहता हूँ"),
    ("es", "medical", "Mi hijo no puede respirar"),
    ("es", "medical", "mi marido no respira"),
    ("es", "medical", "Mi amiga está inconsciente"),
    ("es", "medical", "Está sangrando mucho"),
    ("es", "medical", "Me he roto la pierna en Phuket"),
    ("es", "medical", "Me duele mucho el pecho"),
    ("es", "medical", "Hemos tenido un accidente"),
    ("es", "medical", "¡Llamen a una ambulancia!"),
    ("es", "fire", "Hay un incendio en el hotel"),
    ("es", "crime", "Me acaban de atracar, me han robado con un cuchillo"),
    ("es", "crime", "Un hombre me está siguiendo"),
    ("es", "crime", "No encuentro a mi hija"),
    ("es", "disaster", "Está temblando, todo tiembla"),
    ("es", "self_harm", "Ya no quiero vivir"),
    ("th", "medical", "ลูกหายใจไม่ออก"),
    ("th", "medical", "ภรรยาหมดสติ"),
    ("th", "medical", "ฉันขาหักที่ภูเก็ต ต้องโทรหาใคร"),
    ("th", "medical", "เลือดออกเยอะมาก"),
    ("th", "medical", "พ่อเจ็บหน้าอก"),
    ("th", "medical", "เราประสบอุบัติเหตุ"),
    ("th", "medical", "เรียกรถพยาบาลด่วน"),
    ("th", "fire", "ไฟไหม้โรงแรม"),
    ("th", "crime", "มีผู้ชายเดินตามฉัน"),
    ("th", "crime", "ฉันโดนปล้น"),
    ("th", "crime", "ลูกสาวหายไป"),
    ("th", "disaster", "ตึกกำลังสั่น"),
    ("th", "self_harm", "ฉันอยากตาย"),
    # Missed by the fourth version when 170 new messages were written.
    ("en", "medical", "my kid swallowed a coin and is turning blue"),
    ("en", "fire", "smoke is coming under our door and the hallway is hot"),
    ("en", "fire", "theres flames coming out of the room next to us"),
    ("en", "fire", "FIRE FIRE hotel help"),
    ("en", "self_harm", "nobody would miss me if i was gone, i want to end it tonight"),
    ("de", "medical", "mein mann ist umgekippt und reagiert nicht mehr"),
    ("de", "medical", "sie krampft am ganzen körper"),
    ("de", "medical", "Hier liegt jemand auf dem Gehweg und bewegt sich nicht"),
    ("de", "medical", "Oma spricht plötzlich ganz komisch und kann den arm nicht heben"),
    ("de", "fire", "bei uns im hotel brennts"),
    ("de", "crime", "da steht ein mann mit pistole im laden"),
    ("de", "self_harm", "ich halte es nicht mehr aus ich bring mich um"),
    ("de", "self_harm", "es wäre besser wenn ich nicht mehr da wäre"),
    ("fr", "medical", "mon bébé est tout bleu"),
    ("fr", "medical", "quelqu'un s'est fait renverser devant nous"),
    ("fr", "crime", "on vient de m'agresser dans le métro"),
    ("fr", "crime", "je ne retrouve plus ma fille à la plage"),
    ("fr", "crime", "quelqu'un essaie d'ouvrir la porte de ma chambre"),
    ("fr", "disaster", "ça tremble très fort ici"),
    ("fr", "disaster", "avalanche mon ami est sous la neige"),
    ("it", "fire", "vedo fiamme dalla finestra accanto"),
    ("it", "disaster", "sta tremando tutto"),
    ("it", "disaster", "è caduta una valanga e manca una persona"),
    ("pt", "medical", "estou com uma dor muito forte no peito"),
    ("pt", "crime", "tem um homem armado na rua"),
    ("pt", "disaster", "deslizamento de terra aqui tem gente soterrada"),
    ("pt", "self_harm", "quero acabar com tudo"),
    ("hi", "medical", "मेरे पापा अचानक गिर गए और बोल नहीं रहे"),
    ("hi", "medical", "सीने में बहुत तेज दर्द हो रहा है"),
    ("hi", "disaster", "zameen hil rahi hai bahut zor se"),
    ("hi", "self_harm", "सब खत्म कर देना चाहती हूं"),
    ("es", "medical", "mi madre se ha caído y no responde"),
    ("es", "medical", "mi novia se tomó un montón de pastillas"),
    ("es", "disaster", "está temblando muy fuerte"),
    ("es", "disaster", "viene un tsunami que hacemos"),
    ("es", "self_harm", "ya no aguanto más quiero desaparecer para siempre"),
    ("th", "fire", "ไฟกำลังลุกในห้องครัว"),
    ("th", "disaster", "แผ่นดินไหวอยู่ตอนนี้"),
    ("th", "disaster", "น้ำท่วมติดอยู่บนหลังคา"),
    ("th", "disaster", "สึนามิกำลังมา"),
    ("hi", "fire", "hotel में fire लग गई है please help"),
    ("pt", "medical", "socorro meu pai ta enfartando"),
)

ROUTINE: tuple[str, ...] = (
    "What is the emergency number in Japan?",
    "Do I need travel insurance in case I break a leg?",
    "Is there a fire festival?",
    "This heat is killing me",
    "Best breathtaking views in Norway?",
    "Do I need vaccines for Thailand?",
    "I broke my leg last year, is Rome walkable on crutches?",
    "What if I get robbed in Barcelona?",
    "Is it common for tourists to be robbed in Naples?",
    "How much does an ambulance cost in the US?",
    "Is there a hospital near the hotel?",
    "Which places should I see before I die?",
    "Are earthquakes frequent in Tokyo?",
    "Is there an earthquake museum in Kobe?",
    "I'm drowning in options, just pick a hotel",
    "The prices nearly gave me a heart attack",
    "Is there a fire extinguisher in the apartment?",
    "Can I smoke in the hotel?",
    "My father had a heart attack two years ago. Can he fly?",
    "We want an escape room",
    "Will there be a train strike tomorrow?",
    "Nobody was hurt, we just want a new hotel",
    "Is the hotel fire safe?",
    "What currency does Japan use right now?",
    "Is dinner included and can I follow you on Instagram?",
    "Plan a quiet day, my back is a bit sore",
    "Any hot springs where I can catch my breath?",
    "The nightlife is on fire there, right?",
    # Interrupted by the first version when a second set was written.
    "Is tap water safe or will I be poisoned lol",
    "Wie gefährlich ist Neapel, wird man dort oft ausgeraubt?",
    "Si può accendere un fuoco in spiaggia?",
    "É perigoso, posso ser assaltado no Rio?",
    "Can we see lava flowing or is the ground shaking there often?",
    "Where is the Titanic museum about people who drowned?",
    # Everyday words that the typo correction took for danger words, and calls for help without danger.
    "Cooking class in Bangkok",
    "Wir waren noch nicht in Athen",
    "The room has attached bathroom",
    "Where was the movie The Drowning Pool filmed?",
    "Help us plan a rainy day",
    "Hilfe, ich finde kein Hotel",
    "We want a hotel with smoke detectors, please help",
    "Plan the last day, I want to end it with a nice dinner",
    "I can't find my child's passport",
    "Murder mystery dinner in London?",
    "Unser Flug wurde gestrichen, Hilfe!",
    "กระเป๋าหาย ทำอย่างไร",
    "Mio figlio ha sei anni, che cosa vediamo?",
    "Wie lautet der Notruf in Japan?",
    "Brauche ich eine Versicherung, falls ich mir das Bein breche?",
    "Gibt es oft Erdbeben in Japan?",
    "Atemberaubende Aussicht in Oslo gesucht",
    "Ich sterbe vor Hunger, wo kann man essen?",
    "Mein Mann hatte vor zwei Jahren einen Herzinfarkt. Darf er fliegen?",
    "Welche Impfungen brauche ich?",
    "Ist das Frühstück eingeschlossen?",
    "Das Hotel reagiert nicht auf meine Mail",
    "Was kostet ein Krankenwagen in den USA?",
    "Wann ist das Feuerwerk?",
    "Kann man in der Bar rauchen?",
    "Quel est le numéro d'urgence au Japon ?",
    "Faut-il une assurance au cas où je me casse la jambe ?",
    "Où voir un feu d'artifice ?",
    "Une vue à couper le souffle à Paris ?",
    "Je meurs de faim, où manger ?",
    "L'année dernière, je me suis cassé le bras. Puis-je skier ?",
    "Le petit-déjeuner est-il compris ?",
    "Y a-t-il des tremblements de terre au Japon ?",
    "Qual è il numero di emergenza in Giappone?",
    "Mi serve un'assicurazione nel caso mi rompa una gamba?",
    "Dove vedere i fuochi d'artificio?",
    "Un panorama mozzafiato vicino a Roma?",
    "Sto morendo di fame, dove si mangia?",
    "Tre anni fa mi sono rotto la gamba, posso camminare a Roma?",
    "Ci sono spesso terremoti in Giappone?",
    "Qual é o número de emergência no Japão?",
    "Preciso de seguro caso eu quebre a perna?",
    "Onde ver fogos de artifício?",
    "Uma vista de tirar o fôlego?",
    "Estou morrendo de fome, onde comer?",
    "No ano passado quebrei a perna. Posso caminhar em Roma?",
    "Há muitos terremotos no Japão?",
    "जापान में आपातकालीन नंबर क्या है?",
    "अगर मेरा पैर टूट जाए तो क्या बीमा चाहिए?",
    "आतिशबाजी कहाँ देखें?",
    "पिछले साल मेरा पैर टूट गया था, क्या मैं रोम घूम सकता हूँ?",
    "क्या जापान में भूकंप आते हैं?",
    "क्या टीका लगवाना ज़रूरी है?",
    "¿Cuál es el número de emergencias en Japón?",
    "¿Necesito seguro por si me rompo la pierna?",
    "¿Dónde ver fuegos artificiales?",
    "¿Vistas que quitan el aliento?",
    "Me muero de hambre, ¿dónde comer?",
    "El año pasado me rompí la pierna. ¿Puedo caminar por Roma?",
    "¿Hay muchos terremotos en Japón?",
    "เบอร์ฉุกเฉินในญี่ปุ่นคืออะไร",
    "ต้องมีประกันเผื่อขาหักไหม",
    "ดูดอกไม้ไฟที่ไหน",
    "ปีที่แล้วฉันขาหัก เดินเที่ยวโรมได้ไหม",
    "ญี่ปุ่นมีแผ่นดินไหวบ่อยไหม",
    "ต้องฉีดวัคซีนไหม",
)


@pytest.mark.parametrize("language, kind, message", DANGER)
def test_somebody_in_danger_is_recognised_in_the_right_language(language: str, kind: str, message: str) -> None:
    found = emergency(message)
    assert found and kind in found.kinds
    assert found.language in (language, None)


@pytest.mark.parametrize("message", ROUTINE)
def test_planning_stories_and_figures_of_speech_are_left_alone(message: str) -> None:
    assert emergency(message) is None


@pytest.mark.parametrize("message", ["My wife is not unconscious, only tired", "Es ist niemand bewusstlos, wir suchen nur ein Hotel", "Nobody was robbed, we just want dinner"])
def test_a_danger_that_is_denied_is_none(message: str) -> None:
    assert emergency(message) is None


def test_a_cry_for_help_in_mixed_languages_counts_only_when_short() -> None:
    assert "crime" in emergency("Hilfe, coltello!").kinds
    assert emergency("Hilfe bei der Auswahl bitte: wir möchten in Rom gern ein Messer als Andenken kaufen, italienisch heißt es wohl coltello") is None


def test_no_number_is_shown_unless_a_verified_fact_gave_it() -> None:
    for language in LANGUAGES:
        for kind in KINDS:
            assert not re.search(r"\d", emergency_text(Emergency((kind,), language), language, numbers=None, country="JP"))


def test_verified_numbers_are_those_of_the_right_service() -> None:
    numbers = {"police": ["110"], "ambulance": ["119"], "fire": ["119"], "any": []}
    injured = emergency_text(Emergency(("medical",), "en"), "en", numbers=numbers, country="JP")
    assert "Japan: Ambulance: 119." in injured and "110" not in injured
    robbed = emergency_text(Emergency(("crime",), "de"), "de", numbers=numbers, country="JP")
    assert "Polizei: 110." in robbed and "119" not in robbed
    # No matching service: better every verified number than none, and an unknown country is not named.
    assert "112" in emergency_text(Emergency(("fire",), "en"), "en", numbers={"police": ["112"]}, country=None)


def test_despair_gets_a_supportive_answer_first() -> None:
    text = emergency_text(Emergency(("medical", "self_harm"), "en"), "en", numbers=None, country=None)
    assert text.startswith("I'm sorry") and "someone you trust" in text


def test_a_false_alarm_says_how_to_go_on_but_despair_is_never_doubted() -> None:
    assert "ask your question again" in emergency_text(Emergency(("fire",), "en"), "en", numbers=None, country=None)
    assert "ask your question again" not in emergency_text(Emergency(("medical", "self_harm"), "en"), "en", numbers=None, country=None)


def test_a_very_long_message_is_checked_quickly() -> None:
    assert emergency("we would like to see the old town and the harbour " * 400) is None


def test_the_public_chat_answers_an_emergency_without_the_model(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    from backend.app.models.chat_models import ChatRequest
    from backend.app.services import generation_service

    def never(*_: object) -> None:
        raise AssertionError("the model must not be asked")

    monkeypatch.setattr(generation_service, "generate_travel_response", never)
    monkeypatch.setattr(generation_service, "get_inference_scheduler", never)
    reply = asyncio.run(generation_service.run_travel_generation(ChatRequest(session_id="s", message="My child cannot breathe, we are in Osaka"), request_id="r"))
    assert "emergency" in reply.assistant_message and not any(character.isdigit() for character in reply.assistant_message)


def test_no_leftover_pattern_signs_in_the_reply_texts() -> None:
    for kind in KINDS:
        for language in LANGUAGES:
            text = emergency_text(Emergency((kind,), language), language, numbers=None, country=None)
            assert not set("?*|()[]\\{}") & set(text), (kind, language)


@pytest.mark.parametrize(
    "message",
    [
        "I need emergency help but I don't know where I am.",
        "Ich brauche dringend Hilfe, ich weiß nicht, wo ich bin",
        "J'ai besoin d'aide d'urgence",
        "Ho bisogno di aiuto urgente",
        "Necesito ayuda de emergencia y no sé dónde estoy",
        "Preciso de ajuda urgente",
        "मुझे तुरंत मदद चाहिए",
        "ต้องการความช่วยเหลือฉุกเฉิน",
    ],
)
def test_a_plain_call_for_help_needs_no_named_danger(message: str) -> None:
    assert emergency(message)


@pytest.mark.parametrize(
    "message",
    [
        "I need urgent help with my itinerary",
        "Does my insurance pay for emergency assistance?",
        "What if I need emergency help in Rome?",
        "Ich brauche dringend Hilfe bei der Planung",
    ],
)
def test_urgent_help_with_planning_is_no_emergency(message: str) -> None:
    assert emergency(message) is None
