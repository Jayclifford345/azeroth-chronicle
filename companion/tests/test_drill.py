"""End-to-end save and recovery drill against a disposable local collector. No Cloud credentials.

The real addon records a character across quick reloads and a clear. WoW's file rotation is
replayed from each saved generation. The watcher, exporter and journal then have to keep every
recoverable session, survive an interrupted and uncertain delivery, and accept only a fresh code.
"""
import json
import os
import shutil
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from test_checkpoints import preload
from test_recording import Workspace, needs_lua, read_recording
import backup
import export_signals
from control import Companion
from watch_recordings import scan as watch


class Collector:
    """Accepts OTLP JSON like Alloy does and counts what arrived, per session."""

    def __init__(self):
        self.up, self.logs, self.requests = True, {}, 0
        collector = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if not collector.up:
                    self.send_response(503)
                    self.end_headers()
                    return
                collector.requests += 1
                for resource in body.get("resourceLogs", []):
                    for scope in resource["scopeLogs"]:
                        for record in scope["logRecords"]:
                            line = json.loads(record["body"]["stringValue"])
                            key = (line["session_id"], line.get("seq", line["type"]))
                            collector.logs[key] = collector.logs.get(key, 0) + 1
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.endpoint = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@needs_lua
class SaveAndRecoveryDrill(Workspace):
    def setUp(self):
        super().setUp()
        self.client = self.tmp / "client"
        self.save = self.client / "WTF/Account/drill/Stonewake/Morrow/SavedVariables/AlloyRoute.lua"
        self.save.parent.mkdir(parents=True)
        self.folder = self.tmp / "exports"
        self.state = self.folder / ".delivery"
        self.state.mkdir(parents=True)
        self.app = Companion(self.folder, self.client, watch)
        self.collector = Collector()
        self.addCleanup(self.collector.close)

    def write_generation(self, generation):
        """WoW renames the previous SavedVariables to .bak, then writes the new file."""
        if self.save.exists():
            os.replace(self.save, self.save.with_name("AlloyRoute.lua.bak"))
        shutil.copyfile(generation, self.save)

    def exporter(self):
        db = sqlite3.connect(self.state / "delivery.sqlite")
        db.execute("CREATE TABLE IF NOT EXISTS delivery (session TEXT, signal TEXT, next_batch INTEGER,"
                   " PRIMARY KEY(session, signal))")
        db.execute("CREATE TABLE IF NOT EXISTS checkpoint (session TEXT PRIMARY KEY, stamp INTEGER)")
        export_signals.delivery_tables(db)
        return db

    def status(self, cloud=True):
        with patch("control.public_cloud", return_value={"otlp_token_set": cloud}):
            return self.app.status()

    def test_quick_reloads_bak_rotation_interrupted_delivery_and_clear_code(self):
        generations = self.tmp / "generations"
        generations.mkdir()
        move = "function() S.x = S.x + 0.002 end"
        with patch.dict(os.environ, {"ALLOYROUTE_GENERATIONS": str(generations)}):
            self.run_scenario(f"""
H.slash("start")
H.advance(60, {move})
H.reload()                                   -- gen1: S1
H.advance(60, {move})
assert(H.click("Save & Reload")); H.reload() -- gen2: S1, S2. The watcher never sees it.
H.slash("clear confirm")                     -- the in-game Clear… after Save & Reload
H.advance(60, {move})
H.reload()                                   -- gen3: S3 only
H.advance(60, {move})
H.logout()                                   -- gen4: S3, S4
""")
        gen = {n: generations / f"gen{n}.lua" for n in range(1, 5)}
        sessions = {n: read_recording.read_file(gen[n])[0] for n in gen}
        self.assertEqual([len(sessions[n]) for n in gen], [1, 2, 1, 2])
        all_sessions = {h["session_id"]: h for n in gen for h in sessions[n]}
        self.assertEqual(len(all_sessions), 4)

        # The watcher reads gen1, then misses gen2 entirely: by its next scan WoW has written gen3.
        self.write_generation(gen[1])
        self.assertFalse(watch(self.client, self.folder, {}))
        stale_code = self.status(cloud=False)["buffer"]["code"]
        self.write_generation(gen[2])
        self.write_generation(gen[3])
        notice = watch(self.client, self.folder, {})
        self.assertIn("from WoW's backup save", notice)
        exported = {json.loads(p.read_text().splitlines()[0])["session_id"] for p in self.folder.glob("*.jsonl")}
        self.assertEqual(exported, {h["session_id"] for h in sessions[1] + sessions[2] + sessions[3]})
        self.assertFalse(watch(self.client, self.folder, {}), "the backup-only session is queued once")

        # Delivery is interrupted, then the exporter stops after sending a batch it never recorded.
        db = self.exporter()
        self.collector.up = False
        export_signals.scan(db, self.folder, self.collector.endpoint)
        self.assertEqual(self.collector.requests, 0)
        first = sorted(self.folder.glob("*.jsonl"))[0].stem
        with db:
            db.execute("INSERT INTO inflight VALUES (?, 'logs', 0, 'unknown', 0)", (first,))
        db.close()
        db = self.exporter()
        with db:
            export_signals.adopt_inflight(db)  # what the exporter does when it starts
        self.collector.up = True
        (self.state / "retry-now").touch()
        export_signals.scan(db, self.folder, self.collector.endpoint, self.state / "retry-now")
        export_signals.scan(db, self.folder, self.collector.endpoint)
        status = self.status()
        self.assertTrue(all(item["logs"] and item["metrics"] and item["traces"] for item in status["sessions"]))
        outcome, = db.execute("SELECT outcome FROM uncertain WHERE session=?", (first,)).fetchone()
        self.assertEqual(outcome, "changed", "the recorded digest was a placeholder, so the resend is flagged")

        # Every recoverable event arrived exactly once, and acknowledged batches stay acknowledged.
        for path in self.folder.glob("*.jsonl"):
            header, *rows = [json.loads(line) for line in path.read_text().splitlines()]
            for row in rows:
                self.assertEqual(self.collector.logs.get((header["session_id"], row["seq"])), 1)
        sent = self.collector.requests
        db.close()
        db = self.exporter()
        export_signals.adopt_inflight(db)
        export_signals.scan(db, self.folder, self.collector.endpoint)
        self.assertEqual(self.collector.requests, sent)

        # A backup restored elsewhere brings back the whole journal and sends nothing again.
        db.close()
        backup.create(self.folder, self.tmp / "backup")
        restored = self.tmp / "restored"
        backup.restore(self.tmp / "backup", restored)
        again = sqlite3.connect(restored / ".delivery" / "delivery.sqlite")
        export_signals.scan(again, restored, self.collector.endpoint)
        again.close()
        self.assertEqual(self.collector.requests, sent)
        restored_app = Companion(restored, self.client, watch)
        self.assertEqual({c["character"] for c in restored_app.status()["characters"]}, {"Morrow"})

        # gen4 reaches disk. Once delivered, only its code clears it, and recording continues.
        self.write_generation(gen[4])
        watch(self.client, self.folder, {})
        db = self.exporter()
        export_signals.scan(db, self.folder, self.collector.endpoint)
        export_signals.scan(db, self.folder, self.collector.endpoint)
        db.close()
        buffer = self.status()["buffer"]
        self.assertTrue(buffer["safe"], buffer)
        self.assertNotEqual(buffer["code"], stale_code)
        recording = read_recording.saved_variables(self.save.read_text())["AlloyRouteRecording"]
        saved, messages = self.run_scenario(preload(recording) + f"""
H.slash("clear {stale_code}")
H.slash("clear {buffer['code']}")
H.advance(60, {move})
H.logout()
""")
        self.assertIn("doesn't match", messages)
        self.assertIn("Recording continues.", messages)
        final = read_recording.saved_variables(saved)["AlloyRouteRecording"]
        kept, events = read_recording.decode(final)
        self.assertEqual(len(kept), 1, "only the new session remains in game")
        self.assertNotIn(kept[0]["session_id"], all_sessions)
        self.assertGreater(len(events), 1)
