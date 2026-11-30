"""Loopback-only HTTP interface to the companion. No external Python dependencies."""
import json
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sqlite3
import subprocess
import threading
import time
from contextlib import closing
import os
from journal import SIMULATED, connect, gaps, history, saved_buffer
from portrait import Portraits
import re
from urllib.parse import parse_qs, urlsplit

import recovery
from setup_wizard import Wizard
from setup_launcher import APP_ID
from export_signals import GROWTH_SIGNAL, SUMMARY_SIGNAL, TRACE_SIGNAL, activity_trace_id
from read_recording import MAX_BYTES, MAX_ROWS
from settings import configure_cloud, load_settings, public_cloud, request_retry, save_private, start_collector, test_cloud
from simulate import simulate

UI = Path(__file__).with_name("ui")
ASSETS = {"/setup": ("setup.html", "text/html"), "/setup.css": ("setup.css", "text/css"),
          "/setup.js": ("setup.js", "text/javascript"), "/field-plate.jpg": ("field-plate.jpg", "image/jpeg"), "/": ("index.html", "text/html"), "/app.css": ("app.css", "text/css"),
          "/app.js": ("app.js", "text/javascript"), "/paper.svg": ("paper.svg", "image/svg+xml"),
          "/leather.svg": ("leather.svg", "image/svg+xml")}


class Companion:
    def __init__(self, folder, client, scan):
        self.folder = folder.resolve()
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / ".journey").mkdir(exist_ok=True)
        self.config = load_settings(self.folder, client)
        self.scan = scan
        self.lock = threading.RLock()
        self.wakeup = threading.Event()
        self.seen = {}
        self.error = ""
        self.portraits = Portraits(self.folder)
        self.portrait_lock = threading.Lock()
        self.wizard = Wizard(self)

    def watch(self):
        while True:
            with self.lock:
                self.wakeup.clear()
                if self.config["mode"] == "real":
                    try:
                        self.error = self.scan(Path(self.config["client"]), self.folder, self.seen) or ""
                    except OSError as exc:
                        self.error = str(exc)
                interval = self.config["interval"]
            self.wakeup.wait(interval)

    def settings(self, data):
        with self.lock:
            mode = data.get("mode", self.config["mode"])
            client = Path(data.get("client", self.config["client"])).expanduser()
            interval = int(data.get("interval", self.config["interval"]))
            if mode not in ("real", "simulated") or not client.is_absolute() or not 1 <= interval <= 300:
                raise ValueError("Choose a mode, an absolute WoW client path, and a scan interval from 1 to 300 seconds.")
            config = {"mode": mode, "client": str(client), "interval": interval}
            save_private(self.folder / ".companion.json", json.dumps(config))
            self.config = config
            self.wakeup.set()

    def delivery_state(self):
        """Read-only view of the exporter's receipts. The exporter container owns this database."""
        state = self.folder / ".delivery" / "delivery.sqlite"
        d = {"sent": set(), "checks": {}, "attempts": {}, "offsets": {}, "health": None, "partial": {},
             "uncertain": {}}
        if not state.is_file():
            return d
        with closing(sqlite3.connect(state.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "delivery" in tables:
                d["sent"].update(db.execute("SELECT session,signal FROM delivery WHERE next_batch=-1"))
            if "checkpoint" in tables:
                d["checks"].update(db.execute("SELECT session,stamp/1000000 FROM checkpoint"))
            if "attempt" in tables:
                columns = {r[1] for r in db.execute("PRAGMA table_info(attempt)")}
                extra = ",failures,next_at,permanent" if "permanent" in columns else ",0,NULL,0"
                for key, signal, at, ack, error, failures, next_at, permanent in db.execute(
                        "SELECT session,signal,at,ack,error" + extra + " FROM attempt"):
                    d["attempts"][key, signal] = dict(at=at, ack=ack, error=error, failures=failures,
                                                      next_at=next_at, permanent=permanent == 1,
                                                      skipped=permanent == 2)
            if "tail" in tables:
                d["offsets"].update(db.execute("SELECT session,bytes FROM tail"))
            if "health" in tables:
                d["health"] = db.execute("SELECT at,ready FROM health WHERE id=1").fetchone()
            if "partial" in tables:
                for key, signal, batch, rejected, total, reason, at in db.execute(
                        "SELECT session,signal,batch,rejected,total,reason,at FROM partial"):
                    d["partial"].setdefault(key, []).append(dict(signal=signal, batch=batch, rejected=rejected,
                                                                 total=total, reason=reason, at=at))
            if "uncertain" in tables:
                for key, signal, batch, first_at, resolved_at, outcome in db.execute(
                        "SELECT session,signal,batch,first_at,resolved_at,outcome FROM uncertain"):
                    d["uncertain"].setdefault((key, signal), []).append(dict(batch=batch, first_at=first_at,
                                                                             resolved_at=resolved_at, outcome=outcome))
        with closing(connect(self.folder)) as journal:
            reviewed = set(journal.execute("SELECT session, signal, batch FROM partial_review"))
        for key, items in list(d["partial"].items()):
            for item in items:
                item["reviewed"] = (key, item["signal"], item["batch"]) in reviewed
        return d

    def delivered(self, key, d):
        path = self.folder / (key + ".jsonl")
        logs = (key, "logs") in d["sent"] or (path.is_file() and d["offsets"].get(key, -1) >= path.stat().st_size)
        return logs and all((key, s) in d["sent"] for s in ("checkpoint_metrics", GROWTH_SIGNAL, TRACE_SIGNAL))

    def attention(self, key, d):
        """Refusals and unreviewed partial acceptances that need a person to look."""
        refused = [a for (k, sig), a in d["attempts"].items() if k == key and a["error"] and a["permanent"]]
        partial = [p for p in d["partial"].get(key, []) if not p["reviewed"]]
        return refused, partial

    def status(self, selected=None):
        with self.lock:
            sessions, latest, characters = history(self.folder, self.config["mode"], selected)
            d = self.delivery_state()
            for item in sessions:
                key = item["key"]
                path = self.folder / (key + ".jsonl")
                item["local_only"] = not path.is_file() and (self.folder / SIMULATED / (key + ".jsonl")).is_file()
                item["logs_read"] = path.is_file() and d["offsets"].get(key, -1) >= path.stat().st_size
                item.update(checkpoint_ms=d["checks"].get(key), trace_id=activity_trace_id(key))
                for name, signal in (("logs", "logs"), ("metrics", "checkpoint_metrics"), ("traces", TRACE_SIGNAL),
                                     ("summary", SUMMARY_SIGNAL)):
                    item[name] = (key, signal) in d["sent"]
                    item[name + "_attempt"] = dict(d["attempts"].get((key, signal), {}))
                    unsure = d["uncertain"].get((key, signal), [])
                    if unsure:
                        item[name + "_attempt"]["uncertain"] = unsure[-1]
                if item["metrics"] and (key, GROWTH_SIGNAL) not in d["sent"]:
                    item["metrics"] = False
                if (key, GROWTH_SIGNAL) in d["attempts"]:
                    item["metrics_attempt"] = d["attempts"][key, GROWTH_SIGNAL]
                item["partial"] = d["partial"].get(key, [])
            cloud = public_cloud()
            buffer = None
            character = sessions[0]["character_key"] if sessions else None
            if character:
                buffer = self.buffer(character, d, cloud["otlp_token_set"])
            receipt = None
            if latest and self.config["mode"] == "real":
                receipt = self.receipt(latest, d)
            health = d["health"]
            if not health or time.time() - health[0] > 90:
                collector = "No recent collector check"
            else:
                collector = "Alloy ready" if health[1] else "Alloy offline"
            return {"config": self.config.copy(), "client_present": Path(self.config["client"]).is_dir(),
                    "portrait_configured": all(self.portraits.credentials()), "characters": characters,
                    "cloud": cloud, "sessions": sessions, "buffer": buffer, "latest": latest, "receipt": receipt,
                    "gaps": gaps(self.folder, sessions, character) if character else [],
                    "delivery": self.summary(d), "cloud_problem": self.cloud_problem(d),
                    "collector": collector, "error": self.error}

    def summary(self, d):
        """The figures the exporter reports to Cloud, shown here so an outage is visible locally."""
        pending = [p for p in self.folder.glob("*.jsonl") if not self.delivered(p.stem, d)]
        families = {"logs": ("logs", SUMMARY_SIGNAL), "metrics": ("checkpoint_metrics", GROWTH_SIGNAL),
                    "traces": (TRACE_SIGNAL,)}
        last = {name: max((a["ack"] for (k, sig), a in d["attempts"].items() if sig in signals and a["ack"]),
                          default=None) for name, signals in families.items()}
        return {"pending": len(pending),
                "oldest_pending_seconds": int(time.time() - min(p.stat().st_mtime for p in pending)) if pending else 0,
                "last_delivery": last}

    AUTH = re.compile(r"\b40[13]\b|unauthori[sz]ed|authenticat|invalid (?:token|credentials)|forbidden", re.I)

    def cloud_problem(self, d):
        """One settings message when Cloud rejects the credentials, instead of one per session."""
        errors = [a["error"] for a in d["attempts"].values() if a.get("error") and not a.get("skipped")]
        if any(self.AUTH.search(e) for e in errors):
            return ("Grafana Cloud rejected the token or instance ID. Update them under Settings → Grafana Cloud, "
                    "click Test connection, then Save and start collector.")
        return None

    def receipt(self, latest, d):
        """The line the addon prints after Save & Reload, advanced through Read, Archived and Delivered."""
        key = latest["key"]
        stage = "Read"
        with closing(connect(self.folder)) as db:
            row = db.execute("SELECT archived, sessions FROM save_state WHERE archived IS NOT NULL AND sessions LIKE ? "
                             "ORDER BY read_at DESC LIMIT 1", (f'%"{key}"%',)).fetchone()
        if row:
            stage = "Archived"
        if self.delivered(key, d):
            stage = "Delivered"
        return {"character": latest["character"], "ended": latest["ended"], "rows": latest.get("rows"),
                "read_at": latest["read_at"], "stage": stage}

    def buffer(self, character, d, cloud_configured):
        """How full the character's in-game recording is, and whether clearing it can lose anything."""
        save = saved_buffer(self.folder, character)
        if save is None:
            return None
        keys = save["sessions"]
        usage = max((save["rows"] or 0) / MAX_ROWS, (save["bytes"] or 0) / MAX_BYTES)
        with closing(connect(self.folder)) as db:
            row = db.execute("SELECT header FROM entry WHERE json_extract(header,'$.character_key')=? LIMIT 1",
                             (character,)).fetchone()
        name = json.loads(row[0])["character"] if row else "This character"
        result = {"rows": save["rows"] or 0, "bytes": save["bytes"] or 0, "percent": round(usage * 100, 1),
                  "sessions": len(keys), "read_at": save["read_at"], "status": save["status"], "code": None,
                  "character": name}
        exported = [k for k in keys if (self.folder / (k + ".jsonl")).is_file()]
        delivered = [k for k in exported if self.delivered(k, d)]
        refused = sum(bool(self.attention(k, d)[0]) for k in exported)
        partial = sum(bool(self.attention(k, d)[1]) for k in exported)
        result.update(pending=len(exported) - len(delivered), delivered=len(delivered), refused=refused,
                      partial=partial)
        blockers = []
        if save["status"] == "rejected":
            result.update(safe=False, headline=f"Keep this save · {name}'s latest save could not be read",
                          verdict=(save["detail"] or "") + " The original is kept locally.")
            return result
        if not keys:
            result.update(safe=False, headline=f"{name} · nothing saved", verdict="The in-game recording is empty.")
            return result
        if save["damaged"]:
            blockers.append(f"{save['damaged']} damaged session{'s are' if save['damaged'] > 1 else ' is'} kept locally")
        if save["conflicts"]:
            blockers.append(f"{save['conflicts']} session{'s conflict' if save['conflicts'] > 1 else ' conflicts'} "
                            "with an earlier export")
        if len(exported) < len(keys):
            blockers.append(f"{len(keys) - len(exported)} session{'s are' if len(keys) - len(exported) > 1 else ' is'} "
                            "not exported yet")
        if refused:
            blockers.append(f"{refused} session{'s need' if refused > 1 else ' needs'} attention")
        if partial:
            blockers.append(f"{partial} session{'s were' if partial > 1 else ' was'} only partly accepted")
        if cloud_configured and not blockers and len(delivered) < len(keys):
            blockers.append(f"{len(keys) - len(delivered)} session{'s are' if len(keys) - len(delivered) > 1 else ' is'} "
                            "still being delivered")
        if blockers:
            result.update(safe=False, headline=f"Keep this save · {'; '.join(blockers)}",
                          verdict="Clearing now could remove the only copy in game. Check the session ledger.")
        elif not cloud_configured:
            result.update(safe=True, code=save["code"],
                          headline=f"{name} · {len(keys)} of {len(keys)} sessions exported",
                          verdict="Every saved session is on this computer. Clearing keeps them, and they are sent "
                          "once you connect Grafana Cloud.")
        else:
            result.update(safe=True, code=save["code"],
                          headline=f"{name} · {len(delivered)} of {len(keys)} sessions delivered",
                          verdict="Every saved session is in Grafana Cloud. You can clear the in-game recording.")
        return result

    def action(self, route, data):
        if route == "/setup/browse":
            # A native picker owns its own UI thread. Keep the watcher free while it is open.
            result = subprocess.run([os.sys.executable, str(Path(__file__).with_name("setup_launcher.py")), "--pick-folder"],
                                    capture_output=True, timeout=180)
            if result.returncode:
                raise ValueError("The folder picker is unavailable. Paste your WoW folder path into the field.")
            return {"path": json.loads(result.stdout)}
        if route.startswith("/setup/"):
            with self.lock:
                return self.wizard.action(route[len("/setup/"):], data)
        if route == "/portrait-settings":
            with self.portrait_lock:
                self.portraits.configure(data.get("client_id"), data.get("secret"))
        elif route == "/portrait":
            key = data.get("session")
            if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{64}", key):
                raise ValueError("Select a recorded character.")
            with self.lock:
                sessions, _, _ = history(self.folder, selected=data.get("character"))
                item = next((s for s in sessions if s["key"] == key and s["origin"] == "real"), None)
                if not item:
                    raise ValueError("Portraits are available for real character saves.")
                with (self.folder / (key + ".jsonl")).open() as stream:
                    header = json.loads(next(stream))
            with self.portrait_lock:
                return self.portraits.lookup(header, item["character_key"], item["full_name"])
        elif route == "/settings":
            self.settings(data)
        elif route == "/simulate":
            with self.lock:
                if self.config["mode"] != "simulated":
                    raise ValueError("Switch to Simulated mode to generate a recording.")
                simulate(data.get("example"), self.folder)
        elif route == "/cloud":
            with self.lock:
                configure_cloud(data)
                start_collector(self.folder)
        elif route == "/start-collector":
            with self.lock:
                start_collector(self.folder)
        elif route == "/retry":
            request_retry(self.folder)
        elif route == "/test-cloud":
            return test_cloud(data)
        elif route == "/archives":
            return {"archives": recovery.archives(self.folder)}
        elif route == "/recovery-preview":
            with self.lock:
                d = self.delivery_state()
                return recovery.preview(self.folder, data.get("archive"), lambda key: self.delivered(key, d))
        elif route == "/recover":
            with self.lock:
                return recovery.recover(self.folder, data.get("archive"))
        elif route == "/send-simulation":
            key = data.get("session")
            if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{64}", key):
                raise ValueError("Select a simulated session.")
            source, dest = self.folder / SIMULATED / (key + ".jsonl"), self.folder / (key + ".jsonl")
            if not source.is_file():
                raise ValueError("That simulation is no longer on this computer.")
            try:
                os.link(source, dest)  # the exporter picks up top-level files
            except FileExistsError:
                pass
        elif route == "/review-partial":
            key = data.get("session")
            if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{64}", key):
                raise ValueError("Select a session.")
            d = self.delivery_state()
            with closing(connect(self.folder)) as db, db:
                db.executemany("INSERT OR IGNORE INTO partial_review VALUES (?,?,?,?)",
                               [(key, p["signal"], p["batch"], time.time()) for p in d["partial"].get(key, [])])
        else:
            raise ValueError("Unknown action.")


def serve(app, port):
    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, body, kind="application/json"):
            self.send_response(status)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' https://render.worldofwarcraft.com; frame-ancestors 'none'; form-action 'self'")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def allowed(self):
            hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
            return self.headers.get("Host") in hosts

        def do_GET(self):
            if not self.allowed():
                return self.reply(403, b"{}")
            path = urlsplit(self.path).path
            if path == "/setup/identity":
                return self.reply(200, json.dumps({"app": APP_ID}).encode())
            if path == "/setup/status":
                try:
                    with app.lock:
                        state = app.wizard.status()
                    return self.reply(200, json.dumps(state).encode())
                except (OSError, ValueError, sqlite3.Error):
                    return self.reply(503, b'{"error":"Cannot read setup evidence right now. Retry in a moment."}')
            if path == "/status":
                return self.reply(200, json.dumps(app.status(parse_qs(urlsplit(self.path).query).get("character",[None])[0])).encode())
            if path in ASSETS:
                name, kind = ASSETS[path]
                return self.reply(200, (UI / name).read_bytes(), kind)
            self.reply(404, b"{}")

        def do_POST(self):
            if (not self.allowed() or self.headers.get("Origin") != "http://" + self.headers.get("Host", "")
                    or self.headers.get_content_type() != "application/json"):
                return self.reply(403, b'{"error":"Use the local companion page."}')
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 16000:
                    raise ValueError("Invalid request size.")
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError("Expected a settings object.")
                result = app.action(self.path, data)
            except subprocess.SubprocessError:
                return self.reply(400, b'{"error":"The system command failed or timed out. Check the application is available and retry."}')
            except (ValueError, TypeError, OSError, sqlite3.Error) as exc:
                return self.reply(400, json.dumps({"error": str(exc)}).encode())
            self.reply(200, json.dumps(result or {"ok":True}).encode())

        def log_message(self, fmt, *args):
            if self.command != "GET":
                logging.info(fmt, *args)

    # Bind first, so a second instance cannot start watching or writing.
    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        app.port = server.server_port
        threading.Thread(target=app.watch, daemon=True).start()
        print(f"Azeroth Chronicle companion: http://127.0.0.1:{port}", flush=True)
        server.serve_forever()
