"""Ponto de entrada do binário (PyInstaller): rag-local serve | selftest."""

from rag_local.main import cli

if __name__ == "__main__":
    raise SystemExit(cli())
