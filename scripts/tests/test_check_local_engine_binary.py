"""F11-T12: verificações do binário (aqui exercitadas com o interpretador em vez do binário)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import check_local_engine_binary as clb


def test_size_budget(tmp_path: Path) -> None:
    (tmp_path / "a.bin").write_bytes(b"0" * 100_000)  # comprime muito bem
    assert clb.check_size(tmp_path) == 0
    assert clb.check_size(tmp_path, budget=10) == 1  # acima do orçamento
    assert clb.main(["--size", str(tmp_path)]) == 0


def test_missing_executable_fails(capsys: pytest.CaptureFixture[str]) -> None:
    assert clb.main(["nao-existe.exe"]) == 1
    assert "não encontrado" in capsys.readouterr().out


def test_workflow_and_spec_exist_and_exclude_heavy_dependencies() -> None:
    root = Path(__file__).resolve().parents[2]
    spec = (root / "apps/local-engine/packaging/rag-local.spec").read_text(encoding="utf-8")
    assert all(x in spec for x in ('"torch"', '"docling"', '"transformers"', "sqlcipher3"))
    workflow = (root / ".github/workflows/local-engine-build.yml").read_text(encoding="utf-8")
    assert "--profile shipped" in workflow and "selftest" in workflow and "250 MB" in workflow
    assert all(
        os_name in workflow for os_name in ("ubuntu-latest", "windows-latest", "macos-latest")
    )
