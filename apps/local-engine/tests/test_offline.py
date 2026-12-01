"""Testes de F11-T10: modo offline sem tráfego externo (INV-05)."""

from __future__ import annotations

import socket
import sqlite3
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from helpers.fake_llm_server import FakeLLMServer
from rag_core.clock import FakeClock
from rag_core.config import RetrievalSettings, Settings
from rag_core.errors import ValidationFailed
from rag_core.fakes import FakeEmbedder, FakeReranker
from rag_core.generation.chat import ChatService
from rag_core.ingestion.pipeline import IngestionService
from rag_core.retrieval import HybridRetriever
from rag_core.stores import SqliteVectorStore
from rag_core.testing.indexed import inproc_runner
from rag_core.types import Acl, Classification, Origin, SourceFile
from rag_local.app import create_app
from rag_local.filegate import FileGate
from rag_local.modes import Mode, build_offline_llm, current_mode, validate_llm_url
from rag_local.repo import LocalRepo
from rag_local.routers.llm import check_llm
from rag_local.state import LOCAL_TENANT, LocalState

pytestmark = pytest.mark.enable_socket
TOKEN = "token-de-teste-0123456789"
PORT = 49152
DIM = FakeEmbedder().dim
TEXTO = "O código do cofre da empresa é CANARIO-OFFLINE-9921 e muda todas as semanas."


def _state(llm_url: str | None, model: str = "qwen2.5:7b-instruct", **flags: Any) -> LocalState:
    repo = LocalRepo(sqlite3.connect(":memory:", check_same_thread=False))
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    store = SqliteVectorStore(lambda: conn, DIM)
    settings = Settings.for_tests(retrieval=RetrievalSettings(min_relevance=0.05))
    source = SourceFile(
        tenant_id=LOCAL_TENANT, workspace_id="w1", doc_id="d1", source_uri="file://cofre.txt",
        filename="cofre.txt", acl=Acl(all_members=True), classification=Classification.INTERNAL,
        origin=Origin.LOCAL, local_only=True,
    )  # fmt: skip
    IngestionService(
        embedder=FakeEmbedder(), store=store, settings=settings, runner=inproc_runner
    ).ingest_file(source, TEXTO.encode())
    llm = build_offline_llm(llm_url, model) if llm_url else None
    chat = (
        ChatService(
            HybridRetriever(store, FakeEmbedder(), settings), FakeReranker(), llm, settings,
            FakeClock(), "SENTINELA-OFFLINE",
        )
        if llm
        else None
    )  # fmt: skip
    return LocalState(repo, FileGate(repo), store, chat, True, llm_url, model, **flags)


def _client(state: LocalState) -> TestClient:
    app = create_app(token=TOKEN, port=PORT, local=state)
    return TestClient(app, base_url=f"http://127.0.0.1:{PORT}", raise_server_exceptions=False)


def _get(client: TestClient, path: str) -> httpx.Response:
    response: httpx.Response = client.get(
        f"/v1{path}", headers={"Authorization": f"Bearer {TOKEN}"}
    )
    return response


def test_inv05_offline_makes_no_external_connections(monkeypatch: pytest.MonkeyPatch) -> None:
    with FakeLLMServer(["qwen2.5:7b-instruct"], "O código está no documento [1].") as server:
        client = _client(_state(server.url, forced_offline=True))
        outside: list[Any] = []
        real_connect = socket.socket.connect

        def spy(self: socket.socket, address: Any) -> Any:
            host = address[0] if isinstance(address, tuple) else str(address)
            if host not in {"127.0.0.1", "::1", "localhost"}:
                outside.append(address)
            return real_connect(self, address)

        monkeypatch.setattr(socket.socket, "connect", spy)
        response = client.post(
            "/v1/chat",
            json={"question": "Qual é o código do cofre da empresa?"},
            headers={"Authorization": f"Bearer {TOKEN}"},
        )
        assert response.status_code == 200 and response.json()["kind"] == "grounded"
        assert _get(client, "/llm/status").status_code == 200
        assert outside == []  # nenhuma ligação fora do 127.0.0.1
        assert response.json()["sent_excerpts"] == []  # e nada foi "enviado" a lado nenhum


def test_local_only_docs_used_offline() -> None:
    with FakeLLMServer(["m"], "O código está no documento [1].") as server:
        state = _state(server.url, "m", forced_offline=True)
        client = _client(state)
        answer = client.post(
            "/v1/chat",
            json={"question": "Qual é o código do cofre da empresa?"},
            headers={"Authorization": f"Bearer {TOKEN}"},
        ).json()
        prompt = " ".join(m["content"] for m in server.requests[0]["messages"])
        assert "CANARIO-OFFLINE-9921" in prompt  # o documento local_only chegou ao LLM local
        assert answer["citations"][0]["source_uri"] == "file://cofre.txt"
        assert "[1]" in answer["text"]  # sem redação nem filtros de nuvem


def test_non_loopback_ollama_url_rejected() -> None:
    for bad in ("http://ollama.empresa.pt:11434/v1", "https://api.openai.com/v1", "http://10.0.0.5/v1",
                "http://localhost.evil.example/v1", "http://127.0.0.1.evil.example/v1"):  # fmt: skip
        with pytest.raises(ValidationFailed) as exc:
            validate_llm_url(bad)
        assert exc.value.subcode == "ollama_url_not_loopback", bad
        with pytest.raises(ValidationFailed):
            build_offline_llm(bad, "m")
    with pytest.raises(ValidationFailed) as missing:
        validate_llm_url(None)
    assert missing.value.subcode == "ollama_url_missing"
    assert validate_llm_url("http://127.0.0.1:11434/v1") and validate_llm_url(
        "http://localhost:11434/v1"
    )
    state = _state(None)
    state.llm_base_url = "http://externo.example/v1"
    client = _client(state)
    assert (
        _get(client, "/llm/status").status_code == 422
    )  # a UI nunca consulta um anfitrião externo


def test_llm_status_reports_missing_model() -> None:
    with FakeLLMServer(["outro-modelo"]) as server:
        client = _client(_state(server.url, "qwen2.5:7b-instruct"))
        status = _get(client, "/llm/status").json()
        assert status == {
            "mode": "online", "reachable": True, "model_available": False,
            "model": "qwen2.5:7b-instruct",
        }  # fmt: skip
        ready = _client(_state(server.url, "outro-modelo", user_offline=True))
        assert _get(ready, "/llm/status").json()["model_available"] is True
        assert _get(ready, "/llm/status").json()["mode"] == "offline"
    down = check_llm("http://127.0.0.1:9/v1", "m")  # nada a escutar
    assert down == {"reachable": False, "model_available": False, "model": "m"}


def test_mode_resolution_and_endpoint() -> None:
    state = _state(None)
    assert current_mode(state) is Mode.ONLINE
    state.user_offline = True
    assert current_mode(state) is Mode.OFFLINE
    forced = _state(None, forced_offline=True)
    assert _get(_client(forced), "/mode").json() == {
        "mode": "offline", "forced_by_policy": True, "chosen_by_user": False,
    }  # fmt: skip
    bare = TestClient(create_app(token=TOKEN, port=PORT), base_url=f"http://127.0.0.1:{PORT}",
                      raise_server_exceptions=False)  # fmt: skip
    assert _get(bare, "/mode").status_code == 404
