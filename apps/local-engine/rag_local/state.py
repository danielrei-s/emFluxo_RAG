"""Estado partilhado do motor local: repositório, FileGate e índice (F11-T05)."""

from __future__ import annotations

from dataclasses import dataclass

from rag_core.generation.chat import ChatService
from rag_core.interfaces import TenantPolicy, VectorStore
from rag_core.types import Classification, Principal, Product, Role

from rag_local.filegate import FileGate
from rag_local.repo import LocalRepo

LOCAL_TENANT = "local"  # o índice local tem um único "tenant"
SUPPORTED_EXTENSIONS = frozenset(
    {".txt", ".md", ".csv", ".html", ".htm", ".docx", ".xlsx", ".pptx", ".pdf", ".eml"}
)


# Identidade do único utilizador do motor local; as regras de acesso valem na mesma (INV-02).
LOCAL_PRINCIPAL = Principal(
    tenant_id=LOCAL_TENANT, user_id="local", role=Role.OWNER, products=frozenset({Product.LOCAL})
)
LOCAL_POLICY = TenantPolicy(
    tenant_id=LOCAL_TENANT,
    general_knowledge="labeled",
    redact_pii_for_external=True,
    block_cloud_for=frozenset({Classification.RESTRICTED}),
)


@dataclass
class LocalState:
    repo: LocalRepo
    gate: FileGate
    store: VectorStore
    chat: ChatService | None = None
    authenticated: bool = False  # passa a True com o login (F11-T08)
