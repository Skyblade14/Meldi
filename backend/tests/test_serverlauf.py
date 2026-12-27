"""Der Serverprozess von `meldi server` endet für einen Wechsel sofort, auch wenn noch ein Thread an der NAS hängt."""

import socket
import subprocess
import sys

from app.config import BACKEND_DIR

# Wie die Technik-Prüfung einer toten NAS: Der Standard-Executor von asyncio wartet am Ende sonst minutenlang darauf.
SERVER = """
import asyncio, sys, time
from contextlib import asynccontextmanager
from fastapi import FastAPI
from app import serverlauf

@asynccontextmanager
async def lifespan(app):
    schleife = asyncio.get_running_loop()
    schleife.run_in_executor(None, time.sleep, 60)
    schleife.call_later(0.5, lambda: app.state.neustart())
    yield
    print("sauber beendet", flush=True)

serverlauf.create_app = lambda: FastAPI(lifespan=lifespan)
sys.exit(serverlauf.main(["--host", "127.0.0.1", "--port", sys.argv[1], "--forwarded-allow-ips", "127.0.0.1"]))
"""


def _starte(port: int) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-c", SERVER, str(port)], cwd=BACKEND_DIR, capture_output=True, text=True, timeout=30
    )


def test_wechsel_wartet_nicht_auf_haengende_threads():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    lauf = _starte(port)
    assert lauf.returncode == 75, lauf.stderr
    assert "sauber beendet" in lauf.stdout


def test_belegter_port_ist_kein_wechsel():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        lauf = _starte(s.getsockname()[1])
    assert lauf.returncode not in (0, 75), lauf.stderr
