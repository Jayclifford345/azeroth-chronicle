"""First-run checks with a throwaway game, archive and OTLP receiver."""
from contextlib import closing
import json
import os
from pathlib import Path
import plistlib
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
from unittest import skipUnless
from unittest.mock import patch

from test_recording import Workspace, COMPANION, FIXTURES
from test_drill import Collector
from control import Companion
import export_signals
from journal import connect
import settings
import setup_launcher
import setup_wizard
from watch_recordings import scan

try:
    from playwright.sync_api import sync_playwright, expect
except ImportError:
    sync_playwright = None


class SetupTests(Workspace):
    def setUp(self):
        super().setUp()
        self.root = (self.tmp / "World of Warcraft" / "_forever_").resolve()
        (self.root / "Interface").mkdir(parents=True)
        (self.root / ".flavor.info").write_text("Product Flavor!STRING:0\nwowf\n")
        self.save = self.root / "WTF/Account/demo/Realm/Morrow/SavedVariables/AlloyRoute.lua"
        self.save.parent.mkdir(parents=True)
        self.folder = (self.tmp / "private exports").resolve()
        self.app = Companion(self.folder, self.root, scan)
        self.app.port = 8096
        env = patch.object(settings, "ENV", self.tmp / "cloud.env")
        env.start()
        self.addCleanup(env.stop)

    def capture(self):
        self.app.action("/setup/install", {"client": str(self.root.parent)})
        self.assertEqual(self.app.wizard.status()["step"], "record")
        shutil.copyfile(FIXTURES / "undead_warrior.lua", self.save)
        self.assertEqual(scan(self.root, self.folder, {}), "")
        return self.app.wizard.status()["receipt"]

    def test_install_update_source_and_local_finish(self):
        with self.assertRaises(ValueError):
            self.app.action("/setup/install", {"client": str(self.tmp / "_retail_")})
        (self.root / ".flavor.info").write_text("wow")
        with self.assertRaisesRegex(ValueError, "another WoW edition"):
            self.app.action("/setup/install", {"client": str(self.root)})
        self.assertFalse((self.root / "Interface/AddOns").exists())
        (self.root / ".flavor.info").write_text("wowf")
        receipt = self.capture()
        self.assertEqual(receipt["character"], "Morrow")
        installed = self.root / "Interface/AddOns/AlloyRoute/AlloyRoute.lua"
        before = installed.stat().st_mtime_ns
        setup_wizard.install(self.root)
        self.assertEqual(installed.stat().st_mtime_ns, before)
        with patch.object(settings, "start_collector", side_effect=AssertionError):
            self.app.action("/setup/destination", {"choice": "local"})
        reopened = Companion(self.folder, self.root, scan)
        self.assertEqual(reopened.wizard.status()["step"], "finish")
        scan(self.root, self.folder, {})
        self.assertEqual(len(list(self.folder.glob("*.jsonl"))), 1)
        with closing(connect(self.folder)) as db, db:
            db.execute("UPDATE save_state SET sessions='[]'")
        self.assertEqual(reopened.wizard.status()["receipt"]["key"], receipt["key"])
        installed.write_text("old version")
        self.assertEqual(reopened.wizard.status()["step"], "client")
        setup_wizard.install(self.root)
        self.assertEqual(reopened.wizard.status()["step"], "finish")

    def test_rejected_simulated_and_other_installations(self):
        self.capture()
        with closing(connect(self.folder)) as db, db:
            db.execute("UPDATE entry SET origin='simulated'")
        self.assertEqual(self.app.wizard.status()["step"], "record")
        with closing(connect(self.folder)) as db, db:
            db.execute("UPDATE entry SET origin='real'")
            db.execute("UPDATE save_state SET status='rejected'")
        self.assertEqual(self.app.wizard.status()["step"], "record")
        with closing(connect(self.folder)) as db, db:
            db.execute("UPDATE save_state SET status='ok',path=?", (str(self.tmp / "another/WTF/AlloyRoute.lua"),))
        self.assertEqual(self.app.wizard.status()["step"], "record")

    def test_cloud_requires_receipts_for_the_same_save(self):
        key = self.capture()["key"]
        self.app.action("/setup/destination", {"choice": "cloud"})
        state = self.folder / ".delivery"
        state.mkdir()
        collector = Collector()
        self.addCleanup(collector.close)
        creds = {"otlp_user": "42", "otlp_token": "private-setup-test", "stack_url": "https://stack.example",
                 "otlp_url": "https://gateway.example/otlp"}
        self.assertEqual(self.app.wizard.status()["queued"], 1)
        with patch.object(setup_wizard, "docker_check"), patch.object(settings, "test_cloud", return_value={"ok": True}), \
                patch.object(settings, "start_collector") as start:
            self.app.action("/setup/send", creds)
            start.assert_called_once_with(self.folder)
        self.assertNotIn(creds["otlp_token"], json.dumps(self.app.wizard.status()))
        self.assertNotIn(creds["otlp_token"], self.app.wizard.file.read_text())
        self.assertEqual(self.app.wizard.status()["step"], "delivery")
        with closing(sqlite3.connect(state / "delivery.sqlite")) as db, db:
            db.execute("CREATE TABLE delivery (session TEXT,signal TEXT,next_batch INTEGER,PRIMARY KEY(session,signal))")
            db.execute("CREATE TABLE checkpoint (session TEXT PRIMARY KEY,stamp INTEGER)")
            export_signals.scan(db, self.folder, collector.endpoint)
            db.commit()
            self.assertEqual(self.app.wizard.status()["step"], "finish")
            db.execute("INSERT INTO partial(session,signal,batch,rejected,total,reason,at) VALUES (?,?,?,?,?,?,?)", (key, "logs", 0, 1, 2, "one refused", 1))
            db.commit()
            partial = self.app.wizard.status()
            self.assertEqual(partial["step"], "delivery")
            self.assertFalse(partial["signals"]["logs"])
            n = collector.requests
            export_signals.scan(db, self.folder, collector.endpoint)
            self.assertEqual(collector.requests, n)

    def test_docker_diagnostics(self):
        with patch("shutil.which", return_value=None), self.assertRaisesRegex(ValueError, "Install Docker"):
            setup_wizard.docker_check()
        with patch("shutil.which", return_value="docker"), patch("subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, "2.20.1")
            with self.assertRaisesRegex(ValueError, "Update Docker"):
                setup_wizard.docker_check()
            run.side_effect = [subprocess.CompletedProcess([], 0, "v2.24.4"), subprocess.CompletedProcess([], 1, "")]
            with self.assertRaisesRegex(ValueError, "Start Docker"):
                setup_wizard.docker_check()

    @skipUnless(sys.platform == "darwin", "macOS login item")
    def test_login_item_for_next_login(self):
        with patch.dict(os.environ, {"HOME": str(self.tmp)}):
            setup_wizard.register_login(self.app)
        path = self.tmp / "Library/LaunchAgents/com.azeroth-chronicle.companion.plist"
        with path.open("rb") as handle:
            plist = plistlib.load(handle)
        self.assertIn(str(self.folder), plist["ProgramArguments"])
        self.assertEqual(plist["EnvironmentVariables"]["AZEROTH_CHRONICLE_CLOUD_ENV"], str(settings.ENV))

    @skipUnless(sys.platform == "win32" and os.getenv("GITHUB_ACTIONS") == "true", "disposable Windows runner")
    def test_windows_login_registration(self):
        setup_wizard.register_login(self.app)
        subprocess.run(["powershell", "-NoProfile", "-Command",
            "$n='Azeroth Chronicle '+[System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value; "
            "$t=Get-ScheduledTask -TaskName $n -ErrorAction Stop; "
            "Unregister-ScheduledTask -TaskName $n -Confirm:$false; "
            "if ($t.Actions.Arguments -notlike '*--cloud-env*') {exit 1}"], check=True)

    def test_first_launch_and_reopen_share_one_watcher(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        runtime = self.tmp / "New player"
        location = (runtime, runtime / "exports", str(runtime / "cloud.env"))
        processes = []
        original = subprocess.Popen

        def spawn(*args, **kwargs):
            process = original(*args, **kwargs)
            processes.append(process)
            return process

        try:
            with patch.object(setup_launcher, "locations", return_value=location), \
                    patch.object(setup_launcher, "default_client", return_value=self.root), \
                    patch("webbrowser.open"), patch("subprocess.Popen", side_effect=spawn):
                setup_launcher.launch(port)
                setup_launcher.launch(port)
            self.assertEqual(len(processes), 1)
            self.assertTrue((runtime / "exports/.journal.sqlite").is_file() or (runtime / "exports").is_dir())
        finally:
            for process in processes:
                process.terminate()
                process.wait(timeout=10)

    def test_occupied_port_leaves_other_app_in_place(self):
        with socket.socket() as listener, patch.object(setup_launcher, "running", return_value=False), \
                patch("subprocess.Popen") as start:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            with self.assertRaisesRegex(ValueError, "in use"):
                setup_launcher.launch(listener.getsockname()[1])
            start.assert_not_called()

    @skipUnless(sync_playwright and os.getenv("CHRONICLE_BROWSER_TEST") == "1", "opt-in Chromium smoke test")
    def test_browser_keyboard_resume_and_real_save(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        process = subprocess.Popen([sys.executable, "-B", str(COMPANION / "watch_recordings.py"), "--port", str(port),
                                    "--export-dir", str(self.folder), "--client", str(self.root),
                                    "--cloud-env", str(settings.ENV)], stdout=subprocess.DEVNULL)
        try:
            for _ in range(50):
                if setup_launcher.running(url):
                    break
                time.sleep(.1)
            self.assertTrue(setup_launcher.running(url))
            with patch("webbrowser.open") as browser_open, patch("subprocess.Popen") as start:
                setup_launcher.launch(port)
                browser_open.assert_called_once_with(url + "/setup")
                start.assert_not_called()
            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                page = browser.new_page(viewport={"width": 390, "height": 844})
                errors = []
                page.on("pageerror", lambda err: errors.append(str(err)))
                page.goto(url + "/setup")
                expect(page.get_by_role("heading", name="Find your game")).to_be_focused()
                page.get_by_label("WoW Forever folder").focus()
                page.keyboard.press("Tab")
                expect(page.get_by_role("button", name="Browse…")).to_be_focused()
                page.keyboard.press("Tab")
                page.keyboard.press("Enter")
                expect(page.get_by_role("heading", name="Record a session")).to_be_visible()
                shutil.copyfile(FIXTURES / "undead_warrior.lua", self.save)
                page.get_by_role("button", name="Finish with local recording").click(timeout=20000)
                expect(page.get_by_role("heading", name="Your journal is ready")).to_be_visible()
                page.reload()
                expect(page.get_by_role("heading", name="Your journal is ready")).to_be_visible(timeout=10000)
                self.assertFalse(page.evaluate("document.documentElement.scrollWidth > innerWidth"))
                page.get_by_role("button", name="Review delivery choices").click()
                page.get_by_role("button", name="Connect Grafana Cloud").click()
                expect(page.get_by_label("Write token")).to_be_visible()
                self.assertEqual(errors, [])
                browser.close()
        finally:
            process.terminate()
            process.wait(timeout=10)
