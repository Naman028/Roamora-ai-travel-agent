"""The texts that the scenario builders fill in.

The full training texts are not public. Without them the builders and tests use the few examples in ``sample_texts.py``;
``COMPLETE`` says which of the two is loaded. A dataset release needs the full texts.
"""
try:
    from backend.fine_tuning.v2.candidate_data.preparation_language import LANGUAGE_DRAFTS
    from backend.fine_tuning.v2.candidate_data.question_language import QUESTIONS
    from backend.fine_tuning.v2.candidate_data.travel_language import TRAIN

    COMPLETE = True
except ModuleNotFoundError as missing:
    if not (missing.name or "").startswith("backend.fine_tuning.v2.candidate_data."):
        raise
    from backend.fine_tuning.v2.candidate_data.sample_texts import LANGUAGE_DRAFTS, QUESTIONS, TRAIN

    COMPLETE = False

__all__ = ["COMPLETE", "LANGUAGE_DRAFTS", "QUESTIONS", "TRAIN"]
