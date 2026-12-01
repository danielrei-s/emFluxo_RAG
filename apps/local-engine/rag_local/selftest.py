"""``rag-local selftest`` (F11-T12): confirma que o binário empacotado funciona de ponta a ponta.

Abre o SQLCipher, verifica o FTS5 (ou o fallback), faz parsing de um DOCX e de um PDF embutidos
no sandbox e uma pesquisa vetorial. Imprime ``OK`` ou o primeiro erro e devolve o código de saída.
"""

from __future__ import annotations

import io
import sqlite3
import tempfile
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from rag_core.config import Settings
from rag_core.fakes import FakeEmbedder
from rag_core.ingestion.pipeline import IngestionService
from rag_core.stores import SqliteVectorStore
from rag_core.types import AccessFilter, Acl, Origin, Role, SourceFile

from rag_local.storage import open_encrypted

TENANT = "selftest"
DOCX_TEXT = "O relatório anual descreve as férias dos colaboradores."
PDF_TEXT = "A fatura de eletricidade vence no dia quinze."


def sample_docx() -> bytes:
    """DOCX mínimo válido (um parágrafo), construído sem dependências."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org'
            '/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.'
            'openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="'
            'application/xml"/><Override PartName="/word/document.xml" ContentType="application/'
            'vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
        )
        z.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.'
            'openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://'
            'schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="word/document.xml"/></Relationships>',
        )
        z.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.'
            f'openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>{DOCX_TEXT}'
            "</w:t></w:r></w:p></w:body></w:document>",
        )
    return buffer.getvalue()


def sample_pdf() -> bytes:
    """PDF mínimo válido de uma página com texto."""
    stream = f"BT /F1 12 Tf 72 720 Td ({PDF_TEXT}) Tj ET".encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(out)


class SelftestError(Exception):
    pass


def _source(doc_id: str, filename: str) -> SourceFile:
    return SourceFile(
        tenant_id=TENANT, workspace_id="w", doc_id=doc_id, source_uri=f"file://{filename}",
        filename=filename, acl=Acl(all_members=True), origin=Origin.LOCAL,
    )  # fmt: skip


def run_selftest(runner: Callable[..., Any] | None = None) -> list[str]:
    """Devolve os passos concluídos; levanta ``SelftestError`` no primeiro que falhar."""
    steps: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        try:
            conn = open_encrypted(Path(tmp) / "selftest.db", bytes(range(32)))
            conn.execute("create table t (a)")
            conn.close()
        except Exception as exc:
            raise SelftestError(f"sqlcipher: {type(exc).__name__}") from exc
        steps.append("sqlcipher")
    embedder = FakeEmbedder()
    plain = sqlite3.connect(":memory:", check_same_thread=False)
    store = SqliteVectorStore(lambda: plain, embedder.dim)
    if store.keyword_backend not in {"fts5", "memory"}:
        raise SelftestError("fts5: backend desconhecido")
    steps.append(f"fts5:{store.keyword_backend}")
    kwargs: dict[str, Any] = {"runner": runner} if runner is not None else {}
    service = IngestionService(
        embedder=embedder, store=store, settings=Settings.for_tests(), **kwargs
    )
    for doc_id, filename, data in (
        ("docx", "exemplo.docx", sample_docx()),
        ("pdf", "exemplo.pdf", sample_pdf()),
    ):
        result = service.ingest_file(_source(doc_id, filename), data)[0]
        if result.status != "indexed":
            raise SelftestError(
                f"parsing {filename}: {result.status} {result.error_code or ''}".strip()
            )
        steps.append(f"parse:{filename}")
    flt = AccessFilter(
        tenant_id=TENANT, user_id="u", role=Role.OWNER, origins=frozenset({Origin.LOCAL})
    )
    hits = store.search_vector(embedder.embed_query("férias dos colaboradores"), flt=flt, k=3)
    if not hits:
        raise SelftestError("pesquisa vetorial sem resultados")
    steps.append("search")
    return steps


def main() -> int:
    try:
        steps = run_selftest()
    except SelftestError as exc:
        print(f"FALHA: {exc}")
        return 1
    print("OK " + " ".join(steps))
    return 0
