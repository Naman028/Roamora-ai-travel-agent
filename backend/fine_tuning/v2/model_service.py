"""Run-004 as a small local service, and the client the backend uses.

The model needs its own Python environment with the graphics libraries; the backend has none. Both sides check the output
against the same grammar, so a wrong or old service cannot hand over anything the backend would not accept.

    python -m backend.fine_tuning.v2.model_service --model-snapshot <base model> --candidate <run-004/adapter>
    ROAMORA_MODEL_URL=http://127.0.0.1:8765   (backend)
"""
from __future__ import annotations

import argparse
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from backend.fine_tuning.v2.candidate_contracts import CandidateTask, PreparedRequestContext
from backend.fine_tuning.v2.constrained_decoding import Grammar, grammar_for
from backend.fine_tuning.v2.danger_model import KINDS, FindDanger
from backend.fine_tuning.v2.plan_model import NOTHING, ReadCommand
from backend.fine_tuning.v2.safeguards import Finish
from backend.fine_tuning.v2.topic_model import Recognition
from backend.fine_tuning.v2.live import Generate, load_all

logger = logging.getLogger(__name__)
MAX_BODY = 200_000
MAX_CALLERS = 8  # one is answered, the others wait
MAX_WAIT = 45.0  # seconds; the client gives up after 75, so later work would be for nobody
HEADER = "X-Roamora-Model"  # a web page cannot send this to a local port without being asked first


class ModelUnavailable(RuntimeError):
    pass


class ModelClient:
    def __init__(self, url: str, transport: httpx.BaseTransport | None = None) -> None:
        if urlsplit(url).hostname not in ("127.0.0.1", "localhost", "::1") or urlsplit(url).scheme != "http":
            raise ValueError("the model service must run on this computer")
        self._client = httpx.Client(base_url=url, timeout=75.0, headers={HEADER: "1"}, transport=transport, trust_env=False)

    def _call(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._client.post(path, json=body)
            response.raise_for_status()
            value = response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise ModelUnavailable("the model service did not answer") from error
        if not isinstance(value, dict):
            raise ModelUnavailable("the model service sent something unexpected")
        return value

    def generate(self, task: CandidateTask, payload: str, grammar: Grammar) -> tuple[str, Finish]:
        value = self._call("/plan", {"payload": payload})
        raw, finish = str(value.get("raw", "")), value.get("finish")
        if finish == "complete" and grammar.check(raw) != "complete":
            finish = "incomplete"
        return raw, finish if finish in ("complete", "incomplete", "timeout", "dead_end", "unsupported_request") else "incomplete"  # type: ignore[return-value]

    def recognise(self, message: str) -> Recognition:
        try:
            return Recognition.model_validate(self._call("/topics", {"message": message}))
        except ValueError as error:
            raise ModelUnavailable("the model service sent something unexpected") from error

    def read_command(self, plan: str, message: str, allowed: list[str]) -> str:
        value = self._call("/command", {"plan": plan, "message": message, "allowed": allowed}).get("command")
        return value if value in allowed else NOTHING

    def find_danger(self, message: str) -> str | None:
        kind = self._call("/danger", {"message": message}).get("kind")
        return kind if kind in KINDS else None


def handler(generate: Generate, recognise: Any, read_command: ReadCommand, find_danger: FindDanger) -> type[BaseHTTPRequestHandler]:
    one_at_a_time = threading.Lock()  # one graphics card
    places = threading.BoundedSemaphore(MAX_CALLERS)

    def work(path: str, body: dict[str, Any]) -> dict[str, Any]:
        if path == "/plan":
            payload = str(body["payload"])
            raw, finish = generate(CandidateTask.REQUEST_PLAN, payload, grammar_for(PreparedRequestContext.model_validate_json(payload)))
            return {"raw": raw, "finish": finish}
        if path == "/topics":
            return recognise(str(body["message"])[:4000]).model_dump()
        if path == "/danger":
            return {"kind": find_danger(str(body["message"])[:4000])}
        return {"command": read_command(str(body["plan"]), str(body["message"])[:1000], [str(item) for item in body["allowed"]])}

    class Handler(BaseHTTPRequestHandler):
        timeout = 30  # seconds for a caller that connects and then sends nothing

        def _send(self, status: int, value: dict[str, Any]) -> None:
            data = json.dumps(value).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            self._send(200 if self.path == "/health" else 404, {})

        def do_POST(self) -> None:
            size = int(self.headers.get("Content-Length") or 0)
            # Read first: closing with unread data can reset the connection before the answer arrives.
            content = self.rfile.read(size) if 0 < size <= MAX_BODY else b""
            if self.headers.get(HEADER) != "1" or self.path not in ("/plan", "/topics", "/command", "/danger") or not 0 < size <= MAX_BODY:
                self._send(400, {})
                return
            if not places.acquire(blocking=False):
                self._send(503, {})
                return
            try:
                self._send(*self._answer(content))
            finally:
                places.release()

        def _answer(self, content: bytes) -> tuple[int, dict[str, Any]]:
            if not one_at_a_time.acquire(timeout=MAX_WAIT):
                return 503, {}
            try:
                return 200, work(self.path, json.loads(content))
            except (ValueError, KeyError, TypeError):
                return 422, {}
            except Exception as error:  # the service must survive one bad request
                logger.error("model_request_failed type=%s", type(error).__name__)
                return 500, {}
            finally:
                one_at_a_time.release()

        def log_message(self, format: str, *args: Any) -> None:
            """No request log: it would hold what users write."""

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-snapshot", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    models = load_all(args.model_snapshot, args.candidate)
    # Warms up the graphics card and works out the fixed part of the short prompts, so the first user does not wait for it.
    models[1]("Hello")
    models[2]("day 1: s1 Castle", "Hello", [NOTHING])
    models[3]("Hello")
    print(f"model service ready on 127.0.0.1:{args.port}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", args.port), handler(*models)).serve_forever()


if __name__ == "__main__":
    main()
