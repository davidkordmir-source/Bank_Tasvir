import argparse
import os
import threading
import webbrowser
from pathlib import Path

os.environ["PROJ_NETWORK"] = "OFF"

from bank import __version__
from bank.server import LocalServer, WEB


def main():
    parser = argparse.ArgumentParser(description="Bank Tasvir offline GeoTIFF catalog")
    parser.add_argument("--version", action="version", version=f"Bank Tasvir {__version__}")
    parser.add_argument("--data", type=Path, default=Path(os.getenv("LOCALAPPDATA", Path.home())) / "BankTasvir")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    args.data.mkdir(parents=True, exist_ok=True)
    if not (WEB / "index.html").is_file():
        parser.error("Build the UI with npm run build first.")
    with LocalServer(args.data, args.port) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"Bank Tasvir {__version__} | {url}\nKeep this window open. Press Ctrl+C to exit.", flush=True)
        if not args.no_browser:
            threading.Timer(0.5, webbrowser.open, args=(url,)).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            server.scanner.stop.set()
            if server.scanner.worker:
                server.scanner.worker.join(timeout=10)


if __name__ == "__main__":
    main()
