"""Der Server als Kindprozess von `meldi server`: `python -m app.serverlauf --host … --port … --forwarded-allow-ips …`.

Wie `uvicorn --factory app.main:create_app`, nur kann sich der Server für einen Einsatzwechsel selbst beenden. Den
Neustart macht die Aufsicht (`starter/aufsicht.py`), sie erkennt den Wechsel am Exitcode.
"""

import argparse
import logging
import os
import socket
import sys
from typing import NoReturn

import uvicorn

from app.main import create_app
from app.starter.aufsicht import WECHSEL


class Server(uvicorn.Server):
    wechsel = False

    def neustart(self) -> None:
        self.wechsel = True
        self.should_exit = True

    async def serve(self, sockets: list[socket.socket] | None = None) -> None:
        """Endet hart, sobald uvicorn fertig ist.

        `asyncio.run` wartet danach sonst bis zu fünf Minuten auf Threads, etwa auf die Prüfung einer toten NAS oder das
        Laden des Modells. Gerade dann will das ELW auf einen lokalen Einsatz wechseln.
        """
        try:
            await super().serve(sockets)
        except SystemExit:  # Port belegt
            _ende(1)
        if self.wechsel:
            _ende(WECHSEL)
        if not self.started:
            _ende(1)


def _ende(code: int) -> NoReturn:
    logging.shutdown()
    sys.stdout.flush()
    os._exit(code)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="app.serverlauf")
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--forwarded-allow-ips", required=True)
    args = parser.parse_args(argv)

    app = create_app()
    server = Server(
        uvicorn.Config(
            app,
            host=args.host,
            port=args.port,
            forwarded_allow_ips=args.forwarded_allow_ips,
            timeout_graceful_shutdown=10,  # sonst hielte ein offener Live-Kanal den Wechsel auf
        )
    )
    app.state.neustart = server.neustart
    server.run()


if __name__ == "__main__":
    main()
