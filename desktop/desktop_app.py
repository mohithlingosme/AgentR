"""LexResearch AI desktop application.

Starts the existing FastAPI server on localhost (serving both the API and the built web
client from one origin) and opens it in a native WebView2 window. Closing the window
shuts the server down. If the platform cannot open a native window the system browser
is used instead.

Running as a PyInstaller executable keeps the code and web client read-only inside the
bundle, and puts every writable file — SQLite database, uploads, cache, outputs, logs —
under ``%LOCALAPPDATA%\\LexResearch AI``. Set ``LRP_HOME`` to relocate that folder, or
put a ``.env`` there to override individual settings.

The desktop shortcut created by ``scripts/install_desktop_shortcut.ps1`` runs this
module with ``pythonw.exe`` so no console window appears.

Flags (mainly for diagnostics):
  --no-window        start the server, wait until healthy, report, and exit
  --browser          use the default browser instead of a native window
  --port N           preferred port (default 8030, scans upward if taken)
  --window-seconds N close the native window after N seconds (smoke test)
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))
APP_TITLE = "LexResearch AI"
DEFAULT_PORT = 8030
HEALTH_WAIT_SECONDS = 90

APP_HOME = Path(
    os.environ.get("LRP_HOME")
    or (Path(os.environ.get("LOCALAPPDATA") or Path.home()) / APP_TITLE)
)
BUNDLE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
ROOT = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parents[1]
SRC = BUNDLE if FROZEN else ROOT / "src"
DIST = BUNDLE / "web" if FROZEN else ROOT / "frontend" / "dist"
LOG_DIR = (APP_HOME / "logs") if FROZEN else (ROOT / "logs")
LOG_FILE = LOG_DIR / "desktop.log"
WEBVIEW_STORAGE = (APP_HOME / "webview") if FROZEN else (ROOT / ".run" / "webview")
EDGE_PROFILE = (APP_HOME / "browser-profile") if FROZEN else (ROOT / ".run" / "edge-profile")


def load_env_file(path: Path) -> None:
    """Read KEY=VALUE pairs without overwriting anything the operator already set."""
    if not path.is_file():
        return
    try:
        from dotenv import dotenv_values
    except Exception:
        return
    for key, value in dotenv_values(path).items():
        if value is not None:
            os.environ.setdefault(key, value)


def configure_frozen_paths() -> None:
    """Point every writable setting at the per-user application folder.

    This runs before ``legalresearch.config`` is imported, so the settings model reads
    these values as its defaults. An explicit environment variable or a ``.env`` in the
    application folder still wins because ``setdefault`` never replaces it.
    """
    if not FROZEN:
        return
    APP_HOME.mkdir(parents=True, exist_ok=True)
    load_env_file(APP_HOME / ".env")
    defaults = {
        "LRP_DATA_DIR": APP_HOME / "data",
        "LRP_DATABASE_PATH": APP_HOME / "data" / "legalresearch.sqlite3",
        "LRP_UPLOAD_DIR": APP_HOME / "data" / "uploads",
        "LRP_CACHE_DIR": APP_HOME / "data" / "http_cache",
        "LRP_BACKUP_DIR": APP_HOME / "data" / "backups",
        "LRP_OUTPUT_DIR": APP_HOME / "outputs",
        "LRP_EXPORT_DIR": APP_HOME / "outputs" / "exports",
        "LRP_LOG_DIR": APP_HOME / "logs",
        "LRP_WEB_DIR": DIST,
    }
    for key, value in defaults.items():
        os.environ.setdefault(key, str(value))


def log(message: str) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}"
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass
    stream = sys.stdout
    if stream is not None:
        try:
            print(line, flush=True)
        except Exception:
            pass


def notify_error(message: str) -> None:
    log(f"ERROR {message}")
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, message, APP_TITLE, 0x10)
        except Exception:
            pass


def healthy(port: int, timeout: float = 1.5) -> dict | None:
    url = f"http://127.0.0.1:{port}/api/v1/health"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            payload = json.load(response)
    except (urllib.error.URLError, OSError, ValueError):
        return None
    if isinstance(payload, dict) and payload.get("service") == APP_TITLE:
        return payload
    return None


def port_available(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def find_port(preferred: int) -> int:
    for candidate in range(preferred, preferred + 20):
        if port_available(candidate):
            return candidate
    raise RuntimeError(f"no free localhost port in {preferred}-{preferred + 19}")


class LocalServer:
    """Runs uvicorn in a daemon thread so the window owns the process lifetime."""

    def __init__(self, port: int) -> None:
        import uvicorn

        from legalresearch.api.app import create_app

        config = uvicorn.Config(
            create_app(),
            host="127.0.0.1",
            port=port,
            log_level="warning",
            access_log=False,
            log_config=None,
        )
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, name="lexresearch-server", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=10)


def wait_until_healthy(port: int, timeout: float = HEALTH_WAIT_SECONDS) -> dict | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        payload = healthy(port)
        if payload is not None:
            return payload
        if not any(t.name == "lexresearch-server" and t.is_alive() for t in threading.enumerate()):
            # The server thread already died; give the health probe one last chance.
            return healthy(port)
        time.sleep(0.4)
    return None


def open_native_window(url: str, seconds: float | None, probe: bool = False) -> None:
    import webview

    window = webview.create_window(
        APP_TITLE,
        url,
        width=1500,
        height=950,
        min_size=(1100, 700),
        background_color="#0B1F3A",
        text_select=True,
    )
    if seconds and seconds > 0:
        threading.Timer(seconds, window.destroy).start()

    def after_start() -> None:
        try:
            window.events.loaded.wait(25)
            title = window.evaluate_js("document.title")
            text = window.evaluate_js("document.body ? document.body.innerText.slice(0, 200) : ''")
            log(f"window loaded: title={title!r} text={(text or '')[:120]!r}")
        except Exception as exc:  # pragma: no cover - diagnostic only
            log(f"window probe failed: {type(exc).__name__}: {exc}")
        finally:
            if probe:
                window.destroy()

    webview.start(
        after_start,
        private_mode=False,
        storage_path=str(WEBVIEW_STORAGE),
    )


def find_edge() -> Path | None:
    candidates = [
        Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"))
        / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(os.environ.get("PROGRAMFILES", r"C:\Program Files"))
        / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def open_browser_window(url: str) -> bool:
    edge = find_edge()
    if edge is None:
        return False
    try:
        subprocess.run(
            [
                str(edge),
                f"--app={url}",
                f"--user-data-dir={EDGE_PROFILE}",
                "--no-first-run",
            ],
            check=False,
        )
    except OSError as exc:
        log(f"Edge app window failed: {exc}")
        return False
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LexResearch AI desktop application")
    parser.add_argument("--port", type=int, default=int(os.environ.get("LRP_DESKTOP_PORT", DEFAULT_PORT)))
    parser.add_argument("--no-window", action="store_true", help="start, verify health, then exit")
    parser.add_argument("--browser", action="store_true", help="use the system browser instead")
    parser.add_argument("--window-seconds", type=float, default=0.0, help="auto-close after N seconds")
    parser.add_argument("--probe-window", action="store_true", help="open, verify the page loaded, then close")
    args = parser.parse_args(argv)

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=str(LOG_FILE),
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    logging.getLogger("legalresearch").setLevel(logging.INFO)

    configure_frozen_paths()
    if not FROZEN and str(SRC) not in sys.path:
        sys.path.insert(0, str(SRC))

    port = args.port
    reused = healthy(port) is not None
    server: LocalServer | None = None

    if reused:
        log(f"reusing the running LexResearch AI instance on port {port}")
    else:
        if not (DIST / "index.html").is_file():
            if FROZEN:
                notify_error(
                    "This copy of LexResearch AI is incomplete: the bundled web client is missing.\n\n"
                    "Download or rebuild the application."
                )
            else:
                notify_error(
                    "The web client has not been built yet.\n\n"
                    "Run `npm --prefix frontend install` then `npm --prefix frontend run build`, "
                    "or run install_and_launch.ps1 once, and start the desktop app again."
                )
            return 2
        port = find_port(port)
        os.environ.setdefault("LRP_WEB_DIR", str(DIST))
        log(f"starting LexResearch AI on port {port}")
        try:
            server = LocalServer(port)
        except Exception as exc:  # pragma: no cover - startup failures are shown to the user
            notify_error(f"LexResearch AI could not start.\n\n{type(exc).__name__}: {exc}")
            return 2
        server.start()

    try:
        health = wait_until_healthy(port)
        if health is None:
            notify_error(
                "LexResearch AI did not become healthy.\n\n"
                f"See the log for details:\n{LOG_FILE}"
            )
            return 3
        url = f"http://127.0.0.1:{port}/"
        log(f"ready: {url} (database={'up' if health.get('database', {}).get('reachable') else 'down'})")

        if args.no_window:
            report = {
                "url": url,
                "port": port,
                "reused": reused,
                "status": health.get("status"),
                "database_reachable": bool(health.get("database", {}).get("reachable")),
                "fts": bool(health.get("fts", {}).get("available")),
            }
            if sys.stdout is not None:
                print(json.dumps(report))
            return 0
        if args.browser:
            webbrowser.open(url)
            return 0

        try:
            open_native_window(url, args.window_seconds or None, probe=args.probe_window)
        except Exception as exc:  # pragma: no cover - depends on the host's WebView2 runtime
            log(f"native window unavailable ({type(exc).__name__}: {exc}); trying Edge")
            if not open_browser_window(url):
                notify_error(
                    "LexResearch AI is running, but no application window could be opened.\n\n"
                    "Install the Microsoft Edge WebView2 runtime and start the desktop app "
                    "again, or use install_and_launch.ps1 to run it in your browser."
                )
        return 0
    finally:
        if server is not None:
            log("stopping the local server")
            server.stop()


if __name__ == "__main__":
    raise SystemExit(main())
