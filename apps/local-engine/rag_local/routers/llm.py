"""Estado do LLM local e do modo (F11-T10), para a UI orientar o utilizador."""

from __future__ import annotations

from typing import Any

import httpx
from fastapi import APIRouter, Request
from rag_core.errors import NotFound

from rag_local.modes import current_mode, validate_llm_url
from rag_local.state import LocalState

router = APIRouter(tags=["llm"])


def _state(request: Request) -> LocalState:
    local: LocalState | None = request.app.state.local
    if local is None:
        raise NotFound()
    return local


def check_llm(
    base_url: str, model: str | None, transport: httpx.BaseTransport | None = None
) -> dict[str, Any]:
    """O servidor responde? O modelo está instalado? (só pergunta pela lista de modelos)."""
    try:
        with httpx.Client(timeout=3.0, transport=transport) as client:
            response = client.get(f"{base_url.rstrip('/')}/models")
        response.raise_for_status()
        models = {str(m.get("id")) for m in response.json().get("data", [])}
    except (httpx.HTTPError, ValueError, AttributeError):
        return {"reachable": False, "model_available": False, "model": model}
    return {"reachable": True, "model_available": model in models, "model": model}


@router.get("/llm/status")
def llm_status(request: Request) -> dict[str, Any]:
    local = _state(request)
    base_url = validate_llm_url(
        local.llm_base_url
    )  # recusa qualquer anfitrião que não seja loopback
    return {"mode": str(current_mode(local)), **check_llm(base_url, local.llm_model)}


@router.get("/mode")
def mode(request: Request) -> dict[str, Any]:
    local = _state(request)
    return {
        "mode": str(current_mode(local)),
        "forced_by_policy": local.forced_offline,
        "chosen_by_user": local.user_offline,
    }
