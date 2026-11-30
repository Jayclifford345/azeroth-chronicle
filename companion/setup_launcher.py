"""Start or reopen the local first-run wizard. Standard library, Python 3.9+."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen
import webbrowser

HERE = Path(__file__).resolve().parent
APP_ID = "azeroth-chronicle-setup-v1"


def locations():
    if sys.platform == "win32":
        runtime = Path(os.environ["LOCALAPPDATA"]) / "Azeroth Chronicle"
    else:
        runtime = Path.home() / "Library/Application Support/Azeroth Chronicle"
    exports = runtime / "exports"
    legacy = HERE.parent / "exports"
    env = runtime / "cloud.env"
    if not exports.exists() and legacy.is_dir() and ((legacy / ".companion.json").exists() or any(legacy.glob("*.jsonl"))):
        exports = legacy
        if (HERE.parent / "cloud/.env").is_file():
            env = HERE.parent / "cloud/.env"
    return runtime, exports, os.environ.get("AZEROTH_CHRONICLE_CLOUD_ENV", str(env))


def running(url):
    try:
        with urlopen(url + "/setup/identity", timeout=2) as response:
            return json.loads(response.read(1024)).get("app") == APP_ID
    except (URLError, OSError, ValueError, AttributeError):
        return False


def launch(port, background=False):
    url = f"http://127.0.0.1:{port}"
    if not running(url):
        with socket.socket() as sock:
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                raise ValueError(f"Port {port} is in use. If an older companion is open, restart it from this checkout. "
                                 "Otherwise close the application using the port and retry.")
        runtime, exports, env = locations()
        runtime.mkdir(parents=True, exist_ok=True, mode=0o700)
        log = runtime / "companion.log"
        args = [sys.executable, "-B", str(HERE / "watch_recordings.py"), "--export-dir", str(exports),
                "--port", str(port), "--client", str(default_client())]
        options = ({"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
                   if os.name == "nt" else {"start_new_session": True})
        with log.open("ab") as stream:
            process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=stream, stderr=stream,
                                       env={**os.environ, "AZEROTH_CHRONICLE_CLOUD_ENV": env}, **options)
        for _ in range(60):
            if running(url):
                break
            if process.poll() is not None:
                # A simultaneous launcher may have won the port.
                if running(url):
                    break
                raise ValueError(f"Companion could not start. See {log}.")
            time.sleep(.15)
        else:
            raise ValueError(f"Companion did not become ready. See {log}.")
    if not background:
        print(f"Open your setup wizard at {url}/setup")
        webbrowser.open(url + "/setup")


def client_locations():
    if sys.platform == "win32":
        roots = [Path(os.environ[key]) for key in ("ProgramFiles(x86)", "ProgramFiles") if key in os.environ]
        roots.extend(Path(f"{drive}:/") for drive in "CDEFGHI" if Path(f"{drive}:/").is_dir())
    else:
        roots = [Path("/Applications")]
        if Path("/Volumes").is_dir():
            roots.extend(Path("/Volumes").iterdir())
    for root in roots:
        for sub in ("World of Warcraft", "Blizzard/World of Warcraft", "Games/World of Warcraft"):
            yield root / sub / "_forever_"


def default_client():
    candidates = list(client_locations())
    return next((p for p in candidates if p.is_dir()), candidates[0] if candidates else Path.home() / "_forever_")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8096)
    parser.add_argument("--background", action="store_true")
    parser.add_argument("--pick-folder", action="store_true")
    options = parser.parse_args()
    try:
        if options.pick_folder:
            from tkinter import Tk, filedialog
            window = Tk()
            window.withdraw()
            window.attributes("-topmost", True)
            selection = filedialog.askdirectory(parent=window, title="Choose your WoW Forever folder", mustexist=True)
            window.destroy()
            print(json.dumps(selection))
        else:
            launch(options.port, options.background)
    except (OSError, ValueError) as exc:
        sys.exit(str(exc))
