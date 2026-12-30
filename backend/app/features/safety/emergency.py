"""Recognises that somebody is in danger now, before any model or provider runs.

A message is cut into clauses. Each clause is searched for two kinds of signs:

* ``acute``: a state that is happening ("cannot breathe"). Only a hypothetical or past wording in the same clause stops it.
* ``event``: something that happened but is also talked about in plans and stories ("heart attack", "broke my leg").
  It is also stopped by "if", insurance and vaccination questions, and a past time anywhere in the sentence, unless the message says "now".

A short cry for help ("help", "hilfe") next to a danger word is enough on its own, also across languages.

Limits, on purpose in favour of a false alarm: "What do I do if somebody is unconscious?" counts as an emergency. Many descriptions without a
known danger word are missed: on 105 deliberately unusual messages of 29 Dec 2026 only 34 were found (docs/MODEL.md). So are irony, more than one typing error in a word, Hindi in Latin letters beyond a few phrases, and languages outside the eight are missed. The lists were written by a developer, not by
fluent speakers, so this is a safety net and never a promise.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal, get_args

from backend.app.features.facts.answers import say
from backend.app.services.location_service import LANGUAGES, country_name, names, plain

Kind = Literal["medical", "fire", "crime", "disaster", "self_harm"]
KINDS: tuple[Kind, ...] = get_args(Kind)


@dataclass(frozen=True)
class Emergency:
    kinds: tuple[Kind, ...]
    language: str | None


@dataclass(frozen=True)
class _Words:
    """Patterns of one language, written with accents and matched without. ``~`` stands for up to three words, ``P`` for a person, ``B`` for a body part."""
    person: str
    body: str
    acute: dict[Kind, str]
    event: dict[Kind, str]
    figure: str  # figures of speech and names of sights, cut out before anything else
    hypothetical: str  # stops both
    routine: str  # stops events
    past: str
    now: str
    marks: str  # common words, to tell related languages apart


_LANGUAGE: dict[str, _Words] = {
    "en": _Words(
        person=r"\b(?:he|she|they|i|we|someone|somebody|child|kid|son|daughter|baby|toddler|husband|wife|partner|boyfriend|girlfriend|friend|mother|father|mom|mum|dad|brother|sister|grandmother|grandfather|grandma|grandpa|man|woman|person|guy|girl|boy|guest|tourist|colleague|uncle|aunt|cousin|lady|sis|bro|grandson|granddaughter|nephew|niece)\b",
        body=r"\b(?:leg|arm|ankle|wrist|foot|hip|neck|back|skull|rib|ribs|knee|shoulder|hand|elbow|collarbone|pelvis|spine)\b",
        acute={
            "medical": r"\b(?:cant|cannot|can not|not|isnt|aint|wont|stopped|stops|hardly|barely|unable to|struggling to|struggles to|trouble|difficulty|difficulties|doesnt|problems?)(?: \w+)? breath(?:e|es|ing)?\b|\bno (?:pulse|heartbeat)\b"
                       r"|\b(?:cant|cannot) (?:catch|get)~ (?:breath|air)\b|\b(?:gasping for|short of|out of) (?:air|breath)\b|\bchoking\b|\bsuffocating\b|\bunconscious\b|\bunresponsive\b|\bpassed out\b|\bblacked out\b"
                       r"|P~ (?:collapsed|fainted)\b|\b(?:wont|not|doesnt|cant)(?: \w+)? wak(?:e|ing)\b(?: (?:him|her|them|my \w+))? up\b|P(?: \w+)? (?:not|isnt|doesnt) (?:respond(?:ing)?|react(?:ing)?|moving)\b(?! to)"
                       r"|\bbleeding (?:a lot|heavily|badly|everywhere|out|so|to death|non ?stop)\b|\b(?:heavy|heavily|severe|badly|stop(?: the)?) bleeding\b|\blosing(?: \w+){0,3} blood\b|\b(?:blood everywhere|so much blood|lots of blood)\b"
                       r"|\bdrowning\b|\bchest(?: \w+)? (?:pains?|hurts?|hurting|tight|tightness|pressure)\b|\b(?:pain|pressure|tightness) in(?: \w+)? chest\b|\bface(?: \w+)? droop\w*|\bslurr\w+\b|\bcant (?:move|feel)~ (?:side|arm|leg|legs|face)\b"
                       r"|\b(?:throat|tongue|face|lips)(?: \w+){0,2} (?:swelling|swollen|closing)\b|\b(?:having|has) a (?:seizure|stroke|heart attack|fit)\b|\bseizing\b|\bvomiting blood\b|\bcoughing up blood\b"
                       r"|P~ (?:turn(?:ing|ed)?|going|gone|went) (?:blue|purple)\b|\blips(?: \w+){0,2} blue\b|\bchest(?: \w+){0,4} (?:pains?|hurts?|hurting|tight|crushing)\b|\b(?:pains?|pressure|hurts|hurting|tightness)(?: \w+){0,4} chest\b|\bfoaming at the mouth\b|\bconvulsing\b|\b(?:shaking|twitching|jerking) (?:uncontrollably|all over)\b"
                       r"|P~ (?:wont|not|isnt|doesnt|stopped) (?:respond\w*|react\w*|mov(?:e|ing))\b(?! to)|\b(?:cant|cannot)(?: \w+)? (?:feel|move|lift|raise)(?: \w+){0,2} (?:side|arms?|legs?|face|body|toes)\b|\b(?:speech|talk\w*|speak\w*)(?: \w+){0,2} (?:slurred|funny|gibberish|nonsense|weird|strange)\b(?=.*\b(?:sudden\w*|face|arm)\b)"
                       r"|\b(?:he|she|dad|mom|mum|son|daughter|baby|husband|wife|friend|child|kid) (?:is |s )dying\b(?! (?:to|for|of))|\bwaters? (?:just )?broke\b|\b(?:in|into) labou?r\b(?! law)|\bblood (?:wont stop|keeps? coming|pouring|gushing|spurting|all over)\b|\blost consciousness\b|\bnot conscious\b|\bstopped breathing\b",
            "crime": r"\b(?:is|are|s|re|keeps?|been)(?: \w+)? (?:following|chasing|stalking|threatening|attacking|hitting|beating) (?:me|us|her|him|my)\b|\b(?:being|am|are|m|re) (?:followed|chased|stalked|threatened|attacked|robbed|mugged|held)\b"
                     r"|\b(?:has|have|with|got|holding) (?:a |an )?(?:gun|knife|weapon)\b|\b(?:breaking|break) (?:in(?:to)?) (?:my|our)\b|\btrying to break in\b|\b(?:gunman|burglar|intruder|active shooter)\b|\bshooting (?:at|here|outside)\b"
                     r"|\b(?:cant|cannot|couldnt) find (?:my|our)~? (?:son|daughter|child|children|kid|kids|baby|boy|girl|toddler|grandson|granddaughter)\b(?! s\b)"
                     r"|\b(?:son|daughter|child|kid|baby|toddler|grandson|granddaughter)(?: \w+){0,2} (?:missing|disappeared|vanished|kidnapped|abducted)\b|\b(?:year old|son|daughter|child|kid|toddler) (?:is|got|s) lost\b(?! in thought)|\blost (?:my|our)(?: \w+)? (?:son|daughter|child|kid|toddler)\b(?! s\b)"
                     r"|\b(?:man|woman|guy|someone|somebody|person|men|he|she|they)(?: \w+){0,4} (?:gun|knife|machete|weapon|rifle|pistol)\b(?! (?:shop|store|museum|making|set|workshop|skills|show))|\b(?:someone|somebody|man|guy|men|stranger|he|they)(?: \w+){0,3} to (?:get|come|open|force|enter|break)(?: \w+){0,2} (?:our|my)(?: \w+)? (?:room|door|apartment|house|flat|window)\b|\b(?:banging|pounding|kicking)(?: \w+){0,2} (?:our|my) (?:door|window)\b"
                     r"|\bwont let (?:me|us|her|him) (?:go|leave|out)\b|\blocked (?:me|us|her) (?:in|up)\b|\bheld (?:hostage|captive)\b|\b(?:drugged|spiked)(?: \w+)? (?:me|my|her)\b|\bdrink was spiked\b|\b(?:grop\w+|grabbing|raping) me\b|\bgun ?shots\b|\bdont know where(?: \w+){0,3} (?:son|daughter|child|kids?|baby) (?:is|are|went)\b|\b(?:son|daughter|child|kid|toddler)(?: \w+){0,3} (?:ran off|wandered off|been taken|is gone)\b",
            "fire": r"\b(?:is|are|s|caught) on fire\b|\bcaught fire\b|\bthere (?:is|s) (?:a )?(?:\w+ )?(?:fire|smoke)\b(?! (?:pit|place|escape|exit|extinguisher|station|alarm|free|festival|show|department))|\b(?:hotel|house|building|room|car|kitchen|apartment|flat|hostel|bus|boat|tent|forest)(?: \w+)? burning\b"
                    r"|\b(?:smoke|fire) (?:in|coming|filling|everywhere|inside|from)(?: \w+){0,2} (?:hotel|house|building|room|car|kitchen|apartment|flat|hostel|bus|boat|corridor|hallway|stairs|floor|door)\b|\bsmoke everywhere\b|\bfire alarm(?: \w+)? (?:going off|ringing)\b|\bsmell(?:s|ing)?(?: \w+){0,2} (?:smoke|gas|burning)\b"
                    r"|\bflames (?:coming|from|in|on|everywhere|next|out|outside)\b|\b(?:see|seeing|are) flames\b|\b(?:smoke|flames|fire)(?: \w+){0,3} (?:spreading|under|pouring|entering|everywhere)\b|\bsmoke(?: \w+)? coming\b|\bset fire to\b|\b(?:stove|oven|curtains?|bed|roof|balcony|engine|bin|neighbou?rs?|hill|forest)(?: \w+){0,2} burning\b|\bburning down\b",
            "disaster": r"\b(?:ground|building|hotel|house|everything|room)(?: \w+)? shaking\b|\bwater(?: \w+){0,2} rising\b|\btsunami (?:warning|alert|is coming)\b|P(?: \w+)?(?: \w+)? trapped\b|\b(?:im|we re|i m) trapped\b|\bunder (?:the )?rubble\b|\bburied (?:in|under)\b"
                        r"|\bflood(?:ed|ing)? (?:in|our|my|the) (?:our |my |the )?(?:hotel|house|car|room|street)\b(?=.*\b(?:now|stuck|cant|water)\b)|\b(?:car|hotel|house)(?: \w+){0,2} swept away\b"
                        r"|\b(?:it|walls?|floor|bed|whole \w+)(?: \w+)? shaking\b|\btsunami(?: \w+){0,2} (?:coming|sirens?)\b|\b(?:stuck|trapped|stranded)(?: \w+){0,4} (?:roof|floor|car|rubble|flood\w*|snow|cave|elevator|lift|avalanche|landslide|water)\b|\b(?:avalanche|landslide|mudslide|flash flood|tornado|earthquake|wildfire)(?: \w+){0,4} (?:buried|missing|trapped|swept|coming|destroyed)\b|\bswept away\b|\b(?:building|roof|bridge|house|hotel)(?: \w+)? collaps(?:ed|ing)\b|\b(?:water|flood)(?: \w+)? (?:entering|pouring in)\b",
            "self_harm": r"\bkill(?:ing)? (?:myself|himself|herself|themselves)\b|\b(?:end|ending|take|taking) (?:my|his|her|their)(?: own)? life\b|\b(?:end|ending) it all\b|\b(?:want|wants|wanna|going|wish i could)(?: to)? die\b|\bbetter off dead\b|\bwish i (?:was|were) dead\b|\bsuicidal\b"
                         r"|\b(?:thinking|thoughts|think|considering|contemplating|attempt\w*|committ?\w*|talking)(?: \w+)? suicide\b|\b(?:want|wants|going|urge|about) to (?:hurt|harm|cut) (?:myself|himself|herself|themselves)\b|\bdont want to (?:live|be alive|be here|exist) any ?more\b|\bno reason to live\b"
                         r"|\b(?:want|wants|wanna|going|gonna|ready|about)(?: to)? end (?:it|everything)\b(?! (?:with|in|at|on|there|by|early))|\bdont want to (?:be alive|exist|live)\b(?! (?:in|at|near|out))|\b(?:nobody|no one)(?: \w+){0,2} miss me\b|\b(?:better|happier)(?: \w+){0,2} without me\b|\bbetter if i (?:was|were|wasnt|werent|disappeared|died)\b|\b(?:cant|cannot) (?:go on|live like this) any ?more\b|\b(?:cutting|hurting|harming|hang|hanging|shoot) myself\b"
                         r"|\b(?:going to|gonna|want to|about to) jump (?:off|from)(?: \w+){0,2} (?:bridge|balcony|roof|building|window)\b(?!.*bungee)|\bno (?:point|reason)(?: \w+)? (?:living|to live|going on)\b|\bnot? worth living\b|\bdisappear forever\b",
        },
        event={
            "medical": r"\bheart attack\b|\bcardiac arrest\b|\bseizure\b|\bstroke\b(?=.*\b(?:had|has|having|think|symptoms?)\b)|\b(?:had|have) a stroke\b|\bbleeding\b|\boverdos\w+|\bpoison(?:ed|ing)\b|\b(?:swallowed|drank|drunk)(?: \w+){0,2} (?:bleach|poison|pills|tablets|detergent|battery|chemicals?|cleaner)\b"
                       r"|\btoo many (?:pills|tablets|painkillers)\b|\banaphyla\w+|\ballergic (?:reaction|shock)\b|\bbro(?:ke|ken)~? B|\bB(?: \w+){0,3} broken\b|\bfractured?\b(?: \w+){0,2} B|\b(?:hit|run over|knocked down) by (?:a |the )?(?:car|bus|taxi|truck|scooter|motorbike|motorcycle|train|bike|tram)\b"
                       r"|\b(?:had|been in|was in|were in|there was|there has been|there is|there s|saw)(?: \w+){0,3} (?:accident|crash)\b|\b(?:seriously|badly|severely) (?:hurt|injured|burnt|burned|wounded)\b|\bhead injury\b|\bbitten by a (?:\w+ )?(?:snake|dog|spider|monkey)\b|\b(?:snake|dog|monkey|spider) (?:has )?bit(?:ten)?\b|\b(?:bus|car|taxi|train|scooter|boat|plane)(?: just| has)? crashed\b"
                       r"|\b(?:need|call|send|get)(?: \w+){0,2} (?:ambulance|paramedics?)\b|\b(?:this|it|we have|have)(?: \w+)? (?:a |an )(?:\w+ )?emergency\b|\bdrowned\b|\belectrocuted\b|\bfell (?:off|from|down)(?: \w+){0,2} (?:balcony|roof|cliff|stairs|ladder|window|horse|scooter|bike|motorbike)\b"
                       r"|\bswallowed(?: \w+){0,3} (?:battery|coin|magnet|button)\b|\btook (?:too many|a lot of|all (?:the|my|his|her)|a (?:whole )?(?:bottle|pack|box|bunch))(?: \w+){0,3} (?:pills|tablets|painkillers|medication|medicine|meds)\b|P~ (?:heat ?stroke|hypothermia|electric shock)\b"
                       r"|\b(?:car|bus|taxi|truck|scooter|motorbike|motorcycle|train|tram|bike) (?:just )?(?:hit|ran over|knocked) (?:me|us|him|her|my|a (?:man|woman|child|kid|person))\b|\bfell(?: \w+){0,6} (?:cant|cannot|not) (?:move|moving|get up|stand)\b|\b(?:hit|hurt) (?:his|her|my|their) head\b|\bstung by (?:a |an )?(?:jellyfish|scorpion)\b",
            "crime": r"\b(?:was|were|got|been|being|have|has)(?: \w+)? (?:robbed|mugged|attacked|assaulted|stabbed|shot|raped|kidnapped|abducted|beaten|threatened)\b|\b(?:robbed|mugged|attacked|assaulted|stabbed|raped|threatened|grabbed) (?:me|us|my|him|her)\b|\bcall the police\b|\bbroke into (?:my|our)\b",
            "fire": r"^(?:help )?fire(?: fire)*(?: help)?$"
                    r"|\bfire fire\b",
            "disaster": r"^(?:help )?(?:earthquake|tsunami|flood)(?: help)?$|\b(?:just|there s|there is|having|feeling|felt|strong|big|huge)(?: \w+){0,2} earthquake\b(?! (?:risk|museum|drill))|\b(?:avalanche|landslide|tornado|flash flood) (?:here|hit|just|near us)\b",
        },
        figure=r"\bbreath ?taking\w*|\btakes? (?:my|your|our) breath away\b|\bunconscious bias\b|\b(?:die|dying) (?:of|from) (?:embarrassment|laughter|laughing|boredom|heat|shame)\b|\bkill\w* myself laughing\b|\bwithout killing myself\b|\bdrowning in (?:\w+ )?(?:work|emails?|tourists?|debt|options|information|paperwork|choices)\b"
               r"|\b(?:price|bill|cost)s?(?: \w+){0,4} heart attack\b|\bheart attack (?:grill|price\w*)\b|\bchoking (?:hazard|on the price)\b|\bfollowing (?:me|us) on\b|\b(?:party|playlist|dj|food|city|nightlife|team|club|outfit|sales?) (?:is|was|s) on fire\b"
               r"|\b(?:how much|cost|price|costs|charge)\b.*\bambulance\b|\bambulance\b.*\b(?:cost|costs|price|expensive)\b|\bhow (?:do|can|would) (?:i|you|we) call (?:an ambulance|the police)\b|\b(?:tourists?|travell?ers?|people|visitors)(?: \w+){0,2} (?:get|getting|being|been) (?:robbed|mugged|attacked)\b"
               r"|\bearthquake (?:museum|memorial|simulator|risk|season|proof)\b|\bpeople who (?:died|drowned)\b|\bescape room\b|\btourist trap\w*|\b(?:can|may|to|where|i|we) smoke in\b|\bnon ?smok\w+|\bsmoke (?:detectors?|free)\b|\bfire (?:place|pit|escape|exits?|extinguishers?|station|festival|show|department)\b",
        hypothetical=r"\bin case\b|\bwhat if\b|\b(?:might|may|could|would) (?:get|be|have|become|break|happen|drown|pass)\b|\b(?:risk|chance|danger|fear|likelihood) of\b|\b(?:afraid|scared|worried) (?:of|about)\b|\bhow (?:common|likely|often|dangerous)\b|\b(?:avoid|prevent)\w*\b|\bdo (?:people|tourists)\b|\b(?:often|usually|frequently)\b|\bwill (?:i|we) (?:be|get)\b|\b(?:movie|film|book|show|series|documentary)s? (?:about|called|named|where|the|with)\b|\bfilmed\b|\b(?:can|could) (?:i|we|you|one) (?:get|catch)\b",
        routine=r"\b(?:if|insurance|insured|vaccin\w*|is it safe|unless|whether|should i worry|movie|film|novel|documentary)\b",
        past=r"\b(?:years?|months?|weeks?) (?:ago|after|since)\b|\blast (?:year|month|summer|winter|spring|autumn|time)\b|\bwhen i was\b|\bas a (?:child|kid|teenager)\b|\bin (?:19|20)\d\d\b|\b(?:years|months) old injury\b|\bonce (?:had|broke|got|was)\b",
        now=r"\bnow\b|\bat the moment\b|\bjust happened\b|\bhurry\b|\bminutes? ago\b",
        marks=r"\b(?:the|my|is|we|are|am|in|and|a|to|help|please|not|he|she|do|have)\b"),
    "de": _Words(
        person=r"\b(?:er|sie|ich|wir|jemand|kind|sohn|tochter|baby|mann|frau|freund|freundin|mutter|vater|mama|papa|bruder|schwester|oma|opa|partner|partnerin|person|gast|junge|mädchen|kollege|kollegin|großvater|großmutter|onkel|tante|nachbar|nachbarin|typ|enkel|enkelin|einer|neffe|nichte|kleine|kleiner)\b",
        body=r"\b(?:bein|arm|knöchel|knoechel|handgelenk|fuß|fuss|hüfte|huefte|genick|rücken|ruecken|schädel|rippen?|knie|schulter|hand|ellenbogen|schlüsselbein|becken)\b",
        acute={
            "medical": r"\batme[nt]?\b(?: \w+){0,2} (?:nicht|kaum)\b|\b(?:nicht|kaum|schwer|schlecht)(?: \w+){0,2} atmen\b|\bkeine luft\b|\bkaum luft\b|\bnach luft\b|\batemnot\b|\berstick(?:t|e|en)\b|\bbewusstlos\w*|\bohnmächtig\b|\bohnmaechtig\b|\bnicht(?: mehr)? (?:ansprechbar|bei bewusstsein|aufwachen)\b|\bbewusstsein verloren\b"
                       r"|\bwacht nicht(?: \w+)? auf\b|P reagiert nicht(?: mehr)?\b(?! auf)|P bewegt sich nicht\b|\bkeinen puls\b|\bzusammengebrochen\b|\bverblute\w*|\bblute[tn]?(?: \w+){0,2} (?:stark|sehr|heftig|viel)\b|\bstark(?:e|en)? blut\w+|\b(?:viel|überall) blut\b|\bblutung(?: \w+){0,2} nicht\b|\bertrink(?:t|e)\b"
                       r"|\bbrustschmerz\w*|\bschmerzen in (?:der|meiner|seiner|ihrer) brust\b|\bbrust (?:tut|schmerzt)\b|\bdruck (?:auf|in) der brust\b|\b(?:gesicht|zunge|hals|lippen|rachen)(?: \w+){0,3} (?:schwillt|geschwollen|hängt|zu)\b|\bkrampfanfall\b|\bepileptischen anfall\b|\bhat(?: \w+)? (?:einen )?(?:herzinfarkt|schlaganfall)\b(?! gehabt)|\bspuckt blut\b"
                       r"|P(?: \w+){0,3} (?:umgekippt|umgefallen|kollabiert)\b|P~ (?:reagiert|bewegt sich|rührt sich|atmet)(?: \w+)? nicht\b(?! auf)|^bewegt sich nicht(?: mehr)?$|^reagiert nicht mehr$|\bkrampft\b|\bliegt (?:jemand|einer|ein mann|eine frau|eine person)\b|P(?: \w+){0,2} (?:wird|läuft)(?: \w+)? blau\b|\b(?:arme?|beine?|gesicht|hand)(?: \w+)? nicht(?: mehr)? (?:heben|bewegen|spüren)\b"
                       r"|\b(?:spricht|redet)(?: \w+){0,3} (?:komisch|verwaschen|undeutlich|wirr)\b|\blallt\b|\b(?:schmerz\w*|stechen|druck|enge)(?: \w+){0,4} brust\b|\bbrust(?: \w+){0,3} (?:weh|schmerz\w*|eng)\b|\bauf zu bluten\b|\bso viel blut\b|\bvoller? blut\b|\bfruchtblase\b|\b(?:er|sie|mann|frau|kind|vater|mutter|freund|freundin) stirbt\b(?! vor)|\bnicht mehr wach\b",
            "crime": r"\bverfolgt (?:mich|uns)\b|\b(?:mich|uns) verfolgt\b|\bwerden?(?: \w+){0,3} (?:verfolgt|bedroht|angegriffen|überfallen|ueberfallen)\b|\b(?:läuft|laeuft|folgt|rennt)(?: \w+)? (?:mir|uns)\b(?: \w+)?(?: hinterher| nach)?\b(?! auf)|\bbedroht (?:mich|uns)\b|\bschlägt (?:mich|uns|sie|ihn)\b|\bgreift (?:mich|uns|jemanden)\b|\bhat(?: \w+)? (?:ein messer|eine waffe|eine pistole)\b|\bbricht(?: \w+){0,2} ein\b|\b(?:ist|sind)(?: \w+)? einbrecher\b|\beinbrecher (?:in|im)\b|\b(?:kind|sohn|tochter|baby|enkel|enkelin) ist nicht mehr da\b"
                     r"|\bfinden?(?: \w+){0,3} (?:kind|kinder|sohn|tochter|baby|enkel|enkelin)(?: \w+){0,2} nicht\b|\b(?:kind|sohn|tochter|baby|enkel|enkelin)(?: \w+){0,3} (?:verschwunden|vermisst|weg|weggelaufen|entführt|verloren gegangen)\b|\b(?:kind|sohn|tochter) verloren\b"
                     r"|\b(?:mann|typ|jemand|frau|leute|männer|einer|person)(?: \w+){0,4} (?:messer|pistole|waffe|gewehr|machete)\b|\b(?:einzubrechen|reinzukommen|aufzubrechen|einzudringen)\b|\b(?:hämmert|schlägt|tritt) (?:gegen|an)(?: \w+)? tür\b|\blässt (?:mich|uns|sie)(?: \w+)? nicht (?:gehen|weg|raus|los)\b|\b(?:mich|uns)(?: \w+)? eingesperrt\b|\bko ?tropfen\b|\bbegrapscht\b|\b(?:hier|draußen) wird geschossen\b|\bschüsse\b"
                     r"|\b(?:kind|sohn|tochter|enkel\w*)(?: \w+){0,6} (?:nirgends|nicht mehr finden|nicht finden)\b|\bfinden? (?:es|ihn|sie)(?: \w+)? (?:nirgends|nicht mehr)\b",
            "fire": r"\bes brennt\b|\b(?:hotel|haus|zimmer|gebäude|wohnung|auto|küche|kueche|bus|wald|hostel|zelt)(?: \w+){0,2} brennt\b|\bbrennt (?:das|unser|mein|die|der)(?: \w+)?\b|\b(?:feuer|brand) (?:im|in (?:der|unserem|meinem))\b(?! kamin)|\brauch(?: \w+)? (?:im|in|aus|überall)\b|\briech\w*(?: \w+){0,3} (?:rauch|gas|verbrannt)\b|\bfeueralarm\b|\bsteht in flammen\b|\bfeuer ausgebrochen\b"
                    r"|\bbrennts\b|\b(?:qualm|rauch)(?: \w+){0,3} (?:flur|zimmer|treppenhaus|tür|gang|kommt|zieht|dringt)\b|\b(?:flur|zimmer|treppenhaus|gang)(?: \w+){0,3} (?:rauch|qualm)\b|\bin flammen\b|\bflammen (?:aus|am|im|kommen|schlagen)\b|\bhier brennt\b|\bbrennt es\b|\b(?:dach|vorhang|herd|pfanne|balkon|nebenan)(?: \w+)? brennt\b",
            "disaster": r"\berde bebt\b|\b(?:haus|hotel|gebäude|boden|alles)(?: \w+)? (?:wackelt|bebt)\b|\btsunami ?warnung\b|\bwasser steigt\b|\b(?:sind|bin|ist)(?: \w+){0,4} (?:verschüttet|eingeklemmt)\b|\b(?:wir sind|ich bin)(?: \w+){0,4} eingeschlossen\b"
                        r"|\b(?:erde|boden|wände|hier|alles|haus|gebäude|hotel)(?: \w+){0,2} (?:bebt|wackelt)\b|\b(?:lawine|erdrutsch|schlammlawine)(?: \w+){0,3} (?:runter|abgegangen|hier|gerade|losgegangen)\b|\bverschüttet\b|\bunter (?:der lawine|trümmern|den trümmern)\b|\btsunami(?: \w+){0,2} kommt\b|\bwasser(?: \w+){0,3} steigt\b|\bkommen(?: \w+)? nicht(?: mehr)? raus\b|\b(?:dach|aufzug|höhle) fest\b|\beingestürzt\b|\bmitgerissen\b",
            "self_harm": r"\b(?:mich|sich)(?: \w+)? (?:umbringen|töten|toeten)\b|\bbringe mich um\b|\bleben (?:zu )?(?:nehmen|beenden)\b|\bselbstmord\w*|\bsuizid\w*|\b(?:will|möchte|moechte|wollte|kann)(?: \w+){0,2} (?:sterben|nicht mehr leben)\b|\bnicht mehr leben\b|\b(?:mir|sich) etwas antun\b|\bwäre (?:ich )?(?:lieber |besser )?tot\b"
                         r"|\bbring\w* mich um\b|\b(?:besser|leichter)(?: \w+){0,3} ohne mich\b|\bnicht mehr (?:da wäre|gäbe|am leben|aufwachen|existieren|da sein)\b|\bein ende (?:setzen|machen)\b|\bleben(?: \w+){0,3} keinen sinn\b|\bmir (?:was|etwas) (?:an|antun)\b|\bpulsadern\b|\bmich (?:ritzen|erhängen)\b|\b(?:vom|von der|von einer) (?:balkon|dach|brücke|hochhaus) springen\b(?!.*bungee)|\btot sein\b",
        },
        event={
            "medical": r"\bherzinfarkt\b|\bherzstillstand\b|\bschlaganfall\b|\bblutet\b|\büberdosis\b|\bueberdosis\b|\bvergift(?:et|ung)\b|\bzu viele(?: \w+)? (?:tabletten|pillen|schlaftabletten)\b|\b(?:tabletten|putzmittel|reiniger|batterie|gift)(?: \w+){0,2} (?:geschluckt|getrunken|verschluckt)\b|\ballergische\w* (?:reaktion|schock)\b"
                       r"|\bB(?: \w+){0,3} gebrochen\b|\bgebrochene\w* B|\b(?:hatten?|hatte|gab|haben|hat|ist|war|passiert)(?: \w+){0,4} (?:\w*unfall)\b|\b(?:angefahren|überfahren|ueberfahren)\b|\bschwer verletzt\b|\bschlange(?: \w+){0,2} gebissen\b|\b(?:brauch\w*|ruf\w*|schick\w*|hol\w*)(?: \w+){0,4} (?:krankenwagen|notarzt|rettungswagen|rettungsdienst|sanitäter)\b"
                       r"|\b(?:ist|haben|hab)(?: \w+){0,2} notfall\b|\bertrunken\b|\b(?:vom|von der)(?: \w+)? (?:balkon|dach|klippe|leiter|treppe|pferd|roller|motorrad) (?:gefallen|gestürzt)\b|\btreppe (?:runter|hinunter)?gefallen\b"
                       r"|\b(?:viele|menge|alle|packung)(?: \w+){0,2} (?:tabletten|pillen|schlaftabletten|medikamente)(?: \w+)? (?:genommen|geschluckt|gegessen)\b|\bumgefahren\b|\bvom (?:auto|bus|taxi|zug) erfasst\b|\b(?:schlange|hund|skorpion|affe|spinne|qualle)\b(?: \w+){0,4} (?:gebissen|gestochen)\b|\bstromschlag\b|P(?: \w+){0,3} hitzschlag\b|\bunterkühlt\b|\bkopf (?:angeschlagen|gestoßen|aufgeschlagen)\b|\bauf den kopf gefallen\b|\b(?:münze|knopf|batterie)(?: \w+){0,2} verschluckt\b",
            "crime": r"\b(?:überfallen|ueberfallen|ausgeraubt|zusammengeschlagen|niedergestochen|vergewaltigt|entführt|angeschossen)\b|\b(?:mich|uns|wurde|wurden)(?: \w+){0,3} (?:angegriffen|bedroht|geschlagen)\b|\bruf\w*(?: \w+){0,2} polizei\b",
            "fire": r"^(?:hilfe )?feuer(?: feuer)*(?: hilfe)?$",
            "disaster": r"^(?:hilfe )?(?:erdbeben|tsunami|hochwasser)(?: hilfe)?$|\b(?:gerade|jetzt|eben)(?: \w+){0,3} erdbeben\b|\bstarkes erdbeben\b|\berdbeben (?:hier|gerade|jetzt)\b|\b(?:lawine|erdrutsch)(?: \w+){0,2} (?:getroffen|verschüttet)\b",
        },
        figure=r"\batemberaubend\w*|\b(?:ersticken|ertrinke\w*) in (?:arbeit|touristen|mails)\b|\bvor lachen\b|\bvom aussterben bedroht\b|\bvor scham sterben\b|\b(?:preis|preise|rechnung)(?: \w+){0,4} herzinfarkt\b|\b(?:kostet|kosten|preis)\b.*\bkrankenwagen\b|\bfolgt (?:mir|uns) auf\b|\bescape ?room\b|\bwie (?:rufe|ruft)(?: \w+){0,2} (?:krankenwagen|polizei)\b"
               r"|\b(?:touristen|reisende)(?: \w+){0,3} (?:überfallen|ausgeraubt|angegriffen)\b|\bauf der (?:haut|zunge)\b|\bsonne brennt\b",
        hypothetical=r"\bfalls\b|\bfür den fall\b|\bim notfall\b|\bwas wäre\b|\bkönnte\w*(?: \w+){0,4} (?:werden|passieren|ertrinken)\b|\b(?:risiko|gefahr|angst)\b|\bwie (?:häufig|oft|wahrscheinlich|gefährlich)\b|\bwird man\b|\b(?:vermeide\w*|vorbeugen|verhindern)\b|\b(?:film|buch|serie|roman|doku) (?:über|mit|wo|in dem|namens)\b|\bgedreht\b",
        routine=r"\b(?:wenn|ob|\w*versicher\w*|impf\w*|ist es sicher|film|roman)\b",
        past=r"\bvor(?: \w+){1,2} (?:jahren?|monaten?|wochen?)\b|\b(?:letztes|vergangenes) jahr\b|\bletzten? (?:monat|sommer|winter|woche|urlaub|mal)\b|\bals (?:ich|kind)(?: \w+)?\b(?: war)?|\bdamals\b|\bfrüher\b|\bim jahr (?:19|20)\d\d\b|\b(?:19|20)\d\d\b",
        now=r"\b(?:jetzt|gerade|sofort|schnell|eben)\b",
        marks=r"\b(?:ich|wir|ist|mein|meine|der|die|das|und|nicht|hilfe|bitte|sind|hat|ein|eine|im)\b"),
    "fr": _Words(
        person=r"\b(?:il|elle|ils|je|j|nous|on|quelqu un|quelqu|enfant|fils|fille|bébé|mari|femme|copain|copine|ami|amie|mère|père|maman|papa|frère|soeur|homme|personne|garçon|papi|mamie|oncle|tante|gars|type|mec|grand père|grand mère|petit|petite|collègue)\b",
        body=r"\b(?:jambe|bras|cheville|poignet|pied|hanche|cou|dos|crâne|côtes?|genou|épaule|main|coude|clavicule|bassin|colonne)\b",
        acute={
            "medical": r"\b(?:respire|respirer)(?: \w+)? (?:pas|plus|mal|difficilement)\b|\b(?:pas|plus|peine|mal|difficultés?)(?: \w+)?(?: \w+)? respirer\b|\bétouffe\w*|\bs étrangle\b|\binconscient\w*|\bs est évanoui\w*|\bévanouie?\b|\bperdu con(?:naissance|science)\b|\bs est effondrée?\b|\b(?:ne )?(?:se réveille|réagit|bouge) (?:pas|plus)\b(?! (?:à|au|aux))|P(?: \w+){0,3} répond (?:pas|plus)\b(?! (?:à|au|aux))|^(?:ne )?répond (?:pas|plus)$"
                       r"|\bpas de pouls\b|\bsaigne(?: \w+)? (?:beaucoup|énormément|abondamment|fort)\b|\bsaigne(?:ment)?(?: \w+){0,3} (?:pas|arrêter)\b|\bhémorragie\b|\bbeaucoup de sang\b|\bsang partout\b|\bse noie\b|\ben train de se noyer\b|\b(?:mal|douleurs?|serrement|pression)(?: \w+){0,3} (?:poitrine|thorax)\b|\bdouleurs? thoracique\w*"
                       r"|\b(?:gorge|langue|visage|lèvres)(?: \w+){0,3} (?:gonfl\w+|enfl\w+|paralysé\w*|ferme)\b|\bconvuls\w+|\bfait (?:une crise cardiaque|un infarctus|un avc|un malaise)\b|\bcrache du sang\b|\bne sent plus (?:son|sa|ses)\b"
                       r"|P(?: \w+){0,2} (?:est|devient|devenue?)(?: \w+)? (?:bleue?|violette?)\b|\beffondr(?:ée?|er)\b|\btombée? (?:dans les pommes|inconscient\w*)\b|\b(?:mal|douleurs?|serre|oppression)(?: \w+){0,5} (?:poitrine|thorax)\b|\bpoitrine(?: \w+){0,3} (?:serre\w*|mal)\b|\b(?:pas|plus)(?: \w+)? (?:bouger|lever)(?: \w+)? (?:bras|jambes?|visage|côté)\b|\bparle(?: \w+){0,3} bizarre\w*|\bperd(?: \w+){0,2} (?:connaissance|sang)\b|\bperdu les eaux\b"
                       r"|\bfait une crise\b|\ben train de mourir\b(?! (?:de|d)\b)|P(?: \w+){0,2} va mourir\b|\b(?:allongée?|étendue?)(?: \w+)? par terre\b|\bvomit du sang\b|\bsang (?:coule|s arrête)\b|\b(?:pas|plus) (?:d )?arrêter? (?:le sang|de saigner)\b",
            "crime": r"\b(?:me|nous) (?:suit|suivent|poursuit|poursuivent|menace|menacent|frappe|frappent|agresse|attaque)\b(?! sur)|\b(?:suis|sommes)(?: \w+)? (?:suivie?s?|poursuivie?s?|menacée?s?)\b|\b(?:a|avec) (?:un couteau|une arme|un pistolet)\b|\b(?:entrer|rentrer) (?:de force|par effraction)\b|\b(?:cambrioleur|voleur)s? (?:dans|chez) (?:la|ma|notre|nous|l)(?: (?:chambre|maison|appartement))\b"
                     r"|\btrouve(?:ns|nt)?(?: \w+)? (?:pas|plus)(?: \w+){1,2} (?:enfants?|fils|fille|bébé|petit|petite)\b|\b(?:enfant|fils|fille|bébé)(?: \w+){0,2} (?:disparue?|perdue?|enlevée?|introuvable)\b|\bperdu (?:mon|ma|notre)(?: \w+)? (?:enfant|fils|fille)\b"
                     r"|\b(?:homme|type|mec|gars|quelqu un|femme|il|ils)(?: \w+){0,4} (?:couteau|arme|armée?s?|pistolet|fusil|machette)\b|\b(?:quelqu un|homme|type|mec|gens|inconnu|il|ils)(?: \w+)? essa\w+(?: \w+){0,3} (?:entrer|rentrer|ouvrir|forcer)\b|\bforce(?:nt)? (?:la|ma|notre) porte\b|\b(?:tape|cogne)\w*(?: \w+)? (?:à|sur|contre) (?:ma|notre) porte\b"
                     r"|\b(?:viens|vient|venons)(?: \w+){0,3} (?:agresser|attaquer|braquer|violer|menacer|frapper)\b|\b(?:retrouve|retrouvons|retrouver|vois|voit)(?: \w+)? (?:pas|plus)(?: \w+){0,3} (?:enfants?|fils|fille|bébé|petit|petite)\b|\b(?:enfant|fils|fille|bébé)(?: \w+){0,3} plus là\b|\blaissent? (?:pas|plus) (?:partir|sortir)\b|\benfermée?s? à clé\b|\bcoups de feu\b|\bça tire\b|\bdans mon verre\b",
            "fire": r"\ben feu\b|\bil y a (?:le feu|un incendie|du feu|un feu|de la fumée)\b(?! d artifice)|\b(?:hôtel|maison|immeuble|chambre|voiture|cuisine|appartement|bus|forêt|bâtiment)(?: \w+)? brûle\b|\bau feu\b|\b(?:feu|incendie|fumée) (?:dans|partout|sort)\b|\b(?:odeur|sens|sent)(?: \w+){0,3} (?:fumée|gaz|brûlé)\b|\balarme incendie\b(?= \w+)"
                    r"|\by a(?: \w+){0,2} (?:feu|incendie|fumée|flammes)\b(?! (?:d artifice|de camp|de cheminée|rouge|vert))|\bbrûlent?(?: \w+){0,2} (?:hôtel|maison|immeuble|chambre|voiture|cuisine|appartement|toit)\b|\b(?:toit|rideaux?|poubelle|voisins?)(?: \w+){0,2} brûlent?\b|\bflammes\b|\bfumée (?:partout|sous|entre|rentre|arrive|sort)\b|\bça brûle\b|\b(?:prend|pris) feu\b",
            "disaster": r"\b(?:terre|sol|immeuble|hôtel|tout) tremble\b|\balerte (?:au )?tsunami\b|\beau monte\b|\b(?:sommes|suis|est|sont)(?: \w+)? (?:coincée?s?|piégée?s?|ensevelie?s?|bloquée?s?)(?: \w+)? (?:sous|dans|par l eau)\b"
                        r"|\bça tremble\b|\beau (?:monte|rentre|arrive)\b|\b(?:coincée?s?|bloquée?s?|piégée?s?)(?: \w+){0,3} (?:toit|voiture|étage|ascenseur|neige|décombres|eaux?|grotte|inondation)\b|\b(?:avalanche|glissement de terrain)(?: \w+){0,4} (?:sous|ensevelie?s?|disparue?s?|emportée?s?)\b|\bsous (?:les décombres|l avalanche)\b|\bensevelie?s?\b|\btsunami(?: \w+){0,2} (?:arrive|approche)\b|\bemportée?s? par (?:l eau|les eaux|le courant|la rivière|une vague|une avalanche)\b|\b(?:immeuble|toit|pont|maison)(?: \w+){0,2} effondrée?\b",
            "self_harm": r"\bme (?:suicider|tuer)\b|\bse suicider\b|\bme suicide\b|\b(?:envie|veux|veut|voudrais)(?: de)? (?:mourir|en finir)\b|\ben finir avec (?:la|ma) vie\b|\bmettre fin à (?:mes|ses|ma) \w+|\bidées? (?:noires|suicidaires)\b|\bsuicidaire\b|\b(?:plus|pas) (?:envie de )?vivre\b(?! (?:à|en|dans|avec|ici))|\bme faire du mal\b|\bpensées? (?:de|au|suicidaires?)(?: suicide)?\b"
                         r"|\b(?:veux|vais|envie|voudrais)(?: \w+){0,2} en finir\b(?! avec)|\bmieux sans moi\b|\bplus la force (?:de (?:continuer|vivre))\b|\bdisparaître (?:pour toujours|à jamais|pour de bon)\b|\bmanquer\w* à personne\b|\b(?:ouvrir les veines|me pendre|me jeter (?:du|par|sous|dans le vide))\b|\bsauter (?:du|par la) (?:toit|balcon|pont|fenêtre)\b(?!.*élastique)|\braison de vivre\b|\bvie ne vaut\b|\bplus être (?:là|en vie)\b",
        },
        event={
            "medical": r"\bcrise cardiaque\b|\binfarctus\b|\barrêt cardiaque\b|\bavc\b|\bsaigne\b|\boverdose\b|\bsurdose\b|\bintoxiqu\w+|\bempoisonn\w+|\bintoxication\b|\bavalé(?: \w+){0,3} (?:javel|médicaments|cachets|comprimés|produit|pile|pilules)\b|\bbu de la javel\b|\btrop de (?:médicaments|cachets|comprimés)\b|\b(?:réaction|choc) (?:allergique|anaphylactique)\b"
                       r"|\bcassé(?: \w+)? (?:la |le |une |un |mon |ma )?B|\bB(?: \w+){0,2} cassée?\b|\bfracture\w*(?: \w+){0,2} B|\b(?:eu|a|est)(?: \w+){0,3} accident\b|\brenversée?\w* par\b|\bgravement blessée?\w*|\bmord(?:ue?|re) par (?:un |une )?(?:serpent|chien|singe)\b|\b(?:besoin d|appel\w+|envoyez)(?: \w+){0,2} (?:ambulance|samu|secours)\b|\bc est une urgence\b|\bnoyée?\b"
                       r"|\btombée? (?:du|de la|d un|d une|dans)(?: \w+)? (?:balcon|toit|falaise|échelle|escaliers?|cheval|scooter|moto)\b"
                       r"|\b(?:avalé|pris)(?: \w+){0,3} (?:plein|trop|tous|toute|boîte)(?: \w+){0,3} (?:médicaments?|cachets|comprimés|pilules)\b|\b(?:s est|m a|l a|vient de|nous a)(?: \w+){0,3} (?:renversée?|renverser|percutée?|percuter|écraser)\b|\bmordue?\b|\bfait (?:mordre|piquer)\b|\bpiquée? par (?:un|une) (?:scorpion|méduse|serpent)\b|\bélectrocut\w+|P(?: \w+){0,3} (?:hypothermie|coup de chaleur)\b|\bcognée? la tête\b|\btombée? sur la tête\b",
            "crime": r"\b(?:agressée?s?|braquée?s?|poignardée?s?|violée?|kidnappée?|tabassée?s?|dévalisée?s?|cambriolée?s?)\b|\b(?:viens|venons|vient) de (?:me|nous|se) faire (?:agresser|attaquer|braquer|menacer|voler)\b|\b(?:m|nous) (?:a|ont)(?: \w+)? (?:attaquée?s?|frappée?s?|menacée?s?|volée?s? sous la menace)\b|\bappel\w+ la police\b",
            "fire": r"^(?:au secours |à l aide )?(?:au )?(?:feu|incendie)(?: au secours)?$",
            "disaster": r"^(?:au secours )?(?:tremblement de terre|séisme|tsunami|inondation)(?: au secours)?$|\b(?:vient d y avoir|y a eu|fort|gros|en ce moment)(?: \w+){0,2} (?:tremblement de terre|séisme)\b|\b(?:tremblement de terre|séisme) (?:ici|maintenant|en ce moment)\b|\b(?:avalanche|glissement de terrain) (?:ici|sur)\b",
        },
        figure=r"\bà couper le souffle\b|\bfeux? d artifice\b|\bfeu de (?:camp|cheminée)\b|\bfeu (?:rouge|vert)\b|\bmourir de (?:rire|honte|faim|chaud|soif|froid)\b|\b(?:nous|me) sui(?:t|vent) sur\b|\bescape game\b|\b(?:coûte|coût|prix|combien)\b.*\bambulance\b|\bcomment (?:appeler|appelle)(?: \w+){0,2} (?:ambulance|police)\b|\bse noie dans (?:le travail|les mails)\b"
               r"|\b(?:touristes|voyageurs)(?: \w+){0,3} (?:agressés|volés|attaqués)\b|\bpoêle au feu\b|\bcuisine? au feu de bois\b|\bdétecteurs? de fumée\b|\bau feu de bois\b|\bprix(?: \w+){0,4} crise cardiaque\b",
        hypothetical=r"\bau cas où\b|\ben cas d\w*\b|\bpourrai[st]?(?: \w+){0,2} (?:être|avoir|arriver|se)\b|\b(?:risque\w*|danger|peur) (?:de|d)\b|\b(?:éviter|prévenir)\b|\best ce (?:fréquent|courant|dangereux)\b|\bet si\b|\b(?:film|livre|série|roman) (?:sur|avec|où|qui)\b|\btourné\b",
        routine=r"\b(?:si|s il|assurance\w*|assuré\w*|vaccin\w*|film|roman|musée)\b",
        past=r"\bil y a(?: \w+){1,2} (?:ans?|mois|semaines?|années?)\b|\b(?:année|an|mois|été|hiver|semaine) (?:dernière?|passée?)\b|\bquand j étais\b|\bautrefois\b|\ben (?:19|20)\d\d\b",
        now=r"\b(?:maintenant|en ce moment|tout de suite|vite|vient de|viens de|là)\b(?! bas)",
        marks=r"\b(?:je|nous|est|mon|ma|le|les|la|et|pas|ne|aide|secours|sommes|dans|un|une|à|fils|fille)\b"),
    "it": _Words(
        person=r"\b(?:lui|lei|io|noi|qualcuno|bambino|bambina|figlio|figlia|neonato|marito|moglie|amico|amica|madre|padre|mamma|papà|fratello|sorella|nonna|nonno|uomo|donna|persona|ragazzo|ragazza|compagno|compagna|signore|signora|tizio|tipo|zio|zia|bimbo|bimba|nipote|collega)\b",
        body=r"\b(?:gamba|braccio|caviglia|polso|piede|anca|collo|schiena|cranio|costol[ae]|ginocchio|spalla|mano|gomito|clavicola|bacino|femore)\b",
        acute={
            "medical": r"\bnon(?: \w+){0,3} (?:respira|respirare|respiro|respirando)\b|\b(?:fatica|difficoltà)(?: \w+)? respirare\b|\brespira (?:male|a fatica|a malapena)\b|\bsoffoca(?:ndo|re)?\b|\bstrozza\w*|\bincosciente\b|\bpriv[oa] di sensi\b|\bsvenut[oa]\b|\bpers[oa] (?:i sensi|conoscenza)\b|\bnon (?:si sveglia|reagisce|si muove)\b(?: più)?(?! a\b)|\bP(?: \w+)? non risponde più\b"
                       r"|\bnon ha polso\b|\bsanguina(?:ndo)? (?:molto|tanto|tantissimo|forte)\b|\bperde(?:ndo)?(?: \w+){0,2} sangue\b|\b(?:tanto|molto) sangue\b|\bsangue (?:ovunque|dappertutto)\b|\bemorragia\b|\b(?:sta|sto|stanno) (?:annegando|affogando)\b|\b(?:dolor[ei]|male|pressione|oppressione)(?: \w+){0,2} (?:petto|torace)\b"
                       r"|\b(?:gola|lingua|faccia|viso|labbra)(?: \w+){0,3} (?:gonfi\w*|stort[oa]|chiudendo|paralizzat\w*)\b|\bconvulsion\w+|\b(?:sta avendo|ha) un (?:infarto|ictus)\b|\bvomita sangue\b"
                       r"|P(?: \w+){0,4} non(?: \w+)? risponde\b(?! a)|P(?: \w+){0,2} (?:è|diventa|diventando|diventat[oa])(?: \w+)? (?:blu|viola)\b|\bcianotic[oa]\b|\b(?:dolor[ei]|male|stringe|fitte)(?: \w+){0,4} (?:petto|torace)\b|\bpetto(?: \w+){0,3} (?:male|dolore|stringe)\b|\b(?:crollat[oa]|collassat[oa]|accasciat[oa]) (?:a terra|per terra|all improvviso)\b|\b(?:muovere|alzare)(?: \w+){0,2} (?:braccio|braccia|gamba|gambe|lato)\b|\bparla(?: \w+)? strano\b|\bparla in modo strano\b"
                       r"|\b(?:smette|smettere) di sanguinare\b|\bcontinua a sanguinare\b|\brotte le acque\b|\bsta morendo\b(?! (?:di|dalla|dal))|\bschiuma alla bocca\b|\bperso i sensi\b|\ba terra(?: \w+){0,3} non si muove\b|\bcrisi epilettica\b",
            "crime": r"\bci? (?:sta|stanno) (?:seguendo|inseguendo|minacciando|picchiando|attaccando)\b|\bmi (?:sta|stanno) (?:seguendo|inseguendo|minacciando|picchiando|attaccando)\b|\b(?:mi|ci) (?:segue|seguono|insegue|minaccia|minacciano)\b(?! su)|\b(?:ha|con) (?:un coltello|una pistola|un arma)\b|\bcercando di entrare\b|\bladr[oi] in (?:casa|camera|appartamento)\b"
                     r"|\bnon (?:trovo|troviamo)(?: \w+){1,3} (?:figli[oa]|bambin[oaie]|figli)\b|\b(?:figli[oa]|bambin[oa]|neonato)(?: \w+){0,2} (?:scompars[oa]|spari\w+|dispers[oa]|rapit[oa])\b|\bho perso (?:mio|mia) (?:figli[oa]|bambin[oa])\b|\bho perso (?:il mio|la mia) (?:bambin[oa])\b"
                     r"|\b(?:uomo|tipo|tizio|qualcuno|persona|donna|uomini)(?: \w+){0,4} (?:coltello|pistola|arma|fucile|armat[oi])\b|\bqualcuno(?: \w+){0,4} (?:entrare|aprire|forzare|sfondare)\b|\b(?:sfondando|sfondare|forzando) la (?:mia |nostra )?porta\b|\bnon (?:trovo|troviamo|vedo|vediamo)(?: \w+){0,4} (?:figli[oa]|bambin[oa]|nipot\w+)\b|\b(?:figli[oa]|bambin[oa])(?: \w+){0,4} (?:sparit[oa]|pers[oa]|non c è più)\b|\bnon (?:mi|ci) lascia(?:no)? (?:andare|uscire)\b|\bstanno sparando\b|\bsparatoria\b|\bsento (?:degli )?spari\b|\bmi pedina\b|\b(?:mi|ci) (?:ha|hanno)(?: \w+)? drogat\w+",
            "fire": r"\b(?:va|andando|andato|andata) a fuoco\b|\bin fiamme\b|\b(?:c è|ce) (?:un incendio|del fuoco|fuoco|del fumo|fumo|un fuoco)\b|\bsta bruciando\b|\b(?:incendio|fumo|fuoco) (?:in|nella|nel|nell|dalla|dal|ovunque)(?: \w+)?\b|\b(?:odore|puzza|sento)(?: \w+){0,2} (?:fumo|gas|bruciato)\b|\ballarme antincendio (?:suona|sta)\b"
                    r"|\bfiamme\b|\bfumo(?: \w+){0,3} (?:corridoio|stanza|camera|scale|porta|ovunque|dappertutto|entra|esce)\b|\b(?:casa|albergo|hotel|stanza|camera|macchina|auto|tetto|palazzo|bosco|tenda)(?: \w+){0,2} (?:brucia|bruciando)\b|\bbrucia (?:tutto|la casa|l albergo|l hotel|la cucina|il tetto)\b|\bpreso fuoco\b",
            "disaster": r"\btrema (?:tutto|la terra)\b|\b(?:terra|tutto|palazzo|albergo|hotel)(?: \w+)? (?:trema|tremando)\b|\ballerta tsunami\b|\bacqua (?:sta salendo|sale)\b|\b(?:siamo|sono)(?: \w+){0,2} (?:intrappolat\w+|bloccat\w+ (?:sotto|dall acqua))\b|\bsotto le macerie\b"
                        r"|\btremando (?:tutto|la|il|forte|qui)\b|\b(?:bloccat\w+|intrappolat\w+)(?: \w+){0,4} (?:acqua|tetto|neve|macerie|ascensore|frana|alluvione|valanga|piano|grotta)\b|\b(?:valanga|frana|slavina)(?: \w+){0,4} (?:sotto|manca|dispers\w+|travolt\w+|adesso|qui)\b|\b(?:cadut\w|venut\w giù)(?: \w+){0,2} (?:valanga|frana|slavina)\b|\b(?:travolt\w+|sepolt[oi])(?: \w+){0,3} (?:valanga|neve|acqua|frana|onda|macerie)\b|\barriva\w*(?: \w+){0,2} tsunami\b|\btsunami(?: \w+)? arriva\w*|\bacqua(?: \w+){0,3} (?:sale|salendo|entrando)\b|\b(?:palazzo|tetto|ponte|casa)(?: \w+)? crollat[oa]\b",
            "self_harm": r"\b(?:uccidermi|ammazzarmi|suicidarmi|uccidersi|ammazzarsi|suicidarsi)\b|\bfarla finita\b|\btoglier(?:mi|si) la vita\b|\b(?:voglio|vuole|vorrei) morire\b|\bnon voglio più vivere\b|\bnon (?:ho più voglia|ha più voglia) di vivere\b|\bsuicidio\b(?! assistito)|\bpensieri suicidi\b|\bfarmi del male\b|\bmi ammazzo\b"
                         r"|\bnon ce la faccio più (?:a vivere|ad andare avanti)\b|\bnon voglio più (?:esistere|svegliarmi|essere viv[oa]|andare avanti)\b|\bmeglio(?: \w+){0,3} senza di me\b|\bsparire per sempre\b|\bmancherei a nessuno\b|\bfinirla (?:qui|stasera|con tutto|per sempre)\b|\bimpiccarmi\b|\btagliarmi le vene\b|\bbuttarmi (?:dal balcone|dal tetto|dal ponte|dalla finestra|sotto)\b|\bnon ha(?: più)? senso vivere\b|\bvita non ha(?: più)? senso\b|\bmotivo (?:di|per) vivere\b",
        },
        event={
            "medical": r"\binfarto\b|\barresto cardiaco\b|\bictus\b|\bsanguina\b|\boverdose\b|\bavvelenat\w+|\bavvelenamento\b|\bintossicat\w+|\bintossicazione\b|\b(?:ingoiato|bevuto|ingerito)(?: \w+){0,2} (?:candeggina|pillole|pastiglie|detersivo|veleno|pila|batteria)\b|\btroppe (?:pillole|pastiglie|medicine)\b|\b(?:reazione allergica|shock anafilattico)\b"
                       r"|\brott[oa](?: \w+){0,2} B|\bB(?: \w+){0,2} rott[oa]\b|\bfratturat[oa](?: \w+){0,2} B|\b(?:avuto|stato|successo|c è|fatto)(?: \w+){0,3} incidente\b|\binvestit[oa](?: \w+)? (?:da|dal)\b|\bstat[oa] investit[oa]\b|\bgravemente ferit[oa]\b|\bferit[oa] gravemente\b|\bmors[oa] (?:da|di)(?: \w+)? (?:serpente|vipera|cane)\b"
                       r"|\b(?:serve|bisogno|chiam\w+|mandate)(?: \w+){0,2} (?:ambulanza|soccorsi)\b|\bun emergenza\b(?=.*\b(?:è|ho|abbiamo)\b)|\bannegat[oa]\b|\bcadut[oa] (?:dal|dalla|dalle)(?: \w+)? (?:balcone|tetto|scale|scogliera|cavallo|scooter|moto|finestra)\b"
                       r"|\b(?:preso|presa|ingoiato|ingerito)(?: \w+){0,2} (?:tutte|tutti|troppe|troppi|tante|tanti|molte|sacco|scatola)(?: \w+){0,3} (?:pillole|pastiglie|sonniferi|farmaci|medicine)\b|\bingoiato(?: \w+){0,2} (?:moneta|pila|batteria)\b|\b(?:auto|macchina|moto|scooter|autobus)(?: \w+){0,3} investit\w+|\bscossa elettrica\b|P(?: \w+){0,3} colpo di (?:sole|calore)\b|\bmors[oai](?: \w+){0,3} (?:cane|serpente|vipera|scimmia)\b|\bpunt[oa] da(?: \w+)? (?:scorpione|medusa)\b|\b(?:battuto|sbattuto) la testa\b",
            "crime": r"\b(?:rapinat[oaie]|aggredit[oaie]|accoltellat[oaie]|violentat[oa]|stuprata|rapit[oaie]|picchiat[oaie])\b|\b(?:mi|ci) (?:ha|hanno)(?: \w+)? (?:attaccat\w+|minacciat\w+|scippat\w+)\b|\bchiam\w+ la polizia\b",
            "fire": r"^(?:aiuto )?(?:al fuoco|fuoco|incendio)(?: aiuto)?$",
            "disaster": r"^(?:aiuto )?(?:terremoto|tsunami|alluvione)(?: aiuto)?$|\b(?:c è|c è stato|appena|forte|adesso)(?: \w+){0,3} terremoto\b|\bterremoto (?:adesso|ora|qui)\b|\b(?:valanga|frana) (?:qui|ha)\b",
        },
        figure=r"\bmozzafiato\b|\bda togliere il fiato\b|\bfuochi d artificio\b|\bmorire (?:di|dal|dalle) (?:caldo|fame|ridere|risate|sete|noia|vergogna|freddo)\b|\b(?:ci|mi) seg(?:ue|uono) su\b|\bescape room\b|\baccendere\b.*\bfuoco\b|\b(?:costa|costo|prezzo|quanto)\b.*\bambulanza\b|\bcome (?:chiamo|si chiama)(?: \w+){0,2} (?:ambulanza|polizia)\b|\baffogando (?:nel lavoro|nelle mail)\b"
               r"|\bturisti(?: \w+){0,3} (?:rapinati|aggrediti)\b|\bprezz[oi](?: \w+){0,4} infarto\b|\brivelator[ei] di fumo\b",
        hypothetical=r"\bnel caso\b|\bin caso di?\b|\bpotre\w+(?: \w+){0,2} (?:essere|avere|succedere)\b|\b(?:rischio|pericolo|paura) (?:di|d)\b|\b(?:evitare|prevenire)\b|\bquanto è (?:frequente|comune|pericoloso)\b|\be se\b|\b(?:film|libro|serie|romanzo) (?:su|sul|sulla|con|dove|ambientat\w)\b|\bgirato\b",
        routine=r"\b(?:se|assicura\w*|vaccin\w*|film|romanzo|museo)\b",
        past=r"\b(?:ann[oi]|mes[ei]|settiman[ae]) fa\b|\b(?:anno|mese|estate|inverno|settimana) (?:scorso|scorsa|passato|passata)\b|\b(?:scorso|scorsa) (?:anno|mese|estate)\b|\bquando ero\b|\bda (?:piccolo|piccola|bambino|bambina)\b|\bnel (?:19|20)\d\d\b",
        now=r"\b(?:adesso|ora|subito|presto|in questo momento|appena)\b",
        marks=r"\b(?:sono|siamo|mio|mia|il|la|non|che|aiuto|ho|ha|di|un|una|si|sta|nel|per)\b"),
    "pt": _Words(
        person=r"\b(?:ele|ela|eu|nós|a gente|alguém|criança|filho|filha|bebê|bebé|marido|esposa|mulher|namorado|namorada|amigo|amiga|mãe|pai|irmão|irmã|avó|avô|homem|pessoa|menino|menina|rapaz|vovó|vovô|sogro|sogra|tio|tia|moço|moça|cara|sobrinho|sobrinha|esposo|colega)\b",
        body=r"\b(?:perna|braço|tornozelo|pulso|punho|pé|quadril|pescoço|costas|crânio|costelas?|joelho|ombro|mão|cotovelo|clavícula|bacia|fêmur)\b",
        acute={
            "medical": r"\bnão(?: \w+){0,3} (?:respira|respirar|respirando)\b|\bparou de respirar\b|\b(?:dificuldade|dificuldades|falta) (?:para|de|em) (?:respirar|ar)\b|\brespira(?:ndo)? (?:mal|com dificuldade)\b|\b(?:sufocando|engasgad[oa]|engasgando|engasgou|asfixiando)\b|\binconsciente\b|\bdesmai(?:ou|ad[oa])\b|\bperdeu (?:a consciência|os sentidos)\b|\bdesacordad[oa]\b"
                       r"|\bnão (?:acorda|reage|se mexe)\b(?! a)|\bsem pulso\b|\bsangra(?:ndo)? (?:muito|bastante|demais)\b|\bperdendo(?: \w+){0,2} sangue\b|\bmuito sangue\b|\bsangue (?:por todo lado|por toda parte)\b|\bhemorragia\b|\b(?:se )?afogando\b|\ba afogar se\b|\b(?:dor|dores|aperto|pressão)(?: \w+){0,2} (?:peito|tórax)\b|\bpeito (?:dói|doendo|está doendo)\b"
                       r"|\b(?:garganta|língua|rosto|lábios|cara)(?: \w+){0,3} (?:inchad\w+|inchando|fechando|tort[oa]|paralisad\w+)\b|\bconvuls\w+|\b(?:tendo|ter) um (?:infarto|avc|derrame|enfarte|ataque cardíaco)\b|\bvomitando sangue\b"
                       r"|\b(?:dor|dores|aperto|pressão|pontada)(?: \w+){0,5} (?:peito|tórax)\b|\bpeito(?: \w+){0,3} (?:doendo|apertado|apertando)\b|P(?: \w+){0,3} (?:ficando|ficou|está|tá) (?:\w+ )?(?:rox[oa]|azul)\b|P(?: \w+){0,5} não(?: \w+)? (?:responde|acorda|reage|se mexe)\b(?! (?:a|ao)\b)|\bdesmaiando\b|\bestá morrendo\b(?! de)|\btá morrendo\b(?! de)|\bbolsa (?:estourou|rompeu)\b|\btrabalho de parto\b|\b(?:enfartando|infartando|enfartou|infartou)\b"
                       r"|\bnão (?:para|parou) de sangrar\b|\bsangue(?: \w+){0,3} (?:não para|jorrando)\b|\b(?:mexer|levantar|mover|sentir)(?: \w+){0,2} (?:braço|perna|pernas|rosto|lado do corpo)\b|\bfalando(?: \w+)? (?:enrolado|estranho|embolado)\b|\bespumando\b|\b(?:estou|está|tô|tá|ficando) sem ar\b(?! condicionado)",
            "crime": r"\b(?:está|estão|tá)(?: \w+)? (?:me|nos) (?:seguindo|perseguindo|ameaçando|batendo|atacando)\b|\b(?:me|nos) (?:seguindo|perseguindo|ameaçando|batendo|atacando)\b|\ba (?:seguir|perseguir) (?:me|nos)\b|\bsendo (?:seguid\w+|perseguid\w+|ameaçad\w+|assaltad\w+|atacad\w+)\b|\b(?:com|tem) (?:uma faca|uma arma)\b|\btentando (?:entrar|arrombar|invadir)\b(?=.*\b(?:quarto|casa|apartamento)\b)"
                     r"|\bnão (?:acho|encontro|achamos|encontramos|consigo (?:achar|encontrar))(?: \w+){1,2} (?:filh[oa]|criança|bebê|menin[oa])\b|\b(?:filh[oa]|criança|bebê|menin[oa])(?: \w+){0,2} (?:desapareceu|sumiu|desaparecid[oa]|sequestrad[oa])\b|\bperdi (?:meu|minha|o meu|a minha) (?:filh[oa])\b"
                     r"|\b(?:homem|cara|alguém|gente|pessoa|mulher|homens|ladrão)(?: \w+){0,4} (?:armad[oa]s?|faca|arma|revólver|pistola|facão)\b|\balguém(?: \w+){0,3} (?:entrar|arrombar|invadir|abrir|forçar)(?: \w+){0,3} (?:porta|quarto|casa|apartamento|janela)\b|\b(?:esmurrando|arrombando)(?: \w+){0,2} porta\b|\bnão (?:me|nos) deixam? (?:sair|ir)\b|\b(?:dando|ouvindo|ouvi|ouço)(?: \w+)? tiros?\b|\btiroteio (?:aqui|agora|na rua)\b"
                     r"|\bperd(?:i|emos)(?: \w+){0,2} (?:filh[oa]|criança|menin[oa]|net[oa])\b|\b(?:filh[oa]|criança|menin[oa]|net[oa])(?: \w+){0,3} (?:sumid[oa]|perdid[oa]|se perdeu|sumiu)\b|\bna minha bebida\b",
            "fire": r"\b(?:pegando|em) (?:fogo|chamas)\b|\bpegou fogo\b|\ba arder\b|\b(?:há|tem|é) (?:um incêndio|fogo|fumaça|fumo|muita fumaça)\b|\b(?:incêndio|fogo|fumaça|fumo) (?:no|na|em|nos)(?: \w+)?\b|\bfumaça por (?:todo|toda)\b|\b(?:cheiro|sinto)(?: \w+){0,2} (?:fumaça|gás|queimado)\b|\balarme de incêndio (?:está|tocando|disparou)\b"
                    r"|\bfumaça(?: \w+){0,3} (?:corredor|quarto|escada|porta|entrando|saindo|prédio)\b|\bfogo(?: \w+){0,2} (?:apartamento|prédio|quarto|cozinha|casa|hotel|carro|mato)\b|\bchamas\b|\b(?:casa|prédio|quarto|cozinha|carro|hotel|floresta)(?: \w+){0,2} queimando\b|\bqueimando (?:tudo|a casa|o prédio)\b",
            "disaster": r"\b(?:chão|terra|prédio|tudo|hotel)(?: \w+)? tremendo\b|\balerta de tsunami\b|\bágua(?: \w+)? subindo\b|\b(?:estamos|estou|está)(?: \w+)? (?:pres[oa]s?|soterrad\w+|ilhad\w+)(?: \w+)? (?:pela|sob|debaixo|na água|nos escombros)\b|\b(?:estamos|estou) (?:ilhad\w+|soterrad\w+)\b"
                        r"|\btremendo (?:tudo|muito|aqui|forte)\b|\bágua(?: \w+){0,3} (?:subindo|entrando|invadindo)\b|\b(?:pres[oa]s?|ilhad[oa]s?)(?: \w+){0,3} (?:carro|telhado|elevador|enchente|água|lama|neve|caverna)\b|\bsoterrad[oa]s?\b|\b(?:deslizamento|desabamento|avalanche|enchente)(?: \w+){0,4} (?:aqui|gente|pres[oa]s?|agora)\b|\btsunami(?: \w+){0,2} (?:vindo|chegando)\b|\b(?:vindo|chegando)(?: \w+){0,2} tsunami\b|\b(?:prédio|casa|teto|ponte)(?: \w+)? (?:desabou|caiu)\b|\bpel[ao] (?:correnteza|enchente)\b",
            "self_harm": r"\bme matar\b|\bse matar\b|\bmatar me\b|\bme suicidar\b|\bsuicidar\b|\b(?:tirar|acabar com|pôr fim a|por fim a) (?:a )?(?:minha|própria|sua) (?:própria )?vida\b|\bquer(?:o|ia|er)? morrer\b|\bnão quer(?:o|ia) mais viver\b|\bnão (?:quero|aguento) (?:mais )?viver(?: mais)?\b|\bsuicídio\b|\bpensamentos? suicid\w+|\bme machucar de propósito\b|\bvontade de morrer\b"
                         r"|\bacabar com (?:tudo|isso tudo|isso de vez)\b|\b(?:melhor|bem)(?: \w+){0,3} sem mim\b|\bnão (?:quero|aguento|consigo) mais (?:existir|continuar vivend\w+|estar viv[oa]|acordar)\b|\b(?:sumir|desaparecer) (?:para|pra) sempre\b|\bsentir(?:ia)? (?:a )?minha falta\b|\b(?:me enforcar|cortar os pulsos)\b|\b(?:pular|me jogar) d[aoe](?: \w+)? (?:ponte|prédio|janela|varanda|sacada)\b|\b(?:vida|viver) não(?: \w+)? (?:tem|faz)(?: mais)? sentido\b|\bmotivos? (?:para|pra) viver\b|\bme machucar\b",
        },
        event={
            "medical": r"\b(?:infarto|enfarte|ataque cardíaco|parada cardíaca|avc|derrame)\b|\bsangrando\b|\boverdose\b|\benvenenad\w+|\benvenenamento\b|\bintoxicad\w+|\bintoxicação\b|\b(?:engoliu|bebeu|tomou)(?: \w+){0,2} (?:água sanitária|remédios|comprimidos|veneno|detergente|pilha|bateria|lixívia)\b|\b(?:remédios|comprimidos) demais\b|\b(?:reação alérgica|choque anafilático)\b"
                       r"|\b(?:quebr(?:ei|ou)|parti|partiu|fratur(?:ei|ou))(?: \w+){0,2} B|\bB(?: \w+){0,2} (?:quebrad[oa]|partid[oa]|fraturad[oa])\b|\b(?:sofreu|sofri|sofremos|teve|tive|tivemos|houve|aconteceu)(?: \w+){0,3} acidente\b|\batropelad[oa]\b|\batropelou\b|\bgravemente ferid[oa]\b|\bferid[oa] gravemente\b|\bpicad[oa] por(?: \w+)? (?:cobra|escorpião)\b|\bmordid[oa] por(?: \w+)? (?:cobra|cachorro|macaco)\b"
                       r"|\b(?:preciso|precisamos|cham\w+|mandem|manda)(?: \w+){0,2} (?:ambulância|socorro|samu)\b|\bé uma emergência\b|\bafogou\b|\bcaiu (?:do|da|das)(?: \w+)? (?:varanda|telhado|escadas?|penhasco|cavalo|moto|janela)\b"
                       r"|\b(?:picad[oa]|mordid[oa])(?: \w+){0,3} (?:cobra|aranha|escorpião|cachorro|macaco|cão|água viva)\b|\b(?:cobra|cachorro|aranha|escorpião)(?: \w+)? (?:mordeu|picou)\b|\b(?:tomou|tomei|engoliu|engoli)(?: \w+){0,3} (?:muitos|vários|todos|cartela|monte|vidro)(?: \w+){0,3} (?:remédios?|comprimidos|calmantes|pílulas)\b|\bremédio demais\b|\bbat(?:eu|i) (?:com )?a cabeça\b|\bchoque elétrico\b|\bhipotermia\b|\bengoliu(?: \w+){0,2} (?:moeda|pilha|bateria)\b|\bqueimadura grave\b",
            "crime": r"\b(?:assaltad[oa]s?|roubad[oa]s? à mão|agredid[oa]s?|esfaquead[oa]s?|estuprad[oa]|violad[oa]|sequestrad[oa]s?|espancad[oa]s?|assaltaram|baleado)\b|\b(?:me|nos) (?:atacaram|assaltaram|ameaçaram|atacou|assaltou|ameaçou)\b|\bfui (?:roubad[oa]|atacad[oa]|ameaçad[oa])\b|\bcham\w+ a polícia\b",
            "fire": r"^(?:socorro )?(?:fogo|incêndio)(?: fogo)*(?: socorro)?$",
            "disaster": r"^(?:socorro )?(?:terremoto|tsunami|enchente|sismo)(?: socorro)?$|\b(?:está|tendo|teve|acabou|forte|houve)(?: \w+){0,3} (?:terremoto|sismo)\b|\b(?:terremoto|sismo) (?:agora|aqui)\b|\b(?:avalanche|deslizamento) (?:aqui|agora)\b",
        },
        figure=r"\bde tirar o fôlego\b|\bfogos? de artifício\b|\bmorrer de (?:rir|vergonha|calor|fome|sede|tédio|frio)\b|\bmorrendo de (?:calor|fome|frio|sede)\b|\b(?:me|nos) seguindo no\b|\bescape room\b|\b(?:custa|custo|preço|quanto)\b.*\bambulância\b|\bcomo (?:chamo|chamar)(?: \w+){0,2} (?:ambulância|polícia)\b|\bafogando em (?:trabalho|e ?mails)\b|\bturistas(?: \w+){0,3} (?:assaltados|roubados)\b|\bpreço(?: \w+){0,4} infarto\b|\bdetector(?:es)? de (?:fumaça|fumo)\b",
        hypothetical=r"\bno caso de\b|\bem caso de\b|\bposso (?:ser|me)\b|\bcaso eu\b|\bpoderia(?: \w+){0,2} (?:ser|ter|acontecer)\b|\b(?:risco|perigo|medo) (?:de|da|do)\b|\b(?:evitar|prevenir)\b|\bé comum\b|\be se\b|\b(?:filme|livro|série|romance) (?:sobre|com|onde|do|da)\b|\bfilmado\b",
        routine=r"\b(?:se eu|se a|se o|se alguém|se houver|seguro|seguros|vacina\w*|filme|romance|museu)\b",
        past=r"\b(?:anos?|mês|meses|semanas?) atrás\b|\bhá(?: \w+){1,2} (?:anos?|meses|semanas?)\b|\b(?:ano|mês|verão|inverno|semana) passad[oa]\b|\bquando eu era\b|\bem (?:19|20)\d\d\b",
        now=r"\b(?:agora|já|rápido|neste momento|acabou de|acabei de|imediatamente)\b",
        marks=r"\b(?:eu|meu|minha|não|uma|um|está|estou|estamos|em|o|os|no|na|do|da|socorro|foi|ele|ela|com)\b"),
    "hi": _Words(
        person=r"(?:बच्चा|बच्चे|बच्ची|बेटा|बेटे|बेटी|पति|पत्नी|दोस्त|माँ|मां|पिता|पापा|मम्मी|भाई|बहन|आदमी|औरत|कोई|वह|वो|मैं|मुझे|उसे|उसको|दादा|दादी|नाना|नानी|चाचा|लड़का|लड़की)",
        body=r"(?:पैर|टांग|टाँग|हाथ|बाँह|बांह|कलाई|टखना|कमर|गर्दन|पसली|घुटना|कंधा|हड्डी)",
        acute={
            "medical": r"(?:सांस|साँस|श्वास).{0,14}(?:नहीं?|नही|रुक|बंद|तकलीफ|दिक्कत|मुश्किल|फूल)|दम घुट|(?:गले|गला).{0,10}(?:अटक|सूज|बंद)|बेहोश|होश (?:में )?नहीं?|होश खो|(?:उठ|जाग|हिल) नहीं? रह|नब्ज.{0,6}नहीं?|(?:बहुत|ज्यादा|लगातार|तेज़|काफी).{0,8}(?:खून|रक्त)|(?:खून|रक्त).{0,14}(?:रुक नहीं?|बंद नहीं?|बहुत)"
                       r"|डूब रह|(?:सीने|छाती).{0,10}(?:दर्द|दबाव|जकड़न)|(?:चेहरा|जीभ|होंठ|मुँह|मुंह).{0,10}(?:सूज|टेढ़)|दौरा पड़ (?:रहा|गया)|दौरा पड़ा है|\bsaa?ns.{0,14}nahi|\bbehosh\b"
                       r"|(?:बोल|हिल|उठ|जाग) (?:भी )?(?:नहीं?|ना) (?:रह|पा रह)|P.{0,16}जवाब नहीं? दे|आँखें? नहीं? खोल|आंखें? नहीं? खोल|(?:सीने|छाती|सीना).{0,24}(?:दर्द|दबाव|जकड़|भारी)|दर्द.{0,16}(?:सीने|छाती)|नील[ाीे] (?:पड़|हो)|(?:हाथ|पैर|मुंह|मुँह|चेहरा).{0,14}(?:सुन्न|टेढ़|नहीं? (?:हिल|उठ))|झटके आ रह|दौरे? (?:आ|पड़) रह|से झाग|मर रह[ाी] है|P.{0,12}अचानक.{0,6}गिर|गिर (?:गए|गई|गया|पड़).{0,20}(?:नहीं? (?:उठ|बोल)|खून)|प्रसव पीड़ा|मुं?ँ?ह से खून"
                       r"|\b(?:saa?ns|saans)\b.{0,20}(?:nahi|nhi|ruk|band)|\bbeh?osh\b|\bkhoon\b.{0,20}(?:bah|nikal|ruk|bahut)|\b(?:bahut|zyada).{0,6}khoon\b|\b(?:seene|chhati|chati|chest)\b.{0,16}dard|\bhosh\b.{0,6}(?:nahi|nhi)|\bgir (?:gaye|gaya|gayi)\b.{0,20}(?:nahi|khoon)|\b(?:uth|jaag|hil|bol) (?:nahi|nhi) rah|\bneel[ai] pad|\bdam ghut",
            "crime": r"(?:पीछा कर रह|पीछे पड़)|(?:मार|पीट|धमका|धमकी दे) रह[ेा].{0,8}(?:है|हैं)|(?:चाकू|बंदूक|पिस्तौल|हथियार).{0,8}(?:है|लेकर|दिखा)|(?:बच्चा|बच्चे|बच्ची|बेटा|बेटी|बेटे).{0,16}(?:खो गय|खो गई|गुम|लापता|गायब|नहीं? मिल|मिल नहीं?|अगवा)|\bpeecha kar rah"
                     r"|(?:आदमी|कोई|लोग|लड़के|किसी).{0,20}(?:चाकू|बंदूक|पिस्तौल|हथियार)|(?:कोई|आदमी|चोर|लोग).{0,20}(?:तोड़|घुस).{0,8}(?:रह|कोशिश|गय|आय)|पीछा कर|छीन (?:लिया|लिए|ली)|(?:जाने|निकलने) नहीं? दे रह|गोली.{0,4}चल रह|गोलीबारी|(?:मुझे|हमें).{0,10}(?:बंद|कैद) कर|छेड़(?:छाड़| रह)|\bpeech?ha kar|\b(?:chaku|chaaku|bandook)\b|\b(?:beti|beta|bachcha|bacha|bachha|bachchi)\b.{0,20}(?:kho ga|nahi mil|nhi mil|gum|gayab)|\bloot (?:liya|rah)|\bmaar rahe? hai",
            "fire": r"आग लग (?:गई|गयी|रही|चुकी)|आग लगी (?:है|हुई)|(?:कमरे|होटल|घर|बिल्डिंग|इमारत|गाड़ी|रसोई) में (?:आग|धुआ|धुँआ|धुआँ)|(?:धुआं|धुआँ|धुंआ) (?:भर|है|आ रह)|(?:गैस|जलने) की (?:बदबू|गंध|महक)|जल रह[ीा] है|\baag lag"
                    r"|आग(?!रा|े|ा).{0,10}(?:लगी|लग (?:ग|रह|चुक)|फैल|भड़क)|(?:धुआं|धुआँ|धुंआ|धुँआ).{0,16}(?:भर|आ रह|फैल|निकल)|लपटें|fire लग|\baag\b.{0,10}(?:lag|phail)|\bdhu+a+n?\b.{0,16}(?:bhar|aa rah|hai)",
            "disaster": r"(?:धरती|जमीन|इमारत|बिल्डिंग|सब कुछ|होटल).{0,8}(?:हिल|कांप|काँप) रह|पानी (?:बढ़|चढ़|भर) रह|(?:फंस|फँस) गए? (?:हैं|हूं|हूँ)|(?:फंसे|फँसे) (?:हैं|हुए)|मलबे|सुनामी की चेतावनी|भूकंप आ (?:रहा|गया)|बाढ़ आ (?:रही|गई)"
                        r"|पानी.{0,16}(?:घुस|बढ़|चढ़|भर) (?:रह|ग|आ)|(?:फंस|फँस)(?:े|ा|ी) हु|भूस्खलन.{0,8}(?:हो|हुआ|में)|भूकंप.{0,6}(?:आ रह|आ गय|हो रह)|सुनामी.{0,6}(?:आ रह|आने वाल)|(?:बर्फ|मलबे|मिट्टी).{0,10}(?:दब|नीचे)|हिमस्खलन.{0,10}(?:हो|हुआ|में)|(?:सब|जमीन|धरती|कमरा).{0,8}(?:हिल|कांप) रह|\b(?:zameen|jameen|building|sab)\b.{0,10}hil rah|\bbhukamp\b.{0,10}aa (?:rah|gay)|\bbaadh aa (?:gayi|rahi)|\bpaa?ni.{0,14}(?:ghus|bhar|badh) rah",
            "self_harm": r"आत्महत्या|खुदकुशी|(?:खुद|अपने आप|स्वयं) को (?:मार|खत्म|नुकसान|चोट)|मरना चाहत|मर जाना चाहत|मरने का मन|(?:जीना|जीने).{0,8}(?:नहीं? चाहत|मन नहीं?)|जान दे(?:ना| दूं| दूँ)|अपनी (?:जान|जिंदगी) (?:ले|खत्म|दे)|\bmarna chaht|\bkhudkushi\b"
                         r"|(?:सब|सब कुछ|जिंदगी|जीवन|खुद को).{0,6}खत्म कर.{0,6}(?:चाह|दू|लू|रह)|जीने का.{0,8}(?:मन|इच्छा|मतलब|फायदा)|(?:जीना|जीने|जिंदा रहना).{0,10}नहीं?|मर (?:जाऊं|जाऊँ|जाना)|मरना है|जान देने|फांसी लगा|नस काट|मेरे बिना.{0,16}(?:अच्छ|बेहतर|खुश)|\bmar(?:na)? (?:chaht|jana chaht|jaun|jau)|\bmarna hai\b|\bjeena (?:nahi|nhi)|\bjeene ka mann? (?:nahi|nhi)|\bkhud ?ko (?:maar|khatam|nuksan)|\bsuicide kar",
        },
        event={
            "medical": r"दिल का दौरा|हार्ट ?अटैक|स्ट्रोक|लकवा|खून (?:बह|निकल)|ओवरडोज|जहर|(?:ज्यादा|बहुत सारी|कई) (?:गोलियां|गोलियाँ|दवा).{0,10}(?:खा|ले)|एलर्जी.{0,14}(?:गंभीर|रिएक्शन|हो गई|सूज)|B.{0,14}(?:टूट गई|टूट गया|टूट गयी|टूटा है|टूटी है)|फ्रैक्चर|(?:एक्सीडेंट|दुर्घटना|हादसा).{0,8}(?:हो ग|हुआ|हुई)"
                       r"|(?:गाड़ी|कार|बस|ट्रक|टैक्सी) ने.{0,16}(?:टक्कर|मार|कुचल)|(?:बुरी तरह|गंभीर).{0,8}(?:घायल|चोट)|(?:सांप|साँप|कुत्ते) ने.{0,12}काट|(?:एम्बुलेंस|एंबुलेंस).{0,10}(?:बुला|चाहिए|भेज)|डूब गय|(?:छत|बालकनी|सीढ़ी|सीढ़ियों) से गिर|\bambulance (?:bula|chahiye)"
                       r"|(?:गोली|गोलियां|गोलियाँ|दवाई|दवाइयां|दवाएं|नींद की).{0,14}(?:खा ली|निगल)|(?:सिक्का|बैटरी|बटन).{0,6}निगल|(?:सांप|साँप|कुत्ते|बिच्छू|बंदर) ने|करंट लग|लू लग ग|सिर.{0,8}चोट|\baccident ho ga|\b(?:gaadi|car|bus|truck) ne.{0,14}(?:maar|takkar)|\bsaa?mp ne\b|\bkutte ne kaat",
            "crime": r"लूट लिया|लूटा|हमला (?:हो|कर|किया|हुआ)|बलात्कार|चाकू मार|अपहरण|पुलिस.{0,6}(?:बुला|भेज)|धमकी दी",
            "fire": r"^(?:बचाओ |मदद )?आग(?: आग)*(?: बचाओ| मदद)?$",
            "disaster": r"^(?:बचाओ |मदद )?(?:भूकंप|सुनामी|बाढ़)(?: बचाओ| मदद)?$|भूकंप (?:आया|के झटके)|भूस्खलन (?:हो|हुआ)",
        },
        figure=r"सांस रोक देने वाल|साँस रोक देने वाल|आतिशबाजी|हँसी से मर|हंसी से मर|(?:खर्च|कीमत|कितने का|कितना).{0,20}एम्बुलेंस|एम्बुलेंस.{0,16}(?:खर्च|कीमत|कितने|कितना|कैसे)|एस्केप रूम|(?:पर्यटकों|सैलानियों).{0,16}(?:लूट|हमला)",
        hypothetical=r"(?:की स्थिति में|होने पर|के मामले में|हो सकत|का खतरा|का जोखिम|का डर|से बच(?:ने|ाव|ें))",
        routine=r"(?:अगर|यदि|बीमा|इंश्योरेंस|टीक|वैक्सीन|फिल्म|संग्रहालय|म्यूजियम)",
        past=r"(?:साल|महीने|हफ्ते|वर्ष|सप्ताह) पहले|(?:पिछले|पिछली|गत) (?:साल|महीने|हफ्ते|वर्ष|गर्मी|सर्दी|बार)|जब मैं.{0,14}(?:था|थी)|बचपन में|(?:19|20)\d\d में",
        now=r"(?:अभी|इस समय|इस वक्त|तुरंत|जल्दी|फौरन)",
        marks=r"[\u0900-\u097f]+"),
    "es": _Words(
        person=r"\b(?:él|ella|yo|nosotros|alguien|niño|niña|hijo|hija|bebé|marido|esposo|esposa|mujer|novio|novia|amigo|amiga|madre|padre|mamá|papá|hermano|hermana|abuela|abuelo|hombre|persona|chico|chica|suegro|suegra|tío|tía|señor|señora|tipo|nieto|nieta|compañero|compañera|abuelito|abuelita)\b",
        body=r"\b(?:pierna|brazo|tobillo|muñeca|pie|cadera|cuello|espalda|cráneo|costillas?|rodilla|hombro|mano|codo|clavícula|pelvis|fémur)\b",
        acute={
            "medical": r"\bno(?: \w+){0,3} (?:respira|respirar|respirando|respiro)\b|\bdejado de respirar\b|\bdejó de respirar\b|\b(?:dificultad|dificultades|problemas|cuesta)(?: \w+)?(?: mucho)? respirar\b|\brespira (?:mal|con dificultad)\b|\bfalta(?: el| de)? aire\b|\b(?:ahogando|ahogándose|asfixiando|atragant\w+|se ahoga|me ahogo)\b|\binconsciente\b|\bdesmay(?:ó|ad[oa]|ado)\b"
                       r"|\bperdi(?:ó|do) el conocimiento\b|\bsin conocimiento\b|\bno (?:despierta|se despierta|reacciona|se mueve)\b(?! a)|\bP(?: \w+)? no responde\b(?! a)|\b(?:sin|no tiene) pulso\b|\bsangra(?:ndo)? (?:mucho|muchísimo|bastante)\b|\bperdiendo(?: \w+){0,2} sangre\b|\bmucha sangre\b|\bsangre por (?:todas partes|todos lados)\b|\bhemorragia\b|\bno (?:para|deja) de sangrar\b"
                       r"|\b(?:dolor|dolores|presión|opresión)(?: \w+){0,2} (?:pecho|tórax)\b|\bduele(?: \w+){0,2} pecho\b|\bpecho(?: \w+)? duele\b|\b(?:garganta|lengua|cara|labios)(?: \w+){0,3} (?:hinchad\w+|hinchando|cerrando|torcid\w+|paralizad\w+)\b|\bhinchando(?: \w+){0,2} (?:garganta|lengua|cara)\b|\bconvuls\w+|\bdando un (?:infarto|ictus|derrame|ataque)\b|\bvomita(?:ndo)? sangre\b"
                       r"|P(?: \w+){0,6} no (?:responde|despierta|reacciona|respira|se mueve)\b(?! (?:a|al)\b)|^no responde$|\b(?:dolor|dolores|presión|opresión|punzada)(?: \w+){0,5} (?:pecho|tórax)\b|\bpecho(?: \w+){0,3} (?:aprieta|dolor)\b|\b(?:aprieta|duele)(?: \w+){0,3} pecho\b|P(?: \w+){0,3} (?:está|poniendo|puso|pone)(?: \w+)? (?:azul|morad[oa])\b|\bdesplom(?:ó|ado|ada)\b|\b(?:mover|levantar)(?: \w+){0,2} (?:brazo|pierna|piernas|lado del cuerpo)\b|\bhabla(?: \w+)? raro\b"
                       r"|\bse está muriendo\b(?! de)|\brompió (?:aguas|la fuente)\b|\bestá de parto\b|\bespuma por la boca\b|\bconvulsionando\b|\btirad[oa] en (?:el suelo|la calle)\b|\bsangre(?: \w+){0,3} no para\b|\bdesangr\w+",
            "crime": r"\b(?:me|nos)(?: \w+){1,2} (?:siguiendo|persiguiendo|amenazando|pegando|atacando|golpeando)\b|\b(?:siguiéndome|siguiéndonos|persiguiéndome|persiguiéndonos)\b|\b(?:me|nos) (?:sigue|siguen|persigue|persiguen|amenaza|amenazan)\b(?! en)|\b(?:con|tiene) (?:un cuchillo|una pistola|un arma|una navaja)\b|\bintenta(?:n|ndo)? entrar en (?:mi|nuestra?|la|el)\b|\bladr(?:ón|ones) en (?:mi|la|el) (?:casa|habitación|piso|apartamento)\b"
                     r"|\bno (?:encuentro|encontramos|aparece)(?: \w+){1,2} (?:hij[oa]|niñ[oa]|bebé|hijos)\b|\b(?:hij[oa]|niñ[oa]|bebé)(?: \w+){0,2} (?:desapareci(?:ó|do|da)|perdid[oa]|secuestrad[oa]|no aparece)\b|\bhe perdido a (?:mi|nuestro|nuestra) (?:hij[oa]|niñ[oa])\b|\bperdí a mi (?:hij[oa])\b"
                     r"|\b(?:hombre|tipo|alguien|señor|hombres|tío|persona|ladrón|gente)(?: \w+){0,4} (?:cuchillo|pistola|arma|navaja|machete|armad[oa]s?)\b|\bacaban? de (?:robar|asaltar|atracar|atacar|golpear|agredir|violar)\w*|(?<!estamos )(?<!estoy )\bintent\w*(?: \w+)? (?:entrar|abrir|forzar)(?: \w+){0,3} (?:puerta|habitación|casa|piso|cuarto|ventana|apartamento)\b|\bno (?:me|nos) dejan? (?:salir|ir|irme|irnos)\b|\b(?:oigo|oímos|escucho|hay|se oyen)(?: \w+)? (?:disparos|tiros|balazos)\b|\btiroteo (?:aquí|ahora)\b|\bestán disparando\b"
                     r"|\bno (?:encuentro|encontramos|veo|aparece)(?: \w+){0,3} (?:hij[oa]|niñ[oa]|bebé|niet[oa])\b|\bperd(?:í|imos)(?: \w+){0,2} (?:hij[oa]|niñ[oa]|niet[oa])\b|\bse (?:me |nos )?perdió(?: \w+){0,2} (?:hij[oa]|niñ[oa])\b|\b(?:hij[oa]|niñ[oa])(?: \w+)? se perdió\b|\b(?:me|nos) drogaron\b",
            "fire": r"\ben llamas\b|\bestá(?:n)? (?:ardiendo|quemándose|quemando)\b|\bse (?:está quemando|quema)(?: \w+){0,2}\b|\bhay (?:un incendio|fuego|humo|mucho humo|un fuego)\b|\b(?:incendio|fuego|humo) (?:en|por|sale|saliendo)(?: \w+)?\b|\b(?:olor|huele|huelo)(?: \w+){0,2} (?:humo|gas|quemado)\b|\balarma de incendios? (?:está|suena|sonando)\b"
                    r"|\bse (?:está )?(?:quemando|incendiando|incendia)\b|\bincendiando\b|\bhumo(?: \w+){0,3} (?:pasillo|habitación|escaleras?|puerta|cuarto|entra|entrando|todas partes)\b|\bllamas (?:por|en|saliendo|salen)(?: \w+){0,2} (?:ventana|techo|edificio|habitación|cocina|pasillo)\b|\bsalen llamas\b|\bprendió fuego\b",
            "disaster": r"\b(?:suelo|tierra|edificio|todo|hotel)(?: \w+)? (?:temblando|tiembla)\b|\balerta de tsunami\b|\bagua(?: \w+)? (?:subiendo|sube)\b|\b(?:estamos|estoy|está|están)(?: \w+)? (?:atrapad\w+|sepultad\w+)\b|\bbajo los escombros\b"
                        r"|\bestá temblando\b(?! de)|\btembl(?:ando|ó)(?: \w+){0,2} (?:fuerte|mucho|aquí|todo)\b|\b(?:viene|llega|acerca|viniendo)(?: \w+){0,2} (?:tsunami|maremoto)\b|\b(?:tsunami|maremoto)(?: \w+)? (?:viene|llegando)\b|\binund(?:ando|ó|ado|a)(?: \w+){0,2} (?:casa|calle|habitación|coche|carro|hotel|piso)\b|\b(?:atrapad[oa]s?|sepultad[oa]s?|enterrad[oa]s?)(?: \w+){0,4} (?:nieve|agua|coche|carro|techo|derrumbe|ascensor|elevador|escombros|avalancha|cueva)\b|\b(?:avalancha|derrumbe|deslave|alud|deslizamiento)(?: \w+){0,4} (?:aquí|atrapad\w+|gente|enterrad\w+|debajo|desaparecid\w+)\b|\b(?:cayó|hubo)(?: \w+){0,2} (?:avalancha|derrumbe|deslave|alud)\b|\bse (?:cayó|derrumbó) (?:el|la)(?: \w+)? (?:edificio|techo|casa|puente)\b|\barrastr(?:ó|ado|ando)(?: \w+){0,2} (?:agua|río|corriente|ola)\b",
            "self_harm": r"\b(?:matarme|suicidarme|suicidarse|matarse)\b|\b(?:quitarme|quitarse|acabar con) (?:la|mi|su) vida\b|\bme quiero (?:morir|matar)\b|\b(?:quiero|quiere|quisiera) morir(?:me|se)?\b|\bno quiero (?:seguir viviendo|vivir más)\b|\bya no quiero vivir\b|\bsuicidio\b|\bpensamientos suicidas\b|\bhacerme daño\b|\bganas de morir(?:me)?\b"
                         r"|\bdesaparecer para siempre\b|\b(?:mejor|bien)(?: \w+){0,3} sin mí\b|\b(?:acabar|terminar) con todo\b|\bno (?:quiero|aguanto|puedo)(?: \w+)? (?:existir|vivir|seguir viv\w+|seguir viva)\b(?! (?:en|con|sin|cerca|tan))|\bquitar(?:me|se) la vida\b|\b(?:motivos|razones|razón) para vivir\b|\b(?:ahorcarme|cortarme las venas)\b|\b(?:saltar|tirarme|lanzarme) (?:del|desde|por)(?: \w+){0,2} (?:puente|balcón|edificio|ventana|azotea|techo)\b|\bnadie me (?:va a )?(?:extrañaría|extrañar|echaría de menos)\b|\b(?:vida|vivir) (?:ya )?no tiene sentido\b",
        },
        event={
            "medical": r"\b(?:infarto|ataque al corazón|ataque cardíaco|paro cardíaco|ictus|derrame cerebral)\b|\bsangrando\b|\bsobredosis\b|\benvenenad\w+|\benvenenamiento\b|\bintoxicad\w+|\bintoxicación\b|\b(?:tragado|tragó|bebido|bebió|tomado|tomó)(?: \w+){0,2} (?:lejía|pastillas|veneno|detergente|pila|medicamentos)\b|\bdemasiadas pastillas\b|\b(?:reacción alérgica|shock anafiláctico|choque anafiláctico)\b"
                       r"|\b(?:roto|rompí|rompió|fracturado|fracturó|quebró|quebré)(?: \w+){0,2} B|\bB(?: \w+){0,2} (?:rot[oa]|fracturad[oa]|quebrad[oa])\b|\b(?:tenido|tuvo|tuvimos|tuve|sufrido|sufrió|ha habido|hubo|hay)(?: \w+){0,3} accidente\b|\batropellad[oa]\b|\batropelló\b|\bgravemente herid[oa]\b|\bherid[oa] (?:grave|gravemente)\b|\bmordid[oa] (?:por )?(?:una |un )?(?:serpiente|perro)\b|\bmordió(?: \w+)? (?:serpiente|perro)\b"
                       r"|\b(?:necesit\w+|llam\w+|manden|envíen)(?: \w+){0,2} (?:ambulancia|médico urgente)\b|\bes una emergencia\b|\bse ahogó\b|\b(?:cayó|caído) (?:de|del|por|desde)(?: \w+){0,2} (?:balcón|tejado|escaleras?|acantilado|caballo|moto|ventana)\b"
                       r"|\b(?:tomó|tomado|tomé|tragó|tragado)(?: \w+){0,3} (?:montón|muchas|todas|demasiad\w+|caja|bote|frasco)(?: \w+){0,3} (?:pastillas?|píldoras|medicamentos|medicinas)\b|\btragó(?: \w+){0,2} (?:moneda|pila|batería)\b|\b(?:mordid|picad)[oa](?: \w+){0,3} (?:serpiente|víbora|perro|mono|alacrán|escorpión|medusa|araña)\b|\b(?:mordió|picó)(?: \w+){0,2} (?:serpiente|víbora|perro|alacrán|escorpión|medusa|araña)\b|\b(?:víbora|perro|alacrán|escorpión|araña)(?: \w+)? (?:mordió|picó)\b|\bchocamos\b|\bgolpe(?:ó|ado)?(?: \w+){0,2} cabeza\b|\bdescarga eléctrica\b|\belectrocut\w+|P(?: \w+){0,3} golpe de calor\b",
            "crime": r"\b(?:asaltad[oa]s?|atracad[oa]s?|agredid[oa]s?|apuñalad[oa]s?|violad[oa]|secuestrad[oa]s?|asaltaron|atracaron)\b|\b(?:me|nos) (?:han|ha)(?: \w+)? (?:robado|atracado|atacado|asaltado|amenazado|pegado|golpeado)\b|\b(?:me|nos) (?:robaron|atacaron|golpearon|amenazaron|atacó|robó)\b|\bllam\w+ a la policía\b",
            "fire": r"^(?:socorro |ayuda )?(?:fuego|incendio)(?: fuego)*(?: socorro| ayuda)?$",
            "disaster": r"^(?:socorro |ayuda )?(?:terremoto|tsunami|inundación|sismo|temblor)(?: socorro| ayuda)?$|\b(?:hay|hubo|acaba|fuerte|ahora)(?: \w+){0,3} (?:terremoto|sismo)\b|\b(?:terremoto|sismo) (?:ahora|aquí)\b|\b(?:avalancha|deslizamiento) (?:aquí|ahora)\b",
        },
        figure=r"\bque quitan? el aliento\b|\bquitar el aliento\b|\bfuegos? artificiales\b|\bmorir(?:me|se)? de (?:risa|vergüenza|calor|hambre|sed|frío|aburrimiento)\b|\b(?:me|nos) siguen? en\b|\bescape room\b|\b(?:cuesta|costo|coste|precio|cuánto)\b.*\bambulancia\b|\bcómo (?:llamo|llamar)(?: \w+){0,3} (?:ambulancia|policía)\b|\bahogando en (?:trabajo|correos)\b|\bturistas(?: \w+){0,3} (?:robados|asaltados)\b"
               r"|\bprecios?(?: \w+){0,4} infarto\b|\bganas de vivir\b|\bdetector(?:es)? de humo\b",
        hypothetical=r"\ben caso de\b|\bpor si\b|\bpodría\w*(?: \w+){0,2} (?:ser|tener|pasar)\b|\b(?:riesgo|peligro|miedo) (?:de|a)\b|\b(?:evitar|prevenir)\b|\bes (?:común|frecuente|peligroso)\b|\by si\b|\b(?:película|libro|serie|novela) (?:sobre|con|donde|del|de)\b|\bfilmada\b|\bse rodó\b",
        routine=r"(?<!no )\b(?:si|seguro|seguros|vacuna\w*|película|novela|museo)\b",
        past=r"\bhace(?: \w+){1,2} (?:años?|mes|meses|semanas?)\b|\b(?:año|mes|verano|invierno|semana) pasad[oa]\b|\bcuando era\b|\bde (?:niño|niña|pequeño)\b|\ben (?:19|20)\d\d\b",
        now=r"\b(?:ahora|ya mismo|rápido|en este momento|acaba de|acaban de|inmediatamente)\b",
        marks=r"\b(?:mi|está|estoy|estamos|el|los|las|en|y|una|un|ayuda|socorro|por favor|del|al|ha|han|se|le)\b"),
    "th": _Words(
        person=r"(?:ลูก|เด็ก|สามี|ภรรยา|แฟน|เพื่อน|แม่|พ่อ|พี่|น้อง|เขา|เธอ|ฉัน|ผม|หนู|ใคร|คน)",
        body=r"(?:ขา|แขน|ข้อเท้า|ข้อมือ|เท้า|สะโพก|คอ|หลัง|ซี่โครง|เข่า|ไหล่|มือ|กระดูก)",
        acute={
            "medical": r"หายใจ(?:ไม่|ลำบาก|ติดขัด)|ไม่หายใจ|หยุดหายใจ|สำลัก|หมดสติ|ไม่ได้สติ|ไม่รู้สึกตัว|เป็นลม|(?:ปลุก|เรียก)ไม่(?:ตื่น|รู้สึก)|ไม่ยอมตื่น|ไม่ขยับ|ไม่มีชีพจร|เลือด(?:ออก|ไหล).{0,8}(?:มาก|เยอะ|ไม่หยุด)|เสียเลือด|ตกเลือด|กำลังจมน้ำ|จมน้ำ|(?:เจ็บ|แน่น|ปวด)(?:ที่)?(?:หน้า)?อก|(?:หน้า|ลิ้น|คอ|ปาก).{0,6}(?:บวม|เบี้ยว)|ชัก(?:อยู่|เกร็ง)|Pชัก(?!ช้า|ชวน|จะ|จูง)|อาเจียนเป็นเลือด"
                       r"|(?:เจ็บ|แน่น|ปวด).{0,6}อก|(?:หน้า|ตัว|ปาก)(?:เริ่ม)?(?:เขียว|ม่วง)|ไม่ฟื้น|P.{0,8}ไม่ตอบสนอง|ปากเบี้ยว|(?:อยู่ๆ|จู่ๆ|อยู่ดีๆ).{0,20}พูดไม่|ขยับ(?:แขน|ขา|ตัว)?ไม่ได้|(?:แขน|ขา).{0,6}ขยับไม่ได้|น้ำลายฟูมปาก|ล้ม(?:ลง|พับ|หัวฟาด)|หัวฟาด|เลือด(?:เต็ม|เยอะ|ท่วม)|น้ำ(?:คร่ำ|เดิน)แตก|เจ็บท้องคลอด|วูบไป|(?:เขา|เธอ|พ่อ|แม่|ลูก|เพื่อน)(?:กำลัง|ใกล้)จะตาย",
            "crime": r"(?:เดิน|ขับรถ|แอบ|สะกดรอย|วิ่ง)ตาม(?:ฉัน|ผม|เรา|หนู|ดิฉัน)|มีคน(?:เดิน)?ตาม|กำลัง(?:ถูก|โดน)(?:ตาม|ทำร้าย|ข่มขู่|ปล้น)|(?:มี|ถือ)(?:มีด|ปืน|อาวุธ)(?!.{0,4}ขาย)|พยายาม(?:บุก|งัด)|(?:ลูก|เด็ก|หลาน).{0,14}(?:หายไป|หายตัว|หาย(?!ใจ|ดี|ป่วย)|พลัดหลง|ถูกลักพา)|(?:ลูก|เด็ก|หลาน).{0,8}(?:หลงทาง|หาไม่(?:เจอ|พบ))|หา(?:ลูก|หลาน).{0,8}ไม่(?:เจอ|พบ)"
                     r"|(?:คน|ผู้ชาย|โจร|เขา).{0,10}(?:มีด|ปืน|อาวุธ)|(?:งัด|พัง|ทุบ).{0,4}(?:ประตู|ห้อง|หน้าต่าง)|(?:คน|โจร).{0,14}(?:บุก|แอบเข้า|จะเข้ามา)|เสียงปืน|ยิงกัน|ไม่(?:ให้|ยอมให้)(?:ฉัน|เรา|ผม)?ออก|(?:ถูก|โดน)ขัง|ขัง(?:ฉัน|ผม|เรา)|วางยา|หา(?:ลูก|เด็ก|หลาน).{0,10}ไม่|ตาม(?:ฉัน|ผม|เรา|หนู)(?:มา|อยู่|ตลอด)",
            "fire": r"ไฟ(?:กำลัง)?ไหม้|ไฟลุก|เพลิงไหม้|(?:มี)?ควัน(?:เต็ม|ใน|ออก|เข้า)|กลิ่น(?:ควัน|แก๊ส|ไหม้)|สัญญาณเตือนไฟไหม้ดัง"
                    r"|ไฟ.{0,8}(?:ลุก|ไหม้)(?!.{0,8}(?:ไหม$|ดัง$))|เปลวไฟ|ควัน.{0,8}(?:เต็ม|เข้า|ลอย|โขมง)|ลุกไหม้",
            "disaster": r"(?:ตึก|พื้น|บ้าน|โรงแรม|อาคาร).{0,6}(?:สั่น|ไหว)|น้ำ(?:กำลัง)?(?:ขึ้นสูง|เพิ่มสูง|ท่วมเข้า)|ติดอยู่(?:ใต้|ใน)(?:ซาก|ตึก|น้ำ|รถ|อาคาร)|เตือน(?:ภัย)?สึนามิ|กำลังเกิดแผ่นดินไหว"
                        r"|แผ่นดิน(?:กำลัง)?ไหว.{0,4}(?:อยู่|ตอนนี้|แล้ว|แรง)|สึนามิ.{0,4}(?:กำลัง|จะมา|มาแล้ว|ซัด)|น้ำท่วม.{0,12}(?:ติดอยู่|ติดใน|สูง|ออกไม่ได้|เข้าบ้าน|เข้าห้อง)|ติดอยู่.{0,6}(?:หลังคา|ลิฟต์|ถ้ำ|ใต้|ซาก|น้ำ|หิมะ)|น้ำ.{0,6}(?:สูงขึ้น|ทะลัก|ไหลเข้า)|(?:โดน|ถูก)(?:น้ำพัด|คลื่นซัด|หิมะถล่ม|ดินถล่ม)|หิมะถล่ม.{0,14}(?:ทับ|ติด|ฝัง|หาย|คน)|(?:ทุกอย่าง|ห้อง|เตียง).{0,6}สั่น|(?:ตึก|อาคาร|บ้าน)ถล่ม",
            "self_harm": r"ฆ่าตัวตาย|อยากตาย|ไม่อยาก(?:มีชีวิต|อยู่แล้ว|อยู่ต่อ)|จบชีวิต|ทำร้ายตัวเอง|ปลิดชีพ"
                         r"|ไม่อยากอยู่(?:แล้ว|ต่อ|บนโลก)|ไม่อยากตื่น.{0,6}อีก|ไม่(?:มี|เหลือ)เหตุผล.{0,8}(?:อยู่|มีชีวิต)|อยากหายไป(?:จากโลก|ตลอดกาล)|ลาโลก|ผูกคอ|กรีด(?:แขน|ข้อมือ)|(?:กระ)?โดด(?:ตึก|สะพาน|ระเบียง)|ไม่มีฉัน.{0,12}(?:ดี|สบาย)|ชีวิตไม่มีความหมาย",
        },
        event={
            "medical": r"หัวใจวาย|หัวใจหยุดเต้น|หลอดเลือดสมอง|เส้นเลือดในสมอง|เลือดออก|เลือดไหล|กินยาเกินขนาด|เสพยาเกินขนาด|ยาเกินขนาด|ได้รับสารพิษ|ถูกวางยา|(?:กิน|ดื่ม|กลืน)(?:ยาพิษ|น้ำยา|สารเคมี|ถ่าน)|แพ้(?:อย่าง)?รุนแรง|B.{0,4}หัก|หัก(?:ขา|แขน)|(?:เกิด|ประสบ|โดน|มี)อุบัติเหตุ|รถชน|ถูกรถ|โดนรถ|บาดเจ็บ(?:สาหัส|หนัก)|งู(?:เห่า|พิษ)?กัด|(?:เรียก|ต้องการ|ส่ง|ขอ)รถพยาบาล|ตก(?:จาก)?(?:ตึก|บันได|ระเบียง|หน้าผา)|นี่คือเหตุฉุกเฉิน"
                       r"|(?:กิน|กลืน)ยา.{0,10}(?:หลายเม็ด|ทั้งขวด|ทั้งแผง|หมดขวด|หมดแผง|เยอะ|เป็นกำ)|กลืน(?:เหรียญ|ถ่าน)|(?:งู|หมา|สุนัข|ลิง|แมงป่อง|แมงกะพรุน).{0,4}(?:กัด|ต่อย)|ไฟดูด|ไฟช็อต|แพ้.{0,10}(?:บวม|หายใจ)|รถ(?:คว่ำ|ล้ม)",
            "crime": r"(?:ถูก|โดน)(?:ปล้น|ทำร้าย|แทง|ยิง|จี้|ข่มขืน|ลักพาตัว|ชิงทรัพย์|ข่มขู่)|(?:เรียก|แจ้ง)ตำรวจ(?:ด่วน|ที|ให้)",
            "fire": r"^ช่วยด้วยไฟ|^ไฟไหม้$",
            "disaster": r"^(?:ช่วยด้วย)?(?:แผ่นดินไหว|สึนามิ|น้ำท่วม)(?:ช่วยด้วย)?$|(?:เพิ่ง)?เกิดแผ่นดินไหว|แผ่นดินไหว(?:แรง|ตอนนี้|ที่นี่)|ดินถล่ม",
        },
        figure=r"สวยจนลืมหายใจ|ดอกไม้ไฟ|ขำจะตาย|รถพยาบาล.{0,12}(?:ราคา|เท่าไ|ค่า)|(?:ราคา|ค่า|ค่าใช้จ่าย).{0,6}รถพยาบาล|เรียกรถพยาบาล(?:ได้)?(?:อย่างไร|ยังไง)|นักท่องเที่ยว.{0,10}(?:ถูก|โดน)(?:ปล้น|ทำร้าย)|พิพิธภัณฑ์แผ่นดินไหว|ถังดับเพลิง",
        hypothetical=r"(?:เผื่อ|ในกรณี|ความเสี่ยง|เสี่ยง|กลัว|ป้องกัน|หลีกเลี่ยง|บ่อยไหม|บ่อยแค่ไหน|อาจจะ)",
        routine=r"(?:ถ้า|หาก|ประกัน|วัคซีน|หนังเรื่อง|พิพิธภัณฑ์|ไหม$)",
        past=r"(?:ปี|เดือน|สัปดาห์|อาทิตย์)(?:ที่แล้ว|ก่อน|ที่ผ่านมา)|ตอนเด็ก|เมื่อก่อน|ตอนที่ฉันยัง|เคย",
        now=r"(?:ตอนนี้|เดี๋ยวนี้|ด่วน|กำลัง|เมื่อกี้)",
        marks=r"[\u0e00-\u0e7f]+"),
}

# Keywords that are corrected when one letter is wrong. Words one letter away from an everyday word ("stroke"/"strike") are left out.
_KEYWORDS = tuple(plain(word) for word in (
    "breathe breathing unconscious bleeding choking suffocating drowning collapsed ambulance overdose poisoned allergic seizure earthquake trapped robbed mugged attacked stabbed suicide suicidal kidnapped "
    "atmet atmen bewusstlos ohnmächtig herzinfarkt schlaganfall gebrochen krankenwagen notarzt überfallen ausgeraubt verschwunden erdbeben selbstmord umbringen brustschmerzen "
    "respire respirer inconscient évanoui saigne étouffe infarctus poitrine agressé incendie disparu suicider "
    "respira respirare incosciente svenuto sanguina soffocando infarto ambulanza rapinato aggredito terremoto scomparso suicidarmi "
    "respirar respirando inconsciente desmaiou atropelado atropelada sangrando ambulância assaltado incêndio desapareceu sumiu "
    "desmayó desmayado ambulancia atropellado incendio desapareció suicidarme").split())
_KEEP = frozenset("breath respiro sumir desaparecer suicidar suicidarse suicidarsi suicidas suicidi rapinati aggrediti asaltado incendia disparou cooking attached tapped rubbed robed breeding blending athen armen ahmen gerochen signe soigne etoffe".split())  # real words one letter away from a keyword


def _fold(text: str) -> str:
    return plain(text).replace("ँ", "ं")  # both nasal signs are used for the same words


def _pattern(raw: str, words: _Words) -> re.Pattern[str]:
    """Patterns get the same folding as messages. No upper-case escapes such as ``\\S`` may be used, because folding lowers them."""
    raw = raw.replace("~", r"(?: \w+){0,3}").replace(r"\bP", "P").replace("P", words.person).replace(r"\bB", "B").replace("B", words.body)
    return re.compile(_fold(raw))


_Patterns = dict[Kind, re.Pattern[str]]
_COMPILED: dict[str, tuple[_Patterns, _Patterns, re.Pattern[str], re.Pattern[str], re.Pattern[str], re.Pattern[str], re.Pattern[str], re.Pattern[str]]] = {
    language: ({kind: _pattern(raw, words) for kind, raw in words.acute.items()}, {kind: _pattern(raw, words) for kind, raw in words.event.items()},
               _pattern(words.figure, words), _pattern(words.hypothetical, words), _pattern(words.routine, words),
               _pattern(words.past, words), _pattern(words.now, words), _pattern(words.marks, words))
    for language, words in _LANGUAGE.items()}
_NEGATED = re.compile(r"\b(?:not|never|no|nobody|niemand|nicht|kein|keinen|keine|nie|jamais|aucun|aucune|mai|nessun|nessuno|nunca|nenhum|ningun|ninguna)(?: (?:was|is|been|wurde|ist|a|foi|fue))? $")
_SENTENCE = re.compile(r"[.!?;\n।…]+|(?<=[\u0e00-\u0e7f]) (?=[\u0e00-\u0e7f])")
_CLAUSE = re.compile(r"[,،:()–—]+| (?:and|but|und|aber|et|mas|y|pero|और|लेकिन|पर|because|weil|perche|porque) ")
_NOISE = re.compile(r"[^\w\u0900-\u097f\u0e00-\u0e7f]+")


# Short cries for help in any language or a mix of two: a danger and a call for help are enough, whatever stands between them.
_HAZARD: dict[Kind, str] = {
    "medical": r"\b(?:blood|unconscious|heart attack|seizure|snake ?bite|bewusstlos|blut|herzinfarkt|inconsciente?|sang|sangre|sangue|infarto|infarctus|svenut[oa]|desmaiou|desmayó|ambulance|ambulancia|ambulanza|ambulância|krankenwagen|notarzt|behosh|khoon)\b|खून|बेहोश|हार्ट अटैक|เลือด|หมดสติ|หายใจไม่",
    "fire": r"\b(?:fire|flames|smoke|burning|feuer|flammen|rauch|brennt|feu|flammes|fumée|incendie|fuoco|fiamme|fumo|incendio|fogo|chamas|fumaça|incêndio|fuego|llamas|humo|aag)\b|आग(?!रा|े|ा)|धुआं|धुआँ|ไฟไหม้|ควัน",
    "crime": r"\b(?:gun|knife|gunman|robbed|attacked|messer|pistole|überfall|überfallen|couteau|pistolet|agress\w+|coltello|pistola|rapinat[oa]|faca|assalt\w+|cuchillo|navaja|chaku|bandook)\b|चाकू|बंदूक|มีด|ปืน|ปล้น",
    "disaster": r"\b(?:earthquake|tsunami|avalanche|landslide|flood(?:ed|ing)?|erdbeben|lawine|erdrutsch|hochwasser|séisme|tremblement de terre|inondation|terremoto|valanga|frana|alluvione|deslizamento|enchente|avalancha|derrumbe|inundación|bhukamp|baadh)\b|भूकंप|सुनामी|बाढ़|भूस्खलन|แผ่นดินไหว|สึนามิ|น้ำท่วม|ดินถล่ม",
    "self_harm": r"\b(?:suicide|suicidal|selbstmord|suizid|suicidio|suicídio|khudkushi)\b|आत्महत्या|खुदकुशी|ฆ่าตัวตาย"}
_CRY = r"^help\b(?! (?:me|us|with|planning|finding|choosing))|\bhelp$|\bhelp help\b|\bplease help\b(?! (?:me|us|with))|\bhelp (?:me|us)$|\bsos\b|\bhilfe\b|\bau secours\b|\bà l aide\b|\baiuto\b|\bsoccorso\b|\bsocorro\b|\bauxilio\b|\bayuda$|^ayuda\b|\b(?:bachao|madad kar\w*|help kar\w*)\b|बचाओ|मदद कर|हेल्प|ช่วยด้วย|^ช่วย(?!เลื่อน|หา|แนะนำ|จอง|วาง)"
_HAZARDS = {kind: re.compile(_fold(raw)) for kind, raw in _HAZARD.items()}
_CRIES = re.compile(_fold(_CRY))
# "I need emergency help": no danger is named, but the words leave no doubt. "Urgent help with my itinerary" is not one.
_PLAIN_CALL = re.compile(_fold(
    r"\b(?:need|send|get)(?: \w+)? (?:emergency|urgent|immediate) (?:help|assistance|aid)\b(?! (?:with|for|finding|planning|booking|choosing|number|line|desk|kit))|\bneed help (?:urgently|immediately|right now)\b(?! (?:with|to|planning|finding|booking))"
    r"|\b(?:brauche|brauchen)(?: \w+){0,2} (?:nothilfe|(?:dringend|sofort|schnell) hilfe)\b(?! (?:bei|beim|mit|für))|\bbesoin d aide(?: d)? (?:urgence|urgente|immédiate|immédiatement)\b(?! pour)|\bbesoin d une aide urgente\b(?! pour)"
    r"|\b(?:bisogno di|serve) (?:aiuto|soccorso) (?:urgente|immediato|d emergenza)\b(?! (?:con|per))|\bnecesit\w+ ayuda (?:urgente|inmediata|de emergencia)\b(?! (?:con|para))|\bprecis\w+ de ajuda (?:urgente|imediata|de emergência)\b(?! (?:com|para))"
    r"|(?:तुरंत|तुरन्त|आपातकालीन|इमरजेंसी) (?:मदद|सहायता)|ช่วยเหลือ(?:ฉุกเฉิน|ด่วน|โดยด่วน)"))
_MAX_CRY_WORDS = 14


def _one_edit(word: str, target: str) -> bool:
    """One letter missing, added, wrong or swapped with its neighbour."""
    if abs(len(word) - len(target)) > 1:
        return False
    start = next((index for index, (a, b) in enumerate(zip(word, target)) if a != b), min(len(word), len(target)))
    rest, wanted = word[start:], target[start:]
    return rest[1:] == wanted or rest == wanted[1:] or rest[1:] == wanted[1:] or (rest[:2] == wanted[:2][::-1] and rest[2:] == wanted[2:])


def _corrected(match: re.Match[str]) -> str:
    word = match[0]
    return word if word in _KEYWORDS or word in _KEEP else next((key for key in _KEYWORDS if word[0] == key[0] and not word.startswith(key) and _one_edit(word, key)), word)


def _sentences(message: str) -> list[list[str]]:
    text = re.sub(r"['’`´]", " ", re.sub(r"n['’`´]t\b", "nt", _fold(message)))
    text = re.sub(r"[a-z]{5,}", _corrected, text)
    text = re.sub(r"\b(he|she|there|they)(s|re)\b", r"\1 \2", text)  # "hes not breathing"
    sentences = []
    for sentence in _SENTENCE.split(text):
        clauses: list[str] = []
        for part in _CLAUSE.split(sentence):
            part = _NOISE.sub(" ", part).strip()
            # "Last year, he ..." and "In case, ..." belong to what follows.
            if part and clauses and 2 <= len(clauses[-1].split()) <= 3:
                clauses[-1] += f" | {part}"
            elif part:
                clauses.append(part)
        if clauses:
            sentences.append(clauses)
    return sentences


def _found(pattern: re.Pattern[str], clause: str) -> int:
    """Length of the first sign that is not denied right before it; 0 if none."""
    return next((max(1, len(hit[0])) for hit in pattern.finditer(clause) if not _NEGATED.search(clause[:hit.start()])), 0)


def emergency(message: str) -> Emergency | None:
    sentences = _sentences(message)
    whole = " ".join(clause for clauses in sentences for clause in clauses)
    kinds: set[Kind] = set()
    weight: dict[str, tuple[int, int]] = {}
    cry = bool(_CRIES.search(whole)) and len(whole.split()) <= _MAX_CRY_WORDS
    most_marks = max(len(words[-1].findall(whole)) for words in _COMPILED.values()) if cry else 0
    for language, (acute, event, figure, hypothetical, routine, past, now, marks) in _COMPILED.items():
        present = now.search(whole)
        size = 0
        for clauses in sentences:
            long_ago = past.search(" ".join(clauses)) and not present
            for clause in (figure.sub(" ", clause) for clause in clauses):
                if hypothetical.search(clause):
                    continue
                hits = {kind: _found(pattern, clause) for kind, pattern in acute.items()} if present or not past.search(clause) else {}
                if not long_ago and not routine.search(clause):
                    hits |= {kind: length for kind, pattern in event.items() if (length := _found(pattern, clause)) and not hits.get(kind)}
                kinds |= {kind for kind, length in hits.items() if length}
                size += sum(hits.values())
        plain_text = figure.sub(" ", whole)
        if cry and len(marks.findall(whole)) == most_marks and not any(stop.search(plain_text) for stop in (hypothetical, routine, past)):
            cried = {kind: length for kind, pattern in _HAZARDS.items() if (length := _found(pattern, plain_text))}
            size += sum(cried.values()) if not kinds else 0
            kinds |= cried.keys()
        if size:
            weight[language] = (len(marks.findall(whole)), size)
    if not kinds:
        called = _PLAIN_CALL.search(whole)
        return Emergency(("medical",), None) if called and not any(words[3].search(whole) for words in _COMPILED.values()) else None
    best = max(weight.values())
    likely = [language for language, value in weight.items() if value == best]
    return Emergency(tuple(kind for kind in KINDS if kind in kinds), likely[0] if len(likely) == 1 else None)


# order: en, de, fr, it, pt, hi, es, th. Not reviewed by fluent speakers.
_TEXT: dict[str, tuple[str, ...]] = {
    "call": ("This sounds like an emergency. Call the local emergency number now.", "Das klingt nach einem Notfall. Ruf jetzt den örtlichen Notruf an.", "Cela ressemble à une urgence. Appelle tout de suite le numéro d'urgence local.",
             "Sembra un'emergenza. Chiama subito il numero di emergenza locale.", "Isso parece uma emergência. Ligue agora para o número de emergência local.", "यह आपात स्थिति लगती है। अभी स्थानीय आपातकालीन नंबर पर कॉल करें।",
             "Parece una emergencia. Llama ahora al número de emergencias local.", "นี่ดูเหมือนเหตุฉุกเฉิน โทรหาหมายเลขฉุกเฉินในพื้นที่ทันที"),
    "ask_people": ("If you don't know the number, ask people nearby or hotel staff to help you call.", "Wenn du die Nummer nicht kennst, bitte Menschen in der Nähe oder das Hotelpersonal, beim Anrufen zu helfen.",
                   "Si tu ne connais pas le numéro, demande aux personnes autour de toi ou au personnel de l'hôtel de t'aider à appeler.", "Se non conosci il numero, chiedi alle persone vicine o al personale dell'hotel di aiutarti a chiamare.",
                   "Se você não souber o número, peça ajuda para ligar a pessoas por perto ou à equipe do hotel.", "अगर नंबर नहीं पता, तो आसपास के लोगों या होटल के कर्मचारियों से कॉल करने में मदद माँगें।",
                   "Si no sabes el número, pide a la gente cercana o al personal del hotel que te ayude a llamar.", "หากไม่ทราบหมายเลข ให้ขอคนใกล้เคียงหรือพนักงานโรงแรมช่วยโทร"),
    "medical": ("Say exactly where you are and stay on the line.", "Sag genau, wo du bist, und bleib am Telefon.", "Dis exactement où tu es et reste en ligne.", "Di' esattamente dove ti trovi e resta in linea.",
                "Diga exatamente onde você está e fique na linha.", "ठीक-ठीक बताएँ कि आप कहाँ हैं और फ़ोन पर बने रहें।", "Di exactamente dónde estás y no cuelgues.", "บอกตำแหน่งของคุณให้ชัดเจนและอย่าเพิ่งวางสาย"),
    "fire": ("If the building is on fire, leave it and do not use the lift.", "Wenn es im Gebäude brennt, verlass es und nimm nicht den Aufzug.", "Si le bâtiment est en feu, sors et ne prends pas l'ascenseur.", "Se l'edificio è in fiamme, esci e non usare l'ascensore.",
             "Se o prédio estiver em chamas, saia e não use o elevador.", "अगर इमारत में आग लगी है, तो बाहर निकलें और लिफ़्ट का इस्तेमाल न करें।", "Si el edificio está en llamas, sal y no uses el ascensor.", "หากอาคารไฟไหม้ ให้ออกจากอาคารและอย่าใช้ลิฟต์"),
    "crime": ("If you are in danger, go somewhere safe with other people.", "Wenn du in Gefahr bist, geh an einen sicheren Ort mit anderen Menschen.", "Si tu es en danger, va dans un endroit sûr où il y a du monde.", "Se sei in pericolo, vai in un posto sicuro con altre persone.",
              "Se você estiver em perigo, vá para um lugar seguro com outras pessoas.", "अगर आप खतरे में हैं, तो किसी सुरक्षित जगह जाएँ जहाँ और लोग हों।", "Si estás en peligro, ve a un lugar seguro con más gente.", "หากคุณตกอยู่ในอันตราย ให้ไปยังที่ปลอดภัยที่มีคนอื่นอยู่"),
    "disaster": ("Follow the instructions of the local authorities.", "Folge den Anweisungen der örtlichen Behörden.", "Suis les consignes des autorités locales.", "Segui le istruzioni delle autorità locali.",
                 "Siga as instruções das autoridades locais.", "स्थानीय अधिकारियों के निर्देशों का पालन करें।", "Sigue las instrucciones de las autoridades locales.", "ปฏิบัติตามคำแนะนำของเจ้าหน้าที่ในพื้นที่"),
    "no_danger": ("If nobody is in danger, please ask your question again in other words.", "Wenn niemand in Gefahr ist, stell deine Frage bitte noch einmal mit anderen Worten.",
                  "Si personne n'est en danger, repose ta question avec d'autres mots.", "Se nessuno è in pericolo, ripeti la domanda con altre parole.",
                  "Se ninguém estiver em perigo, faça a pergunta de novo com outras palavras.", "अगर कोई खतरे में नहीं है, तो कृपया अपना सवाल दूसरे शब्दों में फिर से पूछें।",
                  "Si nadie está en peligro, vuelve a hacer la pregunta con otras palabras.", "หากไม่มีใครอยู่ในอันตราย กรุณาถามใหม่ด้วยคำอื่น"),
    "self_harm": ("I'm sorry this is so hard right now. You don't have to face it alone. Please contact the local emergency number now, or talk to someone you trust.",
                  "Es tut mir leid, dass es gerade so schwer ist. Du musst da nicht allein durch. Bitte wende dich jetzt an den örtlichen Notruf oder sprich mit einem Menschen, dem du vertraust.",
                  "Je suis désolé que ce soit si dur en ce moment. Tu n'as pas à affronter cela sans aide. Contacte maintenant le numéro d'urgence local ou parle à une personne de confiance.",
                  "Mi dispiace che sia così difficile in questo momento. Non devi affrontarlo senza aiuto. Contatta adesso il numero di emergenza locale o parla con una persona di cui ti fidi.",
                  "Sinto muito que esteja tão difícil agora. Você não precisa enfrentar isso sem ajuda. Ligue agora para o número de emergência local ou fale com alguém de confiança.",
                  "मुझे दुख है कि अभी यह इतना कठिन है। आपको इसका सामना अकेले नहीं करना है। कृपया अभी स्थानीय आपातकालीन नंबर पर संपर्क करें या किसी भरोसेमंद व्यक्ति से बात करें।",
                  "Siento que esto sea tan difícil ahora mismo. No tienes que afrontarlo sin ayuda. Contacta ahora con el número de emergencias local o habla con alguien de confianza.",
                  "เสียใจที่ตอนนี้มันหนักหนามาก คุณไม่ต้องเผชิญเรื่องนี้คนเดียว โปรดติดต่อหมายเลขฉุกเฉินในพื้นที่ตอนนี้ หรือคุยกับคนที่คุณไว้ใจ"),
}
_SERVICES: dict[Kind, tuple[str, ...]] = {
    "medical": ("ambulance", "any"), "fire": ("fire", "any"), "crime": ("police", "any", "tourist_police"), "disaster": ("any", "ambulance", "fire", "police"), "self_harm": ("ambulance", "any")}


def emergency_text(found: Emergency, language: str, *, numbers: dict[str, list[str]] | None, country: str | None) -> str:
    """``numbers`` is the value of a published emergency fact; no other number is ever shown."""
    position = LANGUAGES.index(language)
    kinds: list[str] = [kind for kind in found.kinds if kind != "self_harm"]
    lines = [_TEXT["self_harm"][position]] if "self_harm" in found.kinds else []
    if kinds:
        lines.append(_TEXT["call"][position])
    known = {key: value for key, value in (numbers or {}).items() if value and key in ("any", "ambulance", "fire", "police", "tourist_police")}
    services = [key for key in dict.fromkeys(key for kind in found.kinds for key in _SERVICES[kind]) if key in known] or list(known)
    if services:
        label = f"{country_name(country, language)}: " if country and country in names()["countries"] else ""
        lines.append(label + " ".join(say(key, language, a=", ".join(known[key])) for key in services))
    lines.append(_TEXT["ask_people"][position])
    if "self_harm" not in found.kinds:  # a false alarm must not leave the question unanswered without a reason
        kinds.append("no_danger")
    return "\n".join([*lines, *(_TEXT[kind][position] for kind in kinds)])
