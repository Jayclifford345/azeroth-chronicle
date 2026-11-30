"""First-run checks for the loopback companion. Recheck evidence on each visit."""
from contextlib import closing
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile

from export_signals import GROWTH_SIGNAL, TRACE_SIGNAL, SUMMARY_SIGNAL
from journal import connect
import settings
from setup_launcher import client_locations

ADDON = settings.ROOT / "app/addon/AlloyRoute"
FILES = ("AlloyRoute.lua", "AlloyRoute.toc")


def client_folder(value):
    root = Path(value).expanduser()
    if not root.is_absolute():
        raise ValueError("Enter the full path to your World of Warcraft folder.")
    if (root / "_forever_").is_dir():
        root = root / "_forever_"
    root = root.resolve()
    if not root.is_dir():
        raise ValueError("Connect the game drive or choose your WoW Forever folder.")
    if root.name.lower() != "_forever_":
        raise ValueError("Choose the _forever_ client inside World of Warcraft.")
    flavor = root / ".flavor.info"
    if flavor.is_file() and "wowf" not in flavor.read_text(encoding="utf-8-sig").splitlines():
        raise ValueError("This folder belongs to another WoW edition.")
    if not flavor.is_file() and not any((root / f).exists() for f in ("World of Warcraft.app", "Wow.exe", "WowClassic.exe")):
        raise ValueError("Choose the installed WoW Forever client containing the game.")
    if not (root / "Interface").is_dir() or not (root / "WTF").is_dir():
        raise ValueError("Start WoW Forever once to create its Interface and WTF folders, then retry.")
    return root


def addon_files(root):
    target = root / "Interface/AddOns/AlloyRoute"
    if target.resolve() != target or any((target / f).is_symlink() for f in FILES):
        raise ValueError("The addon folder is linked elsewhere. Use the manual installer for this installation.")
    return target


def installed(root):
    target = addon_files(root)
    return all((target / f).is_file() and (target / f).read_bytes() == (ADDON / f).read_bytes() for f in FILES)


def install(root):
    if installed(root):
        return
    target = addon_files(root)
    try:
        target.mkdir(parents=True, exist_ok=True)
        for name in FILES:
            with tempfile.NamedTemporaryFile(dir=target, delete=False) as handle:
                staged = Path(handle.name)
            try:
                shutil.copyfile(ADDON / name, staged)
                os.replace(staged, target / name)
            finally:
                staged.unlink(missing_ok=True)
        if not installed(root):
            raise ValueError("Addon files failed verification. Check disk space and retry.")
    except PermissionError as exc:
        raise ValueError("Allow write access to the game's Interface/AddOns folder, then retry.") from exc


def docker_check():
    docker = shutil.which("docker")
    if not docker:
        raise ValueError("Install Docker Desktop, open it and retry.")
    version = subprocess.run([docker, "compose", "version", "--short"], capture_output=True, text=True, timeout=10)
    match = re.match(r"v?(\d+)\.(\d+)\.(\d+)", version.stdout.strip())
    if not match or tuple(map(int, match.groups())) < (2, 24, 4):
        raise ValueError("Update Docker Desktop to include Compose 2.24.4 or newer.")
    engine = subprocess.run([docker, "info", "--format", "{{.OSType}}"], capture_output=True, text=True, timeout=12)
    if engine.returncode or engine.stdout.strip() != "linux":
        raise ValueError("Start Docker Desktop with its Linux engine, then retry.")


def mac_login_item(app):
    folder = Path.home() / "Library/LaunchAgents"
    for name in ("com.azeroth-chronicle.companion", "net.grafana.wow-alloyroute-reader"):
        path = folder / (name + ".plist")
        if not path.exists():
            continue
        with path.open("rb") as stream:
            args = plistlib.load(stream).get("ProgramArguments", [])
        if ("--export-dir" in args and args.index("--export-dir") + 1 < len(args)
                and Path(args[args.index("--export-dir") + 1]).resolve() == app.folder
                and str(Path(__file__).with_name("watch_recordings.py")) in args):
            return "registered"
        return "other"
    return "absent"


def register_login(app):
    """Register for the next login. The running watcher owns its port until then."""
    client, folder, port = app.config["client"], app.folder, str(app.port)
    if sys.platform == "darwin":
        existing = mac_login_item(app)
        if existing == "registered":
            return
        if existing == "other":
            raise ValueError("A login item uses another Chronicle installation. Open that companion to manage startup.")
        script = Path(__file__).with_name("install_service.sh")
        cmd = ["sh", str(script), "--next-login", "--client", client, "--runtime", str(folder.parent),
               "--export-dir", str(folder), "--cloud-env", str(settings.ENV), "--port", port]
        subprocess.run(cmd, check=True, capture_output=True, timeout=20, env={**os.environ, "CHRONICLE_PYTHON": sys.executable})
    elif sys.platform == "win32":
        exe = Path(sys.executable).with_name("pythonw.exe")
        args = [str(Path(__file__).with_name("watch_recordings.py")), "--client", client, "--export-dir",
                str(folder), "--port", port, "--cloud-env", str(settings.ENV)]
        script = """
$ErrorActionPreference = 'Stop'
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent()
$name = 'Azeroth Chronicle ' + $user.User.Value
$action = New-ScheduledTaskAction -Execute $env:CHRONICLE_EXE -Argument $env:CHRONICLE_ARGS
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user.Name
$principal = New-ScheduledTaskPrincipal -UserId $user.Name -LogonType Interactive -RunLevel Limited
$options = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Principal $principal -Settings $options -Force | Out-Null
Get-ScheduledTask -TaskName $name -ErrorAction Stop | Out-Null
"""
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], check=True,
                       capture_output=True, timeout=30, env={**os.environ, "CHRONICLE_EXE": str(exe),
                       "CHRONICLE_ARGS": subprocess.list2cmdline(args)})
    else:
        raise ValueError("Automatic startup is available on macOS and Windows.")


def saved_session(app, root, preferred):
    """Tie an archived receipt to the selected installation and immutable real export."""
    with closing(connect(app.folder)) as db:
        records = db.execute("SELECT path,archived,sessions FROM save_state WHERE status='ok' "
                             "AND archived IS NOT NULL ORDER BY read_at DESC")
        for path, archived, keys in records:
            if not Path(path).resolve().is_relative_to(root / "WTF/Account") or not Path(archived).is_file():
                continue
            for key in reversed(json.loads(keys)):
                if preferred and key != preferred:
                    continue
                row = db.execute("SELECT header FROM entry WHERE key=? AND origin='real'", (key,)).fetchone()
                if row and (app.folder / (key + ".jsonl")).is_file():
                    h = json.loads(row[0])
                    return {"key": key, "archive": archived, **{k: h[k] for k in ("character", "ended", "rows")}}


def signals(app, key, delivery):
    parts = delivery["partial"].get(key, [])
    def received(signal):
        attempt = delivery["attempts"].get((key, signal), {})
        return ((key, signal) in delivery["sent"] and not attempt.get("error")
                and not any(p["signal"] == signal for p in parts)
                and not any(p["resolved_at"] is None for p in delivery["uncertain"].get((key, signal), [])))
    return {"logs": received("logs") and received(SUMMARY_SIGNAL),
            "metrics": received("checkpoint_metrics") and received(GROWTH_SIGNAL), "traces": received(TRACE_SIGNAL)}


class Wizard:
    def __init__(self, app):
        self.app = app
        self.file = app.folder / ".setup.json"
        self.state = json.loads(self.file.read_text()) if self.file.exists() else {}

    def save(self, **values):
        updated = {**self.state, **values}
        settings.save_private(self.file, json.dumps(updated))
        self.state = updated

    def status(self):
        app = self.app
        path = app.config["client"]
        chosen = self.state.get("client") == path and app.config["mode"] == "real"
        info = {"client": path, "installed": False, "problem": "", "receipt": None, "signals": {},
                "step": "client", "cloud": settings.public_cloud(), "queued": 0,
                "startup": self.state.get("startup", False), "platform": sys.platform}
        try:
            root = client_folder(path)
            info["installed"] = installed(root)
        except (OSError, ValueError) as exc:
            info["problem"] = str(exc)
            return info
        if not chosen or not info["installed"]:
            return info
        choice = self.state.get("choice")
        key = self.state.get("key")
        receipt = saved_session(app, root, key)
        # Clearing in WoW replaces save_state. A pinned archived recording still
        # verifies the same first session and its delivery while the wizard is closed.
        if not receipt and key:
            archive = Path(self.state.get("archive", "")).resolve()
            if (archive.is_relative_to(app.folder / ".save-history") and archive.is_file()
                    and (app.folder / (key + ".jsonl")).is_file()):
                with closing(connect(app.folder)) as db:
                    entry = db.execute("SELECT header FROM entry WHERE key=? AND origin='real'", (key,)).fetchone()
                if entry:
                    header = json.loads(entry[0])
                    receipt = {"key": key, "archive": str(archive), **{k: header[k] for k in ("character", "ended", "rows")}}
        if not receipt:
            # A cleared or replaced save can supply a new verified session.
            receipt = saved_session(app, root, None)
        info.update(step="record", receipt=receipt, problem=app.error)
        if not receipt:
            return info
        info["step"] = "destination"
        if choice == "local":
            info["step"] = "finish"
        elif choice == "cloud":
            d = app.delivery_state()
            with closing(connect(app.folder)) as db:
                keys = [k for k, in db.execute("SELECT key FROM entry WHERE origin='real'")]
            info["queued"] = sum((app.folder / (k + ".jsonl")).is_file() and not app.delivered(k, d) for k in keys)
            info["signals"] = signals(app, receipt["key"], d)
            info["step"] = "cloud"
            if self.state.get("sending"):
                info["step"] = "finish" if all(info["signals"].values()) else "delivery"
                refused, partial = app.attention(receipt["key"], d)
                if refused or partial or d["partial"].get(receipt["key"]):
                    info["problem"] = "A delivery needs attention. Open the session in the companion for the response."
        if info["step"] == "finish" and sys.platform == "darwin":
            info["startup"] = mac_login_item(app) == "registered"
        info["choice"] = choice
        return info

    def action(self, action, data):
        app = self.app
        if action == "folders":
            return {"paths": list(dict.fromkeys(str(p) for p in client_locations() if p.is_dir()))}
        if action == "install":
            root = client_folder(data.get("client", ""))
            install(root)
            app.settings({"client": str(root), "mode": "real"})
            self.save(client=str(root), key=None, choice=None, sending=False)
            return
        if action == "check-docker":
            docker_check()
            return {"ok": True}
        state = self.status()
        if not state["receipt"]:
            raise ValueError("Verify an archived character save first.")
        if action == "destination" and data.get("choice") in ("local", "cloud"):
            self.save(choice=data["choice"], key=state["receipt"]["key"], archive=state["receipt"]["archive"], sending=False)
        elif action == "send" and state.get("choice") == "cloud":
            docker_check()
            # Existing delivery receipts refer to the original destination.
            cloud = state["cloud"]
            if cloud["otlp_token_set"] and (cloud["otlp_user"], cloud["otlp_url"].rstrip("/")) != (
                    data.get("otlp_user"), data.get("otlp_url", "").rstrip("/")) and app.delivery_state()["sent"]:
                raise ValueError("These receipts belong to your previous Cloud destination. Use a separate export directory for a different stack.")
            test = settings.test_cloud(data)
            if not test["ok"]:
                raise ValueError(next(s["detail"] for s in test["steps"] if not s["ok"] and s["step"] != "Local Alloy"))
            settings.configure_cloud(data)
            settings.start_collector(app.folder)
            self.save(sending=True)
        elif action == "startup" and state["step"] == "finish":
            register_login(app)
            self.save(startup=True)
        else:
            raise ValueError("This setup step is unavailable. Refresh to recheck your progress.")
