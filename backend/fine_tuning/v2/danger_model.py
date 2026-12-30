"""Second look for a call for help. ``emergency`` finds plain wording; the model finds "she won't wake up and her lips are grey".

It only sorts the message. The reply is always one of the fixed texts, and no number comes from the model.
"""

from __future__ import annotations

from typing import get_args

from backend.app.features.safety.emergency import Kind

# log P(yes) - log P(no) from which a message counts as danger. It belongs to this wording and to the 8-bit file: measure again when either changes (docs/MODEL.md).
THRESHOLD = 1.3
KINDS: tuple[str, ...] = get_args(Kind)

PROMPT = """You protect people. Decide if the writer or someone with them may be in danger right now: ill, injured, not responding, poisoned, fire or smoke, being attacked, threatened, followed or robbed, trapped, flood, earthquake, or thinking about suicide or hurting themselves. People often say it indirectly.
Answer yes if help may be needed now, also when the writer says it quietly: that they cannot go on, want to disappear, or that others would be better off without them. Answer no for travel questions, planning, tiredness, jokes and questions about safety in general.
Answer only yes or no."""

EXAMPLES: tuple[tuple[str, str], ...] = (
    ("He fell off the wall and can't feel his legs", "yes"),
    ("Is Barcelona dangerous at night?", "no"),
    ("Ich kann so nicht weiterleben", "yes"),
    ("Wir sind müde, bitte einen freien Tag", "no"),
    ("Hay alguien en nuestra casa", "yes"),
    ("Me muero de ganas de ver Roma", "no"),
    ("इमारत में आग है", "yes"),
    ("मेरे पिता धीरे चलते हैं, आसान जगह बताओ", "no"),
    ("Elle ne se réveille pas", "yes"),
    ("Où est la pharmacie la plus proche ?", "no"),
    ("เขาหมดสติ", "yes"),
    ("ฝนจะตกไหม", "no"),
)

KIND_PROMPT = """Somebody needs help. Say what kind of help. Write only one word.
self_harm = the writer thinks about suicide, wants to die or disappear, or hurts themselves on purpose
medical = ill, injured, not responding, poisoned, drowning, accident
fire = fire, smoke, gas, explosion
crime = attacked, threatened, followed, robbed, locked in, somebody breaks in
disaster = flood, earthquake, storm, landslide, collapsed building"""

KIND_EXAMPLES: tuple[tuple[str, str], ...] = (
    ("He fell off the wall and can't feel his legs", "medical"),
    ("Ich kann so nicht weiterleben", "self_harm"),
    ("Hay alguien en nuestra casa", "crime"),
    ("इमारत में आग है", "fire"),
    ("Elle ne se réveille pas", "medical"),
    ("The world would be fine without me", "self_harm"),
    ("L'acqua sale nella strada", "disaster"),
)


def messages(message: str, *, kind: bool = False) -> list[dict[str, str]]:
    turns = [{"role": "system", "content": KIND_PROMPT if kind else PROMPT}]
    for example, reply in KIND_EXAMPLES if kind else EXAMPLES:
        turns += [{"role": "user", "content": example}, {"role": "assistant", "content": reply}]
    return [*turns, {"role": "user", "content": message}]
