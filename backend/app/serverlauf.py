"""Der Server als Kindprozess von `meldi server`: `python -m app.serverlauf --host … --port … --forwarded-allow-ips …`.

Wie `uvicorn --factory app.main:create_app`, nur kann sich der Server für einen Einsatzwechsel selbst beenden. Den
Neustart macht die Aufsicht (`starter/aufsicht.py`), sie erkennt den Wechsel am Exitcode.
"""

import argparse
import logging
import os
import sys

import uvicorn

from app.main import create_app
from app.starter.aufsicht import WECHSEL


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.serverlauf")
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--forwarded-allow-ips", required=True)
    args = parser.parse_args(argv)

    app = create_app()
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host=args.host,
            port=args.port,
            forwarded_allow_ips=args.forwarded_allow_ips,
            timeout_graceful_shutdown=10,  # sonst hielte ein offener Live-Kanal den Wechsel auf
        )
    )
    wechsel = False

    def neustart() -> None:
        nonlocal wechsel
        wechsel = True
        server.should_exit = True

    app.state.neustart = neustart
    server.run()
    if wechsel:
        logging.shutdown()
        # Hart beenden: Eine laufende Spracherkennung in einem Thread hielte das normale Ende minutenlang auf.
        os._exit(WECHSEL)
    return 0 if server.started else 1


if __name__ == "__main__":
    sys.exit(main())
