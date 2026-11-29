"""Delivery backoff, refusals, companion health, buffer verdicts and dashboards. No Lua needed."""
import io
import json
import shutil
import sqlite3
from email.message import Message
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from test_recording import FIXTURES, Workspace, read_recording
import export_signals
import settings
from control import Companion
from watch_recordings import scan as watch

DASHBOARDS = Path(__file__).resolve().parents[2] / "cloud"


def http_error(code, body=b"", headers=None):
    message = Message()
    for key, value in (headers or {}).items():
        message[key] = value
    return HTTPError("http://alloy/v1/logs", code, "refused", message, io.BytesIO(body))


def delivery_db(test):
    db = sqlite3.connect(":memory:")
    test.addCleanup(db.close)
    db.execute("CREATE TABLE delivery(session,signal,next_batch, PRIMARY KEY(session,signal))")
    db.execute("CREATE TABLE checkpoint(session PRIMARY KEY,stamp)")
    return db


class Backoff(Workspace):
    def setUp(self):
        super().setUp()
        sessions, events = read_recording.read_file(FIXTURES / "undead_warrior.lua")
        read_recording.write_sessions(self.tmp, sessions[:1], events[:sessions[0]["rows"]])
        self.path, = self.tmp.glob("*.jsonl")
        self.db = delivery_db(self)

    def attempts(self):
        return {signal: (failures, next_at and round(next_at - at), permanent, error) for signal, at, next_at, failures, permanent, error
                in self.db.execute("SELECT signal, at, next_at, failures, permanent, error FROM attempt")}

    def test_transient_failures_back_off_and_retry_now_resets(self):
        with patch.object(export_signals, "post", side_effect=URLError(ConnectionRefusedError())):
            waiting = export_signals.scan(self.db, self.tmp, "http://alloy")
        self.assertEqual(waiting, {self.path.stem})
        first = self.attempts()
        self.assertEqual(set(first), {"checkpoint_metrics", export_signals.TRACE_SIGNAL, "logs",
                                      export_signals.SUMMARY_SIGNAL})
        self.assertEqual(first["logs"], (1, 10, 0, "Collector unreachable (connection refused)"))
        with patch.object(export_signals, "post") as post:
            self.assertEqual(export_signals.scan(self.db, self.tmp, "http://alloy"), {self.path.stem})
            post.assert_not_called()
        marker = self.tmp / "retry-now"
        marker.touch()
        with patch.object(export_signals, "post", side_effect=URLError(TimeoutError())):
            export_signals.scan(self.db, self.tmp, "http://alloy", marker)
        self.assertFalse(marker.exists())
        self.assertEqual(self.attempts()["logs"][:2], (2, 20))
        marker.touch()
        with patch.object(export_signals, "post"):
            self.assertEqual(export_signals.scan(self.db, self.tmp, "http://alloy", marker), set())
        self.assertTrue(all(error is None and failures == 0 for failures, _, _, error in self.attempts().values()))

    def test_refusal_needs_attention_and_keeps_the_reason(self):
        body = json.dumps({"message": "entry too far behind, oldest acceptable timestamp is 2026-11-22 Basic c2VjcmV0"})
        refusal = http_error(400, body.encode())
        with patch.object(export_signals, "post", side_effect=lambda *a: (_ for _ in ()).throw(http_error(400, body.encode()))):
            export_signals.scan(self.db, self.tmp, "http://alloy")
        failures, delay, permanent, error = self.attempts()["logs"]
        self.assertEqual((failures, delay, permanent), (1, export_signals.ATTENTION_DELAY, 1))
        self.assertEqual(self.attempts()[export_signals.SUMMARY_SIGNAL][2], 2, "a refused summary is not held")
        self.assertTrue(error.startswith("HTTP 400 · entry too far behind"))
        self.assertNotIn("c2VjcmV0", error)
        self.assertEqual(export_signals.describe(refusal)[1], True)

    def test_rate_limits_and_partial_rejections(self):
        reason, permanent, wait = export_signals.describe(http_error(429, b"slow down", {"Retry-After": "120"}))
        self.assertEqual((reason, permanent, wait), ("HTTP 429 · slow down", False, 120))
        self.assertFalse(export_signals.describe(http_error(503))[1])
        self.assertEqual(export_signals.describe(OSError("/Users/someone/private"))[0], "OSError")

        class Reply(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        reply = Reply(json.dumps({"partialSuccess": {"rejectedLogRecords": 3, "errorMessage": "too old"}}).encode())
        with patch.object(export_signals, "urlopen", return_value=reply):
            self.assertEqual(export_signals.post("http://alloy", "logs", {}), (3, "too old"))
        self.assertTrue(export_signals.describe(export_signals.Rejected("Invalid session export"))[1])

    def test_companion_health_gauges(self):
        with patch.object(export_signals, "post", side_effect=http_error(401)):
            waiting = export_signals.scan(self.db, self.tmp, "http://alloy")
        payload = export_signals.companion_metrics(self.db, self.tmp, waiting, now=self.path.stat().st_mtime + 90)
        resource = payload["resourceMetrics"][0]
        self.assertEqual(resource["resource"]["attributes"][0]["value"]["stringValue"], "wow-alloyroute-companion")
        values = {m["name"]: int(m["gauge"]["dataPoints"][0]["asInt"]) for m in resource["scopeMetrics"][0]["metrics"]}
        self.assertEqual(values, {"wow_companion_exported_sessions": 1, "wow_companion_pending_sessions": 1,
                                  "wow_companion_retrying_deliveries": 0, "wow_companion_blocked_deliveries": 3,
                                  "wow_companion_oldest_pending_seconds": 90, "wow_companion_partial_sessions": 0,
                                  "wow_companion_uncertain_batches": 0})
        self.assertTrue(all("attributes" not in m["gauge"]["dataPoints"][0] for m in resource["scopeMetrics"][0]["metrics"]))


def synthetic_session(rows, session_id="ab12cd34ef56"):
    """A valid v2 recording with one session of snapshot rows."""
    start = 1790000000
    body = [f"v2|{session_id}|{start}|1.60.1.71139|eu|Stonewake|Morrow|Player-1001-0A1B2C3D|Scourge|5|WARRIOR|1|Horde"]
    for seq in range(1, rows + 1):
        body.append(f"s|{start + seq}|{seq}|10|{seq}|7600|300|300|1|RAGE|0|100|0|1420|Tirisfal%20Glades|1000|{seq % 10000}")
    body.append(f"e|{start + rows + 1}|{rows}|save")
    return ";".join(body)


class PartialAndUncertain(Workspace):
    def setUp(self):
        super().setUp()
        sessions, events = read_recording.decode(synthetic_session(128))
        read_recording.write_sessions(self.tmp, sessions, events)
        self.path, = self.tmp.glob("*.jsonl")
        self.db = delivery_db(self)

    def test_collector_accepts_127_of_128_records(self):
        calls = []

        def collector(endpoint, signal, payload):
            calls.append(export_signals.batch_size(payload))
            if signal == "logs" and calls[-1] == 128:
                return 1, "entry too far behind"
            return None

        with patch.object(export_signals, "post", side_effect=collector):
            export_signals.scan(self.db, self.tmp, "http://alloy")
        rejected, total, reason, payload = self.db.execute(
            "SELECT rejected, total, reason, payload FROM partial WHERE signal='logs'").fetchone()
        self.assertEqual((rejected, total, reason), (1, 128, "entry too far behind"))
        self.assertEqual(export_signals.batch_size(json.loads(payload)), 128, "the batch is kept locally")
        with patch.object(export_signals, "post") as post:
            export_signals.scan(self.db, self.tmp, "http://alloy")
            post.assert_not_called()  # the accepted records are not sent again
        values = {m["name"]: m["gauge"]["dataPoints"] for m in export_signals.companion_metrics(
            self.db, self.tmp, set())["resourceMetrics"][0]["scopeMetrics"][0]["metrics"]}
        self.assertEqual(values["wow_companion_partial_sessions"][0]["asInt"], "1")
        families = {p["attributes"][0]["value"]["stringValue"] for p in values["wow_companion_last_delivery_timestamp_seconds"]}
        self.assertEqual(families, {"logs", "metrics", "traces"})

    def test_timeout_makes_delivery_uncertain_and_an_identical_resend_resolves_it(self):
        with patch.object(export_signals, "post", side_effect=URLError(TimeoutError())):
            export_signals.scan(self.db, self.tmp, "http://alloy")
        unsure = self.db.execute("SELECT signal, resolved_at FROM uncertain").fetchall()
        self.assertTrue(unsure and all(at is None for _, at in unsure))
        self.assertFalse(self.db.execute("SELECT 1 FROM inflight").fetchone())
        stamp = self.db.execute("SELECT stamp FROM checkpoint").fetchone()[0]
        self.db.execute("UPDATE attempt SET next_at=NULL")
        later = stamp / 1e9 + 7200  # beyond the one-hour refresh window
        with patch.object(export_signals, "post"), patch.object(export_signals.time, "time_ns",
                                                                 return_value=int(later * 1e9)):
            export_signals.scan(self.db, self.tmp, "http://alloy")
        self.assertEqual(self.db.execute("SELECT stamp FROM checkpoint").fetchone()[0], stamp,
                         "an uncertain metric batch keeps its timestamp so a duplicate is recognisable")
        outcomes = {o for o, in self.db.execute("SELECT outcome FROM uncertain")}
        self.assertEqual(outcomes, {"identical"})

    def test_refused_connection_is_not_uncertain(self):
        with patch.object(export_signals, "post", side_effect=URLError(ConnectionRefusedError())):
            export_signals.scan(self.db, self.tmp, "http://alloy")
        self.assertFalse(self.db.execute("SELECT 1 FROM uncertain").fetchone())


class ClearVerdict(Workspace):
    def setUp(self):
        super().setUp()
        self.client = self.tmp / "client"
        self.save = self.client / "WTF/Account/test/Realm/Hero/SavedVariables/AlloyRoute.lua"
        self.save.parent.mkdir(parents=True)
        shutil.copyfile(FIXTURES / "undead_warrior.lua", self.save)
        self.folder = self.tmp / "exports"
        self.app = Companion(self.folder, self.client, watch)
        self.assertFalse(watch(self.client, self.folder, {}))

    def buffer(self, cloud):
        with patch("control.public_cloud", return_value={"otlp_token_set": cloud}):
            return self.app.status()["buffer"]

    def test_usage_and_verdict_follow_delivery(self):
        raw = read_recording.saved_variables(self.save.read_text())[read_recording.VARIABLE]
        sessions, _ = read_recording.read_file(self.save)
        b = self.buffer(cloud=False)
        self.assertEqual((b["bytes"], b["rows"], b["sessions"]), (len(raw.encode()), sum(h["rows"] for h in sessions),
                                                                   len(sessions)))
        self.assertEqual(b["percent"], round(max(b["rows"] / 4096, b["bytes"] / 1e6) * 100, 1))
        self.assertTrue(b["safe"])
        self.assertEqual(b["headline"], "Morrow · 1 of 1 sessions exported")
        self.assertEqual(b["code"], read_recording.checkpoint_code(raw))

        b = self.buffer(cloud=True)
        self.assertFalse(b["safe"])
        self.assertIsNone(b["code"])
        self.assertEqual(b["pending"], len(sessions))
        self.assertIn("still being delivered", b["headline"])
        state = self.folder / ".delivery"
        state.mkdir()
        db = sqlite3.connect(state / "delivery.sqlite")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE delivery(session,signal,next_batch, PRIMARY KEY(session,signal))")
        db.execute("CREATE TABLE checkpoint(session PRIMARY KEY,stamp)")
        with patch.object(export_signals, "post"):
            export_signals.scan(db, self.folder, "http://alloy")
            export_signals.scan(db, self.folder, "http://alloy")
        b = self.buffer(cloud=True)
        self.assertTrue(b["safe"], b)
        self.assertEqual(b["headline"], "Morrow · 1 of 1 sessions delivered")
        receipt = self.app.status()["receipt"]
        self.assertEqual((receipt["character"], receipt["rows"], receipt["stage"]), ("Morrow", 22, "Delivered"))

        # A partly accepted batch blocks the verdict until someone reviews it.
        key = next(self.folder.glob("*.jsonl")).stem
        db.execute("INSERT INTO partial VALUES (?,?,?,?,?,?,?,?)", (key, "logs", 0, 1, 22, "too old", "{}", 0))
        db.commit()
        b = self.buffer(cloud=True)
        self.assertFalse(b["safe"])
        self.assertIn("only partly accepted", b["headline"])
        self.app.action("/review-partial", {"session": key})
        self.assertTrue(self.buffer(cloud=True)["safe"])

        # A save that can no longer be read replaces the earlier verdict.
        self.save.write_text('AlloyRouteRecording = "v2|unfinished')
        watch(self.client, self.folder, {})
        b = self.buffer(cloud=True)
        self.assertFalse(b["safe"])
        self.assertTrue(b["headline"].startswith("Keep this save"))
        self.assertIsNone(b["code"])

    def test_conflict_blocks_and_other_sessions_still_publish(self):
        exported, = self.folder.glob("*.jsonl")
        original = exported.read_bytes()
        self.save.write_bytes(self.save.read_bytes().replace(b"3012|7120", b"3013|7120"))
        notice = watch(self.client, self.folder, {})
        self.assertIn("Conflicting contents", notice)
        self.assertEqual(exported.read_bytes(), original)
        b = self.buffer(cloud=False)
        self.assertFalse(b["safe"])
        self.assertIn("conflicts with an earlier export", b["headline"])

    def test_cleared_save_reports_an_empty_buffer(self):
        self.save.write_text("AlloyRouteAutoRecord = true\n")
        watch(self.client, self.folder, {})
        b = self.buffer(cloud=True)
        self.assertEqual((b["rows"], b["bytes"], b["sessions"], b["safe"]), (0, 0, 0, False))
        self.assertIn("empty", b["verdict"])


class CloudSettings(Workspace):
    def setUp(self):
        super().setUp()
        env = self.tmp / "cloud.env"
        env.write_text("# comment\nexport ALLOYROUTE_OTLP_ENDPOINT='https://otlp.example.test/otlp'\n"
                       'ALLOYROUTE_OTLP_USER="123"\nALLOYROUTE_OTLP_TOKEN=glc_abc\nOTHER = kept \n')
        patcher = patch.object(settings, "ENV", env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_env_file_accepts_quotes_and_export(self):
        self.assertEqual(settings.read_env(), {"ALLOYROUTE_OTLP_ENDPOINT": "https://otlp.example.test/otlp",
                                               "ALLOYROUTE_OTLP_USER": "123", "ALLOYROUTE_OTLP_TOKEN": "glc_abc",
                                               "OTHER": "kept"})
        settings.configure_cloud({"stack_url": "https://stack.example.test", "otlp_url": "https://otlp.example.test/otlp",
                                  "otlp_user": "123"})
        text = settings.ENV.read_text()
        self.assertEqual(text.count("ALLOYROUTE_OTLP_ENDPOINT"), 1)
        self.assertIn("OTHER = kept", text)

    def test_connection_check_reports_each_signal(self):
        seen = []

        class Reply:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def opener(request, timeout):
            seen.append((request.full_url, request.get_header("Authorization"), request.get_header("User-agent")))
            if request.full_url.endswith("/-/ready"):
                raise URLError(ConnectionRefusedError())
            if request.full_url.endswith("/traces"):
                raise http_error(403)
            if request.full_url.endswith("/metrics"):
                raise http_error(400)
            return Reply()

        result = settings.test_cloud(None, opener)
        self.assertFalse(result["ok"])
        self.assertEqual([(r["step"], r["ok"]) for r in result["steps"]],
                         [("Local Alloy", False), ("Cloud endpoint", True), ("Logs authorization", True),
                          ("Metrics authorization", True), ("Traces authorization", False)])
        self.assertIn("traces:write", result["steps"][-1]["detail"])
        self.assertEqual(seen[1], ("https://otlp.example.test/otlp/v1/logs", "Basic MTIzOmdsY19hYmM=",
                                   settings.TEST_AGENT))
        # Unsaved form values are tested as entered. The saved token never goes to a new destination.
        seen.clear()
        settings.test_cloud({"otlp_url": "https://new.example.test/otlp", "otlp_user": "9", "otlp_token": "glc_new"},
                            opener)
        self.assertTrue(seen[1][0].startswith("https://new.example.test/otlp/"))
        with self.assertRaises(ValueError):
            settings.test_cloud({"otlp_url": "https://new.example.test/otlp", "otlp_user": "9"}, opener)
        with patch.object(settings, "read_env", return_value={}):
            with self.assertRaises(ValueError):
                settings.test_cloud(None, opener)
        failing = settings.test_cloud(None, lambda *a, **k: (_ for _ in ()).throw(URLError("no route")))
        self.assertEqual(failing["steps"][-1], {"step": "Cloud endpoint", "ok": False, "detail": "Unreachable: no route."})
        self.assertFalse(failing["ok"])


class Dashboards(TestCase):
    def test_panels_layout_datasources_and_links(self):
        uids = {}
        for path in sorted(DASHBOARDS.glob("*-dashboard.json")):
            data = json.loads(path.read_text())
            uids[path.name] = data["metadata"]["name"]
            spec = data["spec"]
            variables = {v["name"] for v in spec["templating"]["list"]}
            ids, cells = set(), {}
            for panel in spec["panels"]:
                self.assertNotIn(panel["id"], ids, path.name)
                ids.add(panel["id"])
                pos = panel["gridPos"]
                for x in range(pos["x"], pos["x"] + pos["w"]):
                    for y in range(pos["y"], pos["y"] + pos["h"]):
                        self.assertNotIn((x, y), cells, f'{path.name}: {panel["title"]} overlaps {cells.get((x, y))}')
                        cells[x, y] = panel["title"]
                for target in panel.get("targets", []):
                    uid = target.get("datasource", panel.get("datasource", {})).get("uid", "")
                    self.assertTrue(uid.startswith("${") and uid[2:-1] in variables, f'{panel["title"]}: {uid}')
                    query = target.get("expr") or target.get("query") or ""
                    for pair in ("()", "{}", "[]"):
                        self.assertEqual(query.count(pair[0]), query.count(pair[1]), f'{panel["title"]}: {query}')
            self.assertTrue(spec.get("links"), path.name)
        for path, uid in uids.items():
            other = {u for p, u in uids.items() if p != path}
            spec = json.loads((DASHBOARDS / path).read_text())["spec"]
            self.assertEqual({link["url"] for link in spec["links"]}, {"/d/" + u for u in other})
            self.assertTrue(all(link["keepTime"] and link["includeVars"] for link in spec["links"]))
