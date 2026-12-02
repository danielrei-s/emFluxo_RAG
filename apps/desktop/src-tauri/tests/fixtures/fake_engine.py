"""Motor falso para os testes do ciclo de vida (F12-T02).

python fake_engine.py ok       -> imprime a linha ready e fica vivo
python fake_engine.py slow     -> não imprime nada (provoca o timeout do handshake)
python fake_engine.py garbage  -> imprime uma linha que não é JSON
python fake_engine.py crash    -> imprime ready e sai com código 3
"""

import json
import sys
import time

mode = sys.argv[1] if len(sys.argv) > 1 else "ok"
sys.stderr.write("fake engine a arrancar\n")
sys.stderr.flush()

if mode == "slow":
    time.sleep(60)
elif mode == "garbage":
    print("isto não é json", flush=True)
    time.sleep(60)
else:
    print(
        json.dumps({"event": "ready", "port": 4321, "token": "tok-123", "version": "0.0.0"}),
        flush=True,
    )
    if mode == "crash":
        sys.exit(3)
    time.sleep(60)
