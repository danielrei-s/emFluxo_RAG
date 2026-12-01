"""Chat local e painel de transparência (F11-T07; INV-04, INV-05).

O que sai do dispositivo fica registado tal como foi enviado. Em modo local nada sai e o
registo diz exatamente isso.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from typing import Any, Literal

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from rag_core.errors import AccessDenied, NotFound, RagError
from rag_core.types import Answer, ChatMessage, Origin

from rag_local.state import LOCAL_POLICY, LOCAL_PRINCIPAL, LocalState

router = APIRouter(tags=["chat"])
NOTHING_LEFT = "Nada saiu do dispositivo"


class HistoryItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(max_length=8000)


class ChatBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=4000)
    history: list[HistoryItem] = Field(default_factory=list, max_length=20)
    mode: Literal["local"] = "local"  # "hybrid" chega com a F11-T09


def _state(request: Request) -> LocalState:
    local: LocalState | None = request.app.state.local
    if local is None or local.chat is None:
        raise NotFound()
    if not (local.authenticated or request.app.state.no_auth):
        raise AccessDenied("login_required")
    return local


def _record(local: LocalState, answer: Answer) -> str:
    answer_id = uuid.uuid4().hex
    excerpts = [e.model_dump(mode="json") for e in answer.sent_excerpts]
    destination = ",".join(sorted({e["destination"] for e in excerpts})) or "none"
    local.repo.log_transparency(
        answer_id, destination, excerpts, sum(e["redactions"] for e in excerpts)
    )
    return answer_id


def _history(body: ChatBody) -> list[ChatMessage]:
    return [ChatMessage(role=m.role, content=m.content) for m in body.history]


@router.post("/chat")
def chat(body: ChatBody, request: Request) -> dict[str, Any]:
    local = _state(request)
    assert local.chat is not None  # noqa: S101 - garantido por _state
    answer = local.chat.answer(
        body.question,
        _history(body),
        LOCAL_PRINCIPAL,
        policy=LOCAL_POLICY,
        origins=frozenset({Origin.LOCAL}),
    )
    return {"answer_id": _record(local, answer), **answer.model_dump(mode="json")}


def _sse(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.post("/chat/stream", response_model=None)
def chat_stream(body: ChatBody, request: Request) -> StreamingResponse:
    local = _state(request)
    service = local.chat
    assert service is not None  # noqa: S101 - garantido por _state
    history = _history(body)

    def events() -> Iterator[str]:
        try:
            for event in service.stream_answer(
                body.question,
                history,
                LOCAL_PRINCIPAL,
                policy=LOCAL_POLICY,
                origins=frozenset({Origin.LOCAL}),
            ):
                if event["type"] == "final":
                    answer = event["answer"]
                    yield _sse(
                        {
                            "type": "final",
                            "answer_id": _record(local, answer),
                            "answer": answer.model_dump(mode="json"),
                            "replace": event["replace"],
                        }
                    )
                else:
                    yield _sse(dict(event))
        except RagError as exc:
            yield _sse({"type": "error", "code": exc.code})

    return StreamingResponse(
        events(), media_type="text/event-stream", headers={"Cache-Control": "no-store"}
    )


@router.get("/transparency/{answer_id}")
def transparency(answer_id: str, request: Request) -> dict[str, Any]:
    local: LocalState | None = request.app.state.local
    if local is None:
        raise NotFound()
    entry = local.repo.transparency(answer_id)
    if not entry["excerpts"]:
        entry["message"] = NOTHING_LEFT
    return entry
