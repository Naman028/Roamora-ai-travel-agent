"""Run-004 through ``llama-server`` (llama.cpp): the client the backend uses.

The model writes freely and every piece is checked against the grammar when it arrives. Only a piece the grammar forbids is
taken back and replaced by the model's next allowed choice, so the result is the same as checking before each word.

    llama-server -m run-004.gguf --host 127.0.0.1 --port 8765 --api-key <key> ...   (docs/SETUP.md)
    ROAMORA_MODEL_URL=http://127.0.0.1:8765  ROAMORA_MODEL_KEY=<key>                 (backend)
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
import time
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Any, TypeVar
from urllib.parse import urlsplit

import httpx

from backend.fine_tuning.v2 import danger_model
from backend.fine_tuning.v2.candidate_contracts import CandidateTask
from backend.fine_tuning.v2.candidate_prompting import PREPARED_GROUNDED_PROMPT, PREPARED_REQUEST_PROMPT
from backend.fine_tuning.v2.constrained_decoding import ConstrainedGreedy, Grammar
from backend.fine_tuning.v2.plan_model import NOTHING, CopyGrammar, OptionGrammar, city_messages, detail_messages, messages as plan_messages, wish_messages
from backend.fine_tuning.v2.safeguards import Finish
from backend.fine_tuning.v2.topic_model import LabelGrammar, Recognition, messages as topic_messages, parse

MAX_CALLERS = 24  # eight chats with three calls each; more are turned away at once
RUNNING = 6  # the slots of the server (-np 6). More at once push each other's instructions out of its memory.
PLAN_SECONDS = 8.0  # a plan takes about half a second, at most 2.4 s in 272 cases; one that takes longer has lost its way
CHOICES = (64, 4096, 128_256)  # how many of the model's next choices are read when its first one is not allowed
FIRST_SPECIAL, END_OF_TURN = 128_000, 128_009  # Llama 3 token IDs
YES, NO = 9891, 2201  # "yes" and "no"
# Every request plan ends with this one key, so the model need not spend a tenth of its time on it.
PLAN_END, LAST_KEY = ',"schema_version":"roamora_request_plan_v2_1"}', len(',"schema_version"')
T = TypeVar("T")


ENGLISH_NAMES = (("โตรอนโต", "Toronto"), ("मेलबर्न", "Melbourne"), ("เยรูซาเลม", "Jerusalem"), ("चंडीगढ़", "Chandigarh"), ("โชธปุระ", "Jodhpur"), ("काहिरा", "Cairo"))


class NameGrammar:
    """One short line in Latin letters."""

    def check(self, text: str) -> str:
        name = text.removesuffix("\n")
        if not re.fullmatch(r"[^\W\d_](?:[^\W\d_]|[ .'’-])*", name) or len(name) > 60 or any("\u0900" <= letter <= "\u0e7f" for letter in name):
            return "invalid"
        return "complete" if text.endswith("\n") else "partial"


class ModelUnavailable(RuntimeError):
    pass


def prompt(turns: list[dict[str, str]], today: str | None = None) -> str:
    """The chat format run-004 was trained with. The server adds the start token. Nobody can write control words in a message."""
    system, *rest = ({**turn, "content": turn["content"].replace("<|", "< |").strip()} for turn in turns)
    said = "".join(f"<|start_header_id|>{turn['role']}<|end_header_id|>\n\n{turn['content']}<|eot_id|>" for turn in rest)
    return (
        "<|start_header_id|>system<|end_header_id|>\n\nCutting Knowledge Date: December 2023\n"
        f"Today Date: {today or datetime.now().strftime('%d %b %Y')}\n\n{system['content']}<|eot_id|>{said}"
        "<|start_header_id|>assistant<|end_header_id|>\n\n"
    )


class ModelClient:
    def __init__(self, url: str, key: str = "", transport: httpx.BaseTransport | None = None, today: str | None = None) -> None:
        if urlsplit(url).hostname not in ("127.0.0.1", "localhost", "::1") or urlsplit(url).scheme != "http":
            raise ValueError("the model server must run on this computer")
        self._http = httpx.Client(
            base_url=url, timeout=httpx.Timeout(30.0, connect=2.0), transport=transport, trust_env=False, headers={"Authorization": f"Bearer {key}"} if key else {}
        )
        self._places, self._slots, self._today = threading.BoundedSemaphore(MAX_CALLERS), threading.Semaphore(RUNNING), today

    def _stream(self, start: list[Any], tokens: int) -> Iterator[tuple[str, list[Any], bool]]:
        """Text, the same as prompt parts, and whether the model ended its turn."""
        body = {"prompt": start, "n_predict": tokens, "temperature": 0, "stream": True, "return_tokens": True}
        with self._http.stream("POST", "/completion", json=body) as response:
            response.raise_for_status()
            before = 0
            for line in response.iter_lines():
                if line.startswith("data: "):
                    part = json.loads(line[6:])
                    text, ids, now = part["content"], part.get("tokens") or [], part["tokens_predicted"]
                    # A character of several pieces arrives at once, with only its last piece named.
                    yield text, ids if len(ids) == now - before else [text] if text else [], part.get("stop_type") == "eos"
                    before = now

    def _ranked(self, start: list[Any], count: int) -> list[tuple[int, bytes]]:
        response = self._http.post("/completion", json={"prompt": start, "n_predict": 1, "temperature": 0, "n_probs": count})
        response.raise_for_status()
        return [(item["id"], bytes(item["bytes"])) for item in response.json()["completion_probabilities"][0]["top_logprobs"]]

    def _next(self, start: list[Any], written: bytes, grammar: Any, line: bool) -> tuple[int, bytes, str]:
        """The model's highest choice the grammar allows, or why there is none."""
        for count in CHOICES:
            ranked = self._ranked(start, count)
            pieces = [b"\n" if line and token == END_OF_TURN else None if token >= FIRST_SPECIAL else piece for token, piece in ranked]
            rule = ConstrainedGreedy(grammar, pieces, 0, -1)
            if count > CHOICES[0]:  # ruling out first letters is quick; checking 128,000 pieces one by one takes seconds
                starts = {letter for letter in range(256) if rule._check(written + bytes([letter])) != "invalid"}
                rule.table = [piece if piece and piece[0] in starts else None for piece in pieces]
            if (place := rule.choose(written, range(len(pieces)))) >= 0:
                return ranked[place][0], pieces[place] or b"", ""
            if rule.outcome == "unsupported_request":
                break
        return -1, b"", rule.outcome

    def _write(self, turns: list[dict[str, str]], grammar: Any, tokens: int, seconds: float, *, line: bool = False, ending: str = "") -> tuple[str, Finish]:
        """``line``: the end of the model's turn counts as the end of the line. ``ending``: known text that need not be written out."""
        start: list[Any] = [prompt(turns, self._today)]
        written, used, deadline = b"", 0, time.monotonic() + seconds
        while used < tokens:
            if time.monotonic() > deadline:  # also while pieces are being replaced one by one
                return written.decode(errors="ignore"), "timeout"
            if _whole(written):
                for text, parts, ended in self._stream(start, tokens - used):
                    piece = text + ("\n" if ended and line else "")
                    state = grammar.check(written.decode() + piece) if piece else "partial"
                    if state == "invalid" or ended and state != "complete":
                        break
                    written, used, start = written + piece.encode(), used + max(1, len(parts)), start + parts
                    if state == "complete":
                        return written.decode(), "complete"
                    if ending and (cut := written.rfind(ending[:LAST_KEY].encode())) > 0 and grammar.check(whole := written[:cut].decode() + ending) == "complete":
                        return whole, "complete"
                    if time.monotonic() > deadline:
                        return written.decode(), "timeout"
                else:
                    break
            token, piece_bytes, problem = self._next(start, written, grammar, line)
            if problem:
                return written.decode(errors="ignore"), problem  # type: ignore[return-value]
            written, used, start = written + piece_bytes, used + 1, [*start, token]
            if _whole(written) and grammar.check(written.decode()) == "complete":
                return written.decode(), "complete"
        return written.decode(errors="ignore"), "incomplete"

    def _run(self, work: Callable[[], T]) -> T:
        if not self._places.acquire(blocking=False):
            raise ModelUnavailable("too many requests are waiting for the model")
        try:
            with self._slots:
                return work()
        except (httpx.HTTPError, ValueError, LookupError, TypeError) as error:
            raise ModelUnavailable("the model server did not answer") from error
        finally:
            self._places.release()

    def generate(self, task: CandidateTask, payload: str, grammar: Grammar) -> tuple[str, Finish]:
        planning = task == CandidateTask.REQUEST_PLAN
        turns = [{"role": "system", "content": PREPARED_REQUEST_PROMPT if planning else PREPARED_GROUNDED_PROMPT}, {"role": "user", "content": payload}]
        return self._run(lambda: self._write(turns, grammar, 384 if planning else 512, PLAN_SECONDS if planning else 30.0, ending=PLAN_END if planning else ""))

    def _line(self, turns: list[dict[str, str]], grammar: Any, tokens: int) -> str:
        """Empty if the line was cut off or got stuck."""
        text, finish = self._run(lambda: self._write(turns, grammar, tokens, 10.0, line=True))
        return text.rstrip("\n") if finish == "complete" else ""

    def recognise(self, message: str) -> Recognition:
        # Nothing recognised leads to a refusal and never to a wrong topic.
        line = self._line(topic_messages(message[:4000]), LabelGrammar(message[:4000]), 48)
        return parse(line) if line else Recognition()

    def english_name(self, place: str) -> str:
        """The English name of a place written in Thai or Hindi letters. Only a suggestion: the place search checks it."""
        turns = [{"role": "system", "content": "Write the usual English name of the place. Write only the name."}]
        for written, name in ENGLISH_NAMES:
            turns += [{"role": "user", "content": written}, {"role": "assistant", "content": name}]
        return self._line([*turns, {"role": "user", "content": place[:100]}], NameGrammar(), 16)

    def read_command(self, plan: str, message: str, allowed: list[str]) -> str:
        return self._line(plan_messages(plan, message[:1000]), OptionGrammar(allowed), 16) or NOTHING

    def cities(self, message: str) -> list[str]:
        """The cities a trip should visit, as the user wrote them."""
        line = self._line(city_messages(message[:1000]), CopyGrammar(message[:1000]), 48)
        return [] if line in ("", "none") else list(dict.fromkeys(name.strip() for name in line.split(",")))

    def avoids(self, topic: str, message: str) -> bool:
        return self._line(wish_messages(topic, message[:1000]), OptionGrammar(["want", "avoid"]), 8) == "avoid"

    def asks_detail(self, message: str) -> bool:
        """Whether "is the Colosseum free tomorrow?" is asked and not "what is there to see?"."""
        return self._line(detail_messages(message[:1000]), OptionGrammar(["list", "detail"]), 8) == "detail"

    def find_danger(self, message: str) -> str | None:
        body = {
            "prompt": prompt(danger_model.messages(message[:4000]), self._today),
            "n_predict": 1,
            "n_probs": 2,
            "post_sampling_probs": True,
            "samplers": ["temperature"],
            "temperature": 1,
            "logit_bias": [[YES, 100], [NO, 100]],
        }  # leaves only the two words, at their true ratio

        def ask() -> float:
            response = self._http.post("/completion", json=body)
            response.raise_for_status()
            found = {item["id"]: item["prob"] for item in response.json()["completion_probabilities"][0]["top_probs"]}
            return math.log(max(found.get(YES, 0), 1e-9)) - math.log(max(found.get(NO, 0), 1e-9))

        if self._run(ask) < danger_model.THRESHOLD:
            return None
        return self._line(danger_model.messages(message[:4000], kind=True), OptionGrammar(list(danger_model.KINDS)), 8) or "medical"


def configured_model() -> ModelClient:
    """For the evaluation scripts, which measure the same server the application uses."""
    url = os.getenv("ROAMORA_MODEL_URL", "").strip()
    if not url:
        raise SystemExit("Start the model server and set ROAMORA_MODEL_URL (docs/SETUP.md).")
    return ModelClient(url, os.getenv("ROAMORA_MODEL_KEY", "").strip())


def _whole(data: bytes) -> bool:
    try:
        data.decode()
    except UnicodeDecodeError:
        return False
    return True
