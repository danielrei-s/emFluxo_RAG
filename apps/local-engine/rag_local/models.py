"""Modelos do motor local: descarga com consentimento e verificação de hash (F11-T12; INV-22).

Nada é descarregado sem o utilizador consentir, de uma revisão fixada, e nada é guardado se o
sha256 não coincidir. Para instalações sem internet há a importação de um pacote de modelos
(bytes já lidos pela shell), verificado da mesma forma.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx
from rag_core.errors import ConsentError, UpstreamError, ValidationFailed

_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_SHA = re.compile(r"^[0-9a-f]{64}$")
MAX_MODEL_BYTES = 2 * 1024**3

Fetch = Callable[[str], bytes]


@dataclass(frozen=True)
class ModelFile:
    name: str  # nome do ficheiro no diretório de modelos (sem caminhos)
    url: str  # sempre https, de uma revisão fixada
    sha256: str
    revision: str


def http_fetch(url: str) -> bytes:
    try:
        response = httpx.get(url, timeout=120.0, follow_redirects=True)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        raise UpstreamError("model_download_failed") from exc
    return response.content


def _check(spec: ModelFile) -> None:
    if not _NAME.fullmatch(spec.name) or not _SHA.fullmatch(spec.sha256) or not spec.revision:
        raise ValidationFailed(subcode="invalid_model_spec")
    if not spec.url.startswith("https://"):
        raise ValidationFailed(subcode="model_url_not_https")


def verify_sha256(data: bytes, expected: str) -> None:
    actual = hashlib.sha256(data).hexdigest()
    if not hmac.compare_digest(actual, expected):
        raise ValidationFailed(subcode="model_hash_mismatch")  # nunca se carrega nem guarda


def _store(models_dir: Path, spec: ModelFile, data: bytes) -> Path:
    verify_sha256(data, spec.sha256)
    models_dir.mkdir(parents=True, exist_ok=True)
    target = models_dir / spec.name
    temp = models_dir / f".{spec.name}.part"
    temp.write_bytes(data)
    temp.replace(target)  # atómico: nunca fica um modelo a meio
    return target


def download_model(
    spec: ModelFile, models_dir: Path, *, consent: bool, fetch: Fetch = http_fetch
) -> Path:
    """Descarrega e guarda o modelo; sem consentimento não há qualquer pedido de rede."""
    _check(spec)
    if not consent:
        raise ConsentError("model_download_not_consented")
    existing = models_dir / spec.name
    if existing.is_file() and hashlib.sha256(existing.read_bytes()).hexdigest() == spec.sha256:
        return existing  # já descarregado e íntegro
    data = fetch(spec.url)
    if len(data) > MAX_MODEL_BYTES:
        raise ValidationFailed(subcode="model_too_large")
    return _store(models_dir, spec, data)


def import_model_pack(spec: ModelFile, models_dir: Path, data: bytes) -> Path:
    """Instala um modelo a partir de bytes (pacote de modelos), com a mesma verificação."""
    _check(spec)
    return _store(models_dir, spec, data)
