"""Verificações do binário do motor local (F11-T12): handshake e orçamento de tamanho.

python scripts/check_local_engine_binary.py <executavel>   # arranca, handshake e /v1/health
python scripts/check_local_engine_binary.py --size <pasta>  # comprimido <= 250 MB
"""

from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

BUDGET_BYTES = 250 * 1024 * 1024


def compressed_size(folder: Path) -> int:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(folder))
    return buffer.tell()


def check_size(folder: Path, budget: int = BUDGET_BYTES) -> int:
    size = compressed_size(folder)
    print(f"tamanho comprimido: {size / 1024**2:.1f} MB (orçamento {budget / 1024**2:.0f} MB)")
    return 0 if size <= budget else 1


def check_handshake(executable: str) -> int:
    parent = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    with tempfile.TemporaryDirectory() as data_dir:
        process = subprocess.Popen(  # noqa: S603
            [os.path.abspath(executable), "serve", "--data-dir", data_dir, "--port", "0",
             "--parent-pid", str(parent.pid)],
            stdout=subprocess.PIPE, text=True,
        )  # fmt: skip
        try:
            assert process.stdout is not None  # noqa: S101
            ready = json.loads(process.stdout.readline())
            request = urllib.request.Request(
                f"http://127.0.0.1:{ready['port']}/v1/health",
                headers={"Authorization": f"Bearer {ready['token']}"},
            )
            # Só liga a 127.0.0.1 (porta do handshake do próprio binário).
            # nosemgrep: dynamic-urllib-use-detected
            with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310
                ok = response.status == 200
            print("handshake e /v1/health: OK" if ok else "FALHA: /v1/health")
            return 0 if ok else 1
        finally:
            process.kill()
            process.wait()
            parent.kill()
            parent.wait()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target")
    parser.add_argument("--size", action="store_true")
    args = parser.parse_args(argv)
    if args.size:
        return check_size(Path(args.target))
    if not os.path.isfile(args.target):
        print("FALHA: executável não encontrado")
        return 1
    return check_handshake(args.target)


if __name__ == "__main__":
    raise SystemExit(main())
