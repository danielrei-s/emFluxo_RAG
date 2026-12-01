"""Testes de F11-T07: chat local, transparência e opção --no-auth (INV-04, INV-05)."""

from __future__ import annotations

import json
import socket
import sqlite3
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from rag_core.clock import FakeClock
from rag_core.config import RetrievalSettings, Settings
from rag_core.fakes import FakeEmbedder, FakeLLMProvider, FakeReranker
from rag_core.generation.chat import ChatService
from rag_core.ingestion.pipeline import IngestionService
from rag_core.retrieval import HybridRetriever
from rag_core.stores import SqliteVectorStore
from rag_core.testing.indexed import inproc_runner
from rag_core.types import Acl, Classification, Origin, SourceFile
from rag_local.app import create_app
from rag_local.build import RELEASE_BUILD
from rag_local.filegate import FileGate
from rag_local.main import build_parser
from rag_local.repo import LocalRepo
from rag_local.state import LOCAL_TENANT, LocalState

pytestmark = pytest.mark.enable_socket
TOKEN = "token-de-teste-0123456789"
PORT = 49152
DIM = FakeEmbedder().dim
FERIAS = "Os colaboradores têm direito a vinte e dois dias úteis de férias por ano civil."
SEGREDO = "O cofre da empresa abre com o código CANARIO-LOCAL-ONLY-4711 todas as manhãs."


class Rig:
    def __init__(self, llm: FakeLLMProvider, *, authenticated: bool = True, no_auth: bool = False):
        self.llm = llm
        self.repo = LocalRepo(sqlite3.connect(":memory:", check_same_thread=False))
        conn = sqlite3.connect(":memory:", check_same_thread=False)
        self.store = SqliteVectorStore(lambda: conn, DIM)
        settings = Settings.for_tests(retrieval=RetrievalSettings(min_relevance=0.05))
        self.ingestion = IngestionService(
            embedder=FakeEmbedder(), store=self.store, settings=settings, runner=inproc_runner,
        )  # fmt: skip
        chat = ChatService(
            HybridRetriever(self.store, FakeEmbedder(), settings), FakeReranker(), llm, settings,
            FakeClock(), "SENTINELA-LOCAL", destination_label="gateway:https://gw.exemplo.pt/v1",
        )  # fmt: skip
        state = LocalState(self.repo, FileGate(self.repo), self.store, chat, authenticated)
        app = create_app(token=TOKEN, port=PORT, local=state, no_auth=no_auth)
        self.client = TestClient(
            app, base_url=f"http://127.0.0.1:{PORT}", raise_server_exceptions=False
        )

    def index(self, doc_id: str, text: str, name: str, *, local_only: bool = False) -> None:
        source = SourceFile(
            tenant_id=LOCAL_TENANT, workspace_id="w1", doc_id=doc_id,
            source_uri=f"file://{name}", filename=name, acl=Acl(all_members=True),
            classification=Classification.INTERNAL, origin=Origin.LOCAL, local_only=local_only,
        )  # fmt: skip
        assert self.ingestion.ingest_file(source, text.encode())[0].status == "indexed"

    def post(self, path: str, body: dict[str, Any]) -> httpx.Response:
        response: httpx.Response = self.client.post(
            f"/v1{path}", json=body, headers={"Authorization": f"Bearer {TOKEN}"}
        )
        return response

    def get(self, path: str) -> httpx.Response:
        response: httpx.Response = self.client.get(
            f"/v1{path}", headers={"Authorization": f"Bearer {TOKEN}"}
        )
        return response


def test_local_chat_cites_local_doc() -> None:
    rig = Rig(FakeLLMProvider("echo_cite"))
    rig.index("d1", FERIAS, "rh/ferias.txt")
    response = rig.post("/chat", {"question": "Quantos dias de férias tenho direito por ano?"})
    assert response.status_code == 200
    body = response.json()
    assert body["kind"] == "grounded" and "[1]" in body["text"]
    assert body["citations"][0]["source_uri"] == "file://rh/ferias.txt"
    assert body["sent_excerpts"] == []  # LLM local: nada saiu
    detail = rig.get(f"/transparency/{body['answer_id']}").json()
    assert (detail["destination"], detail["excerpts"], detail["message"]) == (
        "none", [], "Nada saiu do dispositivo",
    )  # fmt: skip


def test_transparency_equals_llm_received_excerpts() -> None:
    llm = FakeLLMProvider("echo_cite", is_remote=True)
    rig = Rig(llm)
    rig.index("d1", FERIAS, "rh/ferias.txt")
    rig.index("d2", SEGREDO, "cofre.txt", local_only=True)  # nunca pode sair (INV-05)
    response = rig.post("/chat", {"question": "Quantos dias de férias tenho direito por ano?"})
    body = response.json()
    sent = body["sent_excerpts"]
    assert len(sent) >= 1 and all(e["destination"].startswith("gateway:") for e in sent)
    prompt = "\n".join(m.content for m in llm.calls[0])
    assert all(e["text_sent"] in prompt for e in sent)  # o painel mostra exatamente o enviado
    assert "CANARIO-LOCAL-ONLY" not in prompt and "CANARIO-LOCAL-ONLY" not in json.dumps(sent)
    detail = rig.get(f"/transparency/{body['answer_id']}").json()
    assert detail["excerpts"] == sent and detail["destination"].startswith("gateway:")
    assert "message" not in detail
    assert rig.get("/transparency/nao-existe").status_code == 404


def test_stream_returns_final_with_answer_id() -> None:
    rig = Rig(FakeLLMProvider("echo_cite"))
    rig.index("d1", FERIAS, "rh/ferias.txt")
    response = rig.post(
        "/chat/stream", {"question": "Quantos dias de férias tenho direito por ano?"}
    )
    events = [json.loads(e.removeprefix("data: ")) for e in response.text.split("\n\n") if e]
    assert response.headers["content-type"].startswith("text/event-stream")
    assert events[0]["type"] == "meta" and events[-1]["type"] == "final"
    assert "".join(e.get("text", "") for e in events if e["type"] == "token")
    final = events[-1]
    assert final["answer"]["kind"] == "grounded"
    assert rig.get(f"/transparency/{final['answer_id']}").status_code == 200


def test_inv04_no_central_calls_in_local_only_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(FakeLLMProvider("echo_cite"))
    rig.index("d1", FERIAS, "rh/ferias.txt")
    remote: list[Any] = []
    real_connect = socket.socket.connect

    def spy(self: socket.socket, address: Any) -> Any:
        host = address[0] if isinstance(address, tuple) else str(address)
        if host not in {"127.0.0.1", "::1", "localhost"}:
            remote.append(address)
        return real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", spy)
    assert rig.post("/chat", {"question": "Quantos dias de férias tenho?"}).status_code == 200
    assert (
        rig.post("/chat/stream", {"question": "Quantos dias de férias tenho?"}).status_code == 200
    )
    assert remote == []  # zero ligações para fora do dispositivo


def test_chat_requires_login_unless_dev_no_auth() -> None:
    blocked = Rig(FakeLLMProvider("echo_cite"), authenticated=False)
    response = blocked.post("/chat", {"question": "olá"})
    assert (response.status_code, response.json()["subcode"]) == (403, "login_required")
    assert blocked.post("/chat/stream", {"question": "olá"}).status_code == 403
    allowed = Rig(FakeLLMProvider("echo_cite"), authenticated=False, no_auth=True)
    assert allowed.post("/chat", {"question": "olá"}).status_code == 200


def test_chat_validation_and_unconfigured() -> None:
    rig = Rig(FakeLLMProvider("echo_cite"))
    for bad in ({"question": ""}, {"question": "x" * 4001}, {"question": "a", "mode": "hybrid"},
                {"question": "a", "extra": 1}, {"question": "a", "history": [{"role": "system", "content": "x"}]}):  # fmt: skip
        assert rig.post("/chat", bad).status_code == 422, bad
    bare = TestClient(
        create_app(token=TOKEN, port=PORT), base_url=f"http://127.0.0.1:{PORT}",
        raise_server_exceptions=False,
    )  # fmt: skip
    assert (
        bare.post(
            "/v1/chat", json={"question": "a"}, headers={"Authorization": f"Bearer {TOKEN}"}
        ).status_code
        == 404
    )


def test_no_auth_flag_absent_in_release_build_config() -> None:
    argv = ["serve", "--data-dir", "d", "--parent-pid", "1"]
    assert RELEASE_BUILD is False  # a build normal; o de release é gerado com True
    assert build_parser(release=False).parse_args([*argv, "--no-auth"]).no_auth is True
    with pytest.raises(SystemExit) as exc:  # no release a opção não existe
        build_parser(release=True).parse_args([*argv, "--no-auth"])
    assert exc.value.code == 2
    assert not hasattr(build_parser(release=True).parse_args(argv), "no_auth")
