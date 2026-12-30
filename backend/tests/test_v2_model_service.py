from __future__ import annotations

import json
import re
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest

from backend.fine_tuning.v2.model_service import HEADER, ModelClient, ModelUnavailable, handler
from backend.fine_tuning.v2.topic_model import Recognition


@pytest.fixture
def url() -> Any:
    def broken(*_: Any) -> Any:
        raise RuntimeError("card lost")

    server = ThreadingHTTPServer(("127.0.0.1", 0), handler(broken, lambda _: Recognition(topics=["tipping"], source="model"), lambda plan, message, allowed: allowed[0],
                                                               lambda message: "medical" if "grey" in message else None))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def test_backend_and_service_understand_each_other(url: str) -> None:
    client = ModelClient(url)
    assert client.recognise("Do I tip in Japan?").topics == ["tipping"]
    assert client.read_command("day 1: empty", "calmer", ["rest 1", "question"]) == "rest 1"
    assert client.find_danger("Her lips are grey") == "medical" and client.find_danger("Museums?") is None
    client._client.close()


def test_a_web_page_or_broken_request_gets_nothing(url: str) -> None:
    assert httpx.post(f"{url}/topics", json={"message": "x"}).status_code == 400
    assert httpx.post(f"{url}/topics", content=b"{", headers={HEADER: "1"}).status_code == 422
    assert httpx.post(f"{url}/plan", json={"payload": "{}"}, headers={HEADER: "1"}).status_code == 422


@pytest.mark.parametrize(("callers", "wait"), [(1, 20.0), (2, 0.05)], ids=["no place left", "waited too long"])
def test_a_busy_service_refuses_and_recovers(monkeypatch: pytest.MonkeyPatch, callers: int, wait: float) -> None:
    monkeypatch.setattr("backend.fine_tuning.v2.model_service.MAX_CALLERS", callers)
    monkeypatch.setattr("backend.fine_tuning.v2.model_service.MAX_WAIT", wait)
    started, finish = threading.Event(), threading.Event()

    def slow(message: str) -> Recognition:
        started.set()
        assert finish.wait(10)
        return Recognition()

    server = ThreadingHTTPServer(("127.0.0.1", 0), handler(None, slow, None, None))  # type: ignore[arg-type]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    codes: list[int] = []
    with httpx.Client(base_url=f"http://127.0.0.1:{server.server_port}", headers={HEADER: "1"}) as client:
        def ask() -> None:
            codes.append(client.post("/topics", json={"message": "x"}).status_code)

        first = threading.Thread(target=ask)
        first.start()
        assert started.wait(10)
        ask()  # the first caller still has the card
        assert codes == [503]
        finish.set()
        first.join(10)
        ask()
    assert codes == [503, 200, 200]
    server.shutdown()
    server.server_close()


def test_output_outside_the_rules_is_not_accepted() -> None:
    def reply(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"command": "delete everything", "topics": ["visa"], "source": "model", "kind": "tired", "raw": "nonsense", "finish": "complete"})

    client = ModelClient("http://127.0.0.1:1", httpx.MockTransport(reply))
    assert client.read_command("", "x", ["rest 1"]) == "question" and client.find_danger("x") is None

    class Never:
        def check(self, text: str) -> str:
            return "invalid"

    assert client.generate(None, json.dumps({}), Never())[1] == "incomplete"  # type: ignore[arg-type]
    with pytest.raises(ModelUnavailable):
        client.recognise("x")


def test_only_a_local_service_is_allowed() -> None:
    with pytest.raises(ValueError, match="this computer"):
        ModelClient("http://models.example.com")


def test_no_model_is_loaded_with_code_from_the_hub() -> None:
    """Newer versions of transformers download and run "kernels" unless a caller says no."""
    root = Path(__file__).resolve().parents[1] / "fine_tuning"
    for name in ("scripts/adapter_loader.py", "v2/candidate_evaluation.py", "v2/live.py", "v2/train.py"):
        source = (root / name).read_text(encoding="utf-8")
        assert source.count("AutoModelForCausalLM.from_pretrained(") == len(re.findall(r"use_kernels\W+False", source)), name
