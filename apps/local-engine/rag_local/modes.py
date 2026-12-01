"""Modo offline (F11-T10; INV-05): sem central, sem gateway, sem redação, LLM só em loopback."""

from __future__ import annotations

from enum import StrEnum

from rag_core.config import is_loopback_url
from rag_core.errors import ValidationFailed
from rag_core.providers import OpenAICompatibleLLM

from rag_local.state import LocalState


class Mode(StrEnum):
    OFFLINE = "offline"
    ONLINE = "online"


def current_mode(state: LocalState) -> Mode:
    """Offline se a política o impõe (``forced_offline``) ou se o utilizador o escolheu."""
    return Mode.OFFLINE if state.forced_offline or state.user_offline else Mode.ONLINE


def validate_llm_url(url: str | None) -> str:
    """O Ollama do modo offline tem de estar em loopback; nunca se aceita outro anfitrião."""
    if not url:
        raise ValidationFailed(subcode="ollama_url_missing")
    if not is_loopback_url(url):
        raise ValidationFailed(subcode="ollama_url_not_loopback")
    return url


def build_offline_llm(url: str | None, model: str) -> OpenAICompatibleLLM:
    """Cliente do LLM local: ``is_remote=False``, por isso os documentos ``local_only`` valem."""
    return OpenAICompatibleLLM(
        "local", validate_llm_url(url), model, timeout_s=300, is_remote=False
    )
