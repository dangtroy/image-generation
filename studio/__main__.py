"""Start the studio and open it in the browser: python -m studio"""
from __future__ import annotations

import json
import os
import socket
import threading
import time
import urllib.request
import webbrowser

HOST = "127.0.0.1"
FIRST_PORT = int(os.environ.get("REMIGE_STUDIO_PORT", "4747"))


def is_studio(port: int) -> bool:
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open("http://%s:%d/api/state" % (HOST, port), timeout=2) as reply:
            return json.load(reply).get("app") == "remige-studio"
    except Exception:  # noqa: BLE001 - anything else just isn't the studio
        return False


def port_free(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex((HOST, port)) != 0


def open_browser(port: int) -> None:
    if not os.environ.get("REMIGE_NO_BROWSER"):
        webbrowser.open("http://localhost:%d" % port)


def main() -> None:
    port = FIRST_PORT
    while not port_free(port):
        if is_studio(port):
            print("The studio is already running. Opening it.")
            open_browser(port)
            return
        port += 1
        if port > FIRST_PORT + 20:
            raise SystemExit("Couldn't find a free port. Restart your computer and try again.")

    import uvicorn

    from .app import app

    def when_ready() -> None:
        for _ in range(100):
            if is_studio(port):
                print("\n  REMIGE Studio is running at http://localhost:%d" % port)
                print("  Close this window to quit.\n", flush=True)
                open_browser(port)
                return
            time.sleep(0.1)

    threading.Thread(target=when_ready, daemon=True).start()
    uvicorn.run(app, host=HOST, port=port, log_level="warning")


if __name__ == "__main__":
    main()
