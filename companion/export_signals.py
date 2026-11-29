"""Send OTLP logs, metrics and session traces from completed Azeroth Chronicle JSONL files."""
import hashlib
import json
import logging
import re
from pathlib import Path
import sqlite3
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from read_recording import session_key

SERVICE = "wow-alloyroute"
GAUGES = {
    "level": "level", "xp": "xp", "xp_max": "xp_max", "health": "health", "health_max": "health_max",
    "power": "power", "power_max": "power_max", "money_copper": "money_copper", "armor": "armor",
    "x": "map_x_percent", "y": "map_y_percent",
}
SPAN_EVENTS = {"pet_snapshot": "pet.snapshot", "snapshot": "map.position", "armor": "character.armor", "gear_start": "equipment.start",
               "gear_swap": "equipment.change", "level_up": "character.level_up", "zone_change": "zone.change",
               "interaction": "npc.interaction", "quest_accepted": "quest.accepted", "quest_turned_in": "quest.turned_in"}
IDENTITY = {"session_id", "player_guid", "region", "realm", "character", "type", "time", "ts", "ts_ns", "seq"}


def attributes(values):
    result = []
    for key, value in values.items():
        data = {"intValue": str(value)} if isinstance(value, int) else {"stringValue": str(value)}
        result.append({"key": key, "value": data})
    return result


def envelope(kind, data, header):
    attrs = {"service.name": SERVICE, **{"wow." + k: header[k] for k in ("region", "realm", "character")}}
    return {"resource" + kind: [{"resource": {"attributes": attributes(attrs)},
            "scope" + kind: [{"scope": {"name": SERVICE}, kind.lower(): data}]}]}


def session_summary(header, rows):
    armor = []
    counts = {"gear_swaps": 0, "quest_accepts": 0, "quest_turn_ins": 0, "npc_interactions": 0, "positions": 0}
    count_types = {"gear_swap": "gear_swaps", "quest_accepted": "quest_accepts", "quest_turned_in": "quest_turn_ins", "interaction": "npc_interactions"}
    combat_start = None
    combat_seconds = combat_entries = 0
    combat_observed = False
    damage = {}
    zone = level = first_money = last_money = previous_xp = None
    xp_gain, xp_valid, xp_observations = 0, True, 0
    for row in rows:
        if "zone" in row:
            zone = row["zone"]
        kind = row["type"]
        if kind == "player_activity" and row["activity"] != "post_hearth_position":
            key = row["activity"] + "_events"
            counts[key] = counts.get(key, 0) + 1
        if kind == "combat_damage":
            for field in ("damage_dealt", "damage_taken"):
                if field in row:
                    damage[field] = damage.get(field, 0) + row[field]
        if kind in count_types:
            counts[count_types[kind]] += 1
        if kind == "combat":
            combat_observed = True
            if row["state"] in ("already_active", "entered") and combat_start is None:
                combat_start = row["ts"]
                combat_entries += int(row["state"] == "entered")
            elif row["state"] == "left" and combat_start is not None:
                combat_seconds += row["ts"] - combat_start
                combat_start = None
        if kind == "armor":
            armor.append(row["armor"])
        if kind == "snapshot":
            level = row.get("level", level)
            if "money_copper" in row:
                last_money = row["money_copper"]
                if first_money is None:
                    first_money = last_money
            if {"xp", "level"} <= row.keys():
                xp_observations += 1
                if previous_xp:
                    jump = row["level"] - previous_xp["level"]
                    delta = row["xp"] - previous_xp["xp"]
                    if jump == 1 and previous_xp.get("xp_max", 0) > 0:
                        delta += previous_xp["xp_max"]
                    elif jump != 0:
                        xp_valid = False
                    xp_gain += delta
                    xp_valid &= delta >= 0
                previous_xp = row
            counts["positions"] += int("x" in row and "y" in row)
    stats = dict(counts, duration_seconds=header["duration_seconds"])
    stats.update(damage)
    if armor:
        stats.update(armor_start=armor[0], armor_final=armor[-1], armor_min=min(armor), armor_max=max(armor))
    if combat_observed:
        if combat_start is not None:
            combat_seconds += header["ts"] + header["duration_seconds"] - combat_start
        stats.update(combat_entries=combat_entries, combat_seconds=combat_seconds)
    if level is not None:
        stats["level"] = level
    if zone:
        stats["zone"] = zone
    if first_money is not None and sum("money_copper" in r for r in rows) >= 2:
        stats["net_copper"] = last_money - first_money
    if xp_valid and xp_observations >= 2:
        stats["xp_gain"] = xp_gain
        if header["duration_seconds"]:
            stats["xp_per_hour"] = xp_gain * 3600 / header["duration_seconds"]
    return stats


def metrics(header, rows, timestamp):
    labels = attributes({k: header[k] for k in ("region", "realm", "character")})
    stats = session_summary(header, rows)
    latest = next((r for r in reversed(rows) if r["type"] == "snapshot"), {})
    measures = []
    def gauge(name, value, tags=labels):
        point = {"attributes": tags, "timeUnixNano": str(timestamp)}
        if isinstance(value, float):
            point["asDouble"] = value
        else:
            point["asInt"] = str(value)
        measures.append({"name": "wow_addon_" + name, "gauge": {"dataPoints": [point]}})
    for k in GAUGES:
        if k in latest:
            tags = labels
            if k in ("power", "power_max") and "power_type" in latest:
                tags = labels + attributes({"power_type": latest["power_type"]})
            gauge("checkpoint_" + GAUGES[k], latest[k] / 100 if k in ("x", "y") else latest[k], tags)
    pet = next((r for r in reversed(rows) if r["type"] == "pet_snapshot"), None)
    if pet:
        gauge("checkpoint_pet_present", int(pet["state"] != "absent"))
        for field in ("pet_health", "pet_health_max", "pet_level", "pet_power", "pet_power_max", "pet_armor"):
            if field in pet:
                gauge("checkpoint_" + field, pet[field])
    if "armor_final" in stats:
        gauge("checkpoint_armor", stats["armor_final"])
    for name, value in stats.items():
        if name not in ("zone", "level", "armor_final"):
            gauge("session_" + name, value)
    gauge("session_started_timestamp_seconds", header["ts"])
    gauge("session_ended_timestamp_seconds", header["ts"] + header["duration_seconds"])
    yield envelope("Metrics", measures, header)


SUMMARY_SIGNAL = "session_summary_logs"
SUMMARY_FIELDS = ("xp_gain", "xp_per_hour", "net_copper", "combat_seconds", "combat_entries", "damage_dealt",
                  "damage_taken", "gear_swaps", "quest_accepts", "quest_turn_ins", "level", "duration_seconds")


def summary_log(header, rows):
    """One log record at the session's gameplay end, so per-session progression plots at play time."""
    stats = session_summary(header, rows)
    ended = header["ts"] + header["duration_seconds"]
    body = {"type": "session_summary", "time": header["ended"], "ts": ended,
            **{k: header[k] for k in ("session_id", "region", "realm", "character", "player_guid")},
            **{k: stats[k] for k in SUMMARY_FIELDS if k in stats}}
    if "end_reason" in header:
        body["end_reason"] = header["end_reason"]
    tags = {k: header[k] for k in ("region", "realm", "character")}
    tags.update(type="session_summary", session_id=header["session_id"], source="alloyroute-v2")
    record = {"timeUnixNano": str(ended * 10**9 + MAX_SEQ_OFFSET), "attributes": attributes(tags),
              "body": {"stringValue": json.dumps(body, ensure_ascii=False)}}
    return {"resourceLogs": [{"resource": {"attributes": attributes({"service.name": SERVICE})},
            "scopeLogs": [{"scope": {"name": SERVICE}, "logRecords": [record]}]}]}


MAX_SEQ_OFFSET = 4097  # after every recorded row in the session's final second


GROWTH_SIGNAL = "progression_metrics"
GROWTH_NAMES = {"wow_addon_session_" + k for k in ("xp_gain", "xp_per_hour", "net_copper")}
TRACE_SIGNAL = "activity_traces_v2"


def activity_trace_id(key):
    # A different trace ID keeps old, immutable Tempo traces and links valid.
    return hashlib.sha256(("activities-v2/" + key).encode()).hexdigest()[:32]


def trace_event(row):
    name = SPAN_EVENTS.get(row["type"], row["type"])
    if row["type"] == "player_activity":
        name = "activity." + row["activity"]
    elif row["type"] == "combat":
        name = "combat." + row["state"]
    elif row["type"] == "snapshot" and not {"x", "y"} <= row.keys():
        name = "character.snapshot"
    fields = {"wow." + k: v for k, v in row.items() if k not in IDENTITY}
    if row["type"] == "money_change":
        fields["wow.seq"] = row["seq"]  # expense_confirmed refers back to this debit
    return {"name": name, "timeUnixNano": row["ts_ns"], "attributes": attributes(fields)}


def traces(header, rows):
    trace_id = activity_trace_id(session_key(header))
    start = int(header["ts_ns"])
    end = max((header["ts"] + header["duration_seconds"]) * 10**9, int(rows[-1]["ts_ns"]) if rows else start)
    spans = []

    def span(name, key, begin, finish, parent=None, **tags):
        ident = hashlib.sha256((trace_id + "/" + key).encode()).hexdigest()[:16]
        item = {"name": name, "kind": 1, "traceId": trace_id, "spanId": ident,
                "startTimeUnixNano": str(begin), "endTimeUnixNano": str(finish),
                "attributes": attributes({"wow." + k: v for k, v in tags.items()})}
        if parent:
            item["parentSpanId"] = parent["spanId"]
        spans.append(item)
        return item

    root = span("wow.session", "session", start, end, session_id=header["session_id"],
                recorded_rows=len(rows), trace_schema=2)
    visit = fight = fight_visit = location = None
    quests = {}
    fights = {}
    recovery = None
    for row in rows:
        stamp, seq, kind = int(row["ts_ns"]), str(row["seq"]), row["type"]
        if "zone" in row or "map_id" in row:
            here = (row.get("map_id"), row.get("zone"))
            if here != location:
                if visit:
                    visit["endTimeUnixNano"] = str(stamp)
                location = here
                place = row.get("zone") or f'Map {row["map_id"]}'
                tags = {k: row[k] for k in ("map_id", "zone") if k in row}
                begin = start if visit is None and row["ts"] == header["ts"] else stamp
                visit = span("Visit · " + place, "visit/" + seq, begin, end, root, activity="zone_visit", **tags)
        owner = visit or root
        if kind == "combat":
            state = row["state"]
            if state in ("entered", "already_active") and fight is None:
                begin = start if state == "already_active" else stamp
                fight = span("Combat", "combat/" + seq, begin, end, root, activity="combat", entry=state)
                fights[row["seq"]] = fight
                fight_visit = visit
            if fight:
                owner = fight
                if state == "left":
                    fight["endTimeUnixNano"] = str(stamp)
                    if fight_visit is visit and visit and int(fight["startTimeUnixNano"]) >= int(visit["startTimeUnixNano"]):
                        fight["parentSpanId"] = visit["spanId"]
                    fight = None
        elif kind in ("combat_vitals", "combat_damage"):
            owner = fights.get(row["fight_seq"], owner)
        elif kind == "life":
            if row.get("state") == "dead" and recovery is None:
                recovery = span("Recovery", "recovery/" + seq, stamp, end, root, activity="recovery",
                                entry=row.get("observation", "change"))
            if recovery:
                owner = recovery
                if row.get("state") == "alive":
                    recovery["endTimeUnixNano"] = str(stamp)
                    recovery = None
        elif kind == "quest_objective" and "quest_id" in row:
            qid = row["quest_id"]
            if qid not in quests:
                quests[qid] = span(f"Quest · #{qid}", "quest/" + seq, stamp, end, root,
                                   activity="quest", quest_id=qid, quest_start="first_observed_objective")
            owner = quests[qid]
        elif kind in ("quest_accepted", "quest_turned_in") and "quest_id" in row:
            qid = row["quest_id"]
            if kind == "quest_accepted":
                # A fresh acceptance also bounds an earlier unpaired observation.
                previous = quests.pop(qid, None)
                if previous:
                    previous["endTimeUnixNano"] = str(stamp)
                    previous["attributes"] += attributes({"wow.quest_end": "accepted_again"})
                label = row.get("quest_title") or f"#{qid}"
                quests[qid] = span("Quest · " + label, "quest/" + seq, stamp, end, root, activity="quest", quest_id=qid)
                owner = quests[qid]
            elif qid in quests:
                owner = quests.pop(qid)
                owner["endTimeUnixNano"] = str(stamp)
                owner["attributes"] += attributes({"wow.quest_end": "turned_in"})
        event = trace_event(row)
        if kind == "combat_damage" and int(event["timeUnixNano"]) > int(owner["endTimeUnixNano"]):
            event["attributes"] += attributes({"wow.observed_ts": row["ts"]})
            event["timeUnixNano"] = owner["endTimeUnixNano"]
        owner.setdefault("events", []).append(event)

    if recovery:
        recovery["attributes"] += attributes({"wow.recovery_end": "session_end"})
    for quest in quests.values():
        quest["attributes"] += attributes({"wow.quest_end": "session_end"})
    if fight:
        fight["attributes"] += attributes({"wow.combat_end": "session_end"})
        if fight_visit is visit and visit and int(fight["startTimeUnixNano"]) >= int(visit["startTimeUnixNano"]):
            fight["parentSpanId"] = visit["spanId"]

    # Long visits may have hundreds of samples. Keep them under their location
    # and bound events per span for backends that cap the stored event count.
    for parent in list(spans):
        events = parent.get("events", [])
        if len(events) <= 64:
            continue
        del parent["events"]
        for offset in range(0, len(events), 64):
            chunk = events[offset:offset + 64]
            piece = span("Observations", f'{parent["spanId"]}/{offset}', chunk[0]["timeUnixNano"],
                         chunk[-1]["timeUnixNano"], parent, activity="observations")
            piece["events"] = chunk
    for offset in range(0, len(spans), 8):
        yield envelope("Spans", spans[offset:offset + 8], header)


class Rejected(ValueError):
    """The collector or Cloud refused data. Resending the same batch will not help."""


# Transient failures back off from 10 s to 15 min. A refusal waits six hours, or
# until the companion asks for a retry after the Cloud settings change.
RETRY_BASE, RETRY_MAX, ATTENTION_DELAY = 10, 900, 6 * 3600
RETRY_NOW = "retry-now"


def post(endpoint, signal, payload):
    """Send one OTLP batch. Returns (rejected, reason) when the collector accepted only part of it."""
    request = Request(endpoint.rstrip("/") + "/v1/" + signal, data=json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json", "Accept": "application/json"})
    with urlopen(request, timeout=45) as reply:
        status = json.loads(reply.read() or b"{}").get("partialSuccess", {})
    rejected = sum(int(status.get(k, 0)) for k in ("rejectedDataPoints", "rejectedSpans", "rejectedLogRecords"))
    if rejected:
        return rejected, server_text(status.get("errorMessage", "")) or "No reason given."
    return None


def batch_size(payload):
    """Records in a batch: log records, spans or metric data points."""
    total = 0
    for kind, scope, items in (("resourceLogs", "scopeLogs", "logRecords"), ("resourceSpans", "scopeSpans", "spans"),
                               ("resourceMetrics", "scopeMetrics", "metrics")):
        for resource in payload.get(kind, []):
            for group in resource.get(scope, []):
                for item in group.get(items, []):
                    total += len(item["gauge"]["dataPoints"]) if items == "metrics" else 1
    return total


# A send that fails without a reply, or never records its result, might still have reached the
# collector. It is retried with the identical payload, so a duplicate has the same identity.
UNCERTAIN = (TimeoutError, ConnectionResetError, ConnectionAbortedError, BrokenPipeError)


def send(db, key, signal, batch, endpoint, route, payload):
    """Post a batch with a durable in-flight marker, then record partial acceptance if any."""
    body = json.dumps(payload, sort_keys=True).encode()
    digest = hashlib.sha256(body).hexdigest()
    with db:
        db.execute("INSERT OR REPLACE INTO inflight VALUES (?,?,?,?,?)", (key, signal, batch, digest, time.time()))
    try:
        partial = post(endpoint, route, payload)
    except BaseException as exc:
        reason = getattr(exc, "reason", exc)
        with db:
            if isinstance(exc, UNCERTAIN) or isinstance(reason, UNCERTAIN):
                adopt_inflight(db)
            else:
                db.execute("DELETE FROM inflight WHERE session=? AND signal=?", (key, signal))
        raise
    with db:
        if isinstance(partial, tuple):
            rejected, reason = partial
            db.execute("INSERT OR REPLACE INTO partial VALUES (?,?,?,?,?,?,?,?)",
                       (key, signal, batch, rejected, batch_size(payload), reason, body.decode(), time.time()))
            logging.warning("Collector accepted %d of %d records in %s batch %s for %s: %s",
                            batch_size(payload) - rejected, batch_size(payload), signal, batch, key, reason)
        db.execute("DELETE FROM inflight WHERE session=? AND signal=?", (key, signal))
        db.execute("UPDATE uncertain SET resolved_at=?, outcome=CASE WHEN digest=? THEN 'identical' ELSE 'changed' END "
                   "WHERE session=? AND signal=? AND batch=? AND resolved_at IS NULL",
                   (time.time(), digest, key, signal, batch))


def adopt_inflight(db):
    """Turn sends whose outcome is unknown into uncertain deliveries to reconcile on the next attempt."""
    db.execute("INSERT OR IGNORE INTO uncertain SELECT session, signal, batch, digest, at, NULL, NULL FROM inflight")
    db.execute("DELETE FROM inflight")


def retry_after(value):
    try:
        return max(0, min(int(value), ATTENTION_DELAY))
    except (TypeError, ValueError):
        return 0


SECRET_LIKE = re.compile(r"glc_[A-Za-z0-9+/=_-]+|(?:Basic|Bearer)\s+\S+|[A-Za-z0-9+/=_-]{32,}")


def server_text(text):
    """A short, single-line excerpt of a collector reply with anything token-like removed."""
    return SECRET_LIKE.sub("[redacted]", " ".join(str(text).split()))[:300]


UNREACHABLE = {"gaierror": "name lookup failed", "ConnectionRefusedError": "connection refused",
               "TimeoutError": "timed out", "timeout": "timed out", "ConnectionResetError": "connection reset"}


def describe(exc):
    """Return a short reason, whether resending can succeed, and any requested wait.

    Only collector replies and the exporter's own validation messages are kept.
    Local OS errors keep their type name, as their messages can include private paths.
    """
    if isinstance(exc, HTTPError):
        try:
            body = exc.read(4000).decode("utf-8", "replace")
        except (OSError, AttributeError):
            body = ""
        try:
            body = json.loads(body).get("message", body)
        except (ValueError, AttributeError):
            pass
        text = server_text(body)
        permanent = 400 <= exc.code < 500 and exc.code not in (408, 429)
        wait = retry_after(exc.headers.get("Retry-After") if exc.headers else None)
        return f"HTTP {exc.code}" + (f" · {text}" if text else ""), permanent, wait
    if isinstance(exc, URLError):
        kind = type(exc.reason).__name__
        return f"Collector unreachable ({UNREACHABLE.get(kind, kind)})", False, 0
    if isinstance(exc, OSError):
        return type(exc).__name__, False, 0
    # A malformed or inconsistent local export fails the same way on every pass.
    return f"{type(exc).__name__} · {server_text(exc)}", True, 0


def deliver_logs(db, path, header, endpoint, cursor):
    # JSONL files are immutable. The old file reader and this exporter both
    # checkpoint bytes so the first OTLP batch can start at the cutover offset.
    if cursor == 0:
        old = db.execute("SELECT bytes FROM tail WHERE session=?", (path.stem,)).fetchone()
        cursor = old[0] if old else 0
    size = path.stat().st_size
    if cursor < 0 or cursor > size:
        raise ValueError("Invalid log checkpoint")
    resource = attributes({"service.name": SERVICE})
    with path.open("rb") as stream:
        if cursor:
            stream.seek(cursor - 1)
            if stream.read(1) != b"\n":
                raise ValueError("Log checkpoint is not on a record boundary")
        while stream.tell() < size:
            records = []
            for _ in range(128):
                line = stream.readline()
                if not line:
                    break
                row = json.loads(line)
                tags = {k: header[k] for k in ("region", "realm", "character")}
                tags.update(type=row["type"], session_id=header["session_id"], source="alloyroute-v2")
                records.append({"timeUnixNano": str(row["ts_ns"]), "attributes": attributes(tags),
                                "body": {"stringValue": line.decode().rstrip("\r\n")}})
            send(db, path.stem, "logs", cursor, endpoint, "logs",
                 {"resourceLogs": [{"resource": {"attributes": resource},
                  "scopeLogs": [{"scope": {"name": SERVICE}, "logRecords": records}]}]})
            cursor = stream.tell()
            with db:
                db.execute("INSERT OR REPLACE INTO delivery VALUES (?, 'logs', ?)",
                           (path.stem, cursor if cursor < size else -1))


def deliver(db, path, signal, endpoint):
    with path.open(encoding="utf-8") as stream:
        header = json.loads(next(stream))
        rows = [json.loads(line) for line in stream]
    key = session_key(header)
    if header["type"] != "session" or len(rows) != header["rows"] or key != path.stem:
        raise ValueError("Invalid session export")
    checkpoint = db.execute("SELECT next_batch FROM delivery WHERE session=? AND signal=?", (key, signal)).fetchone()
    start = checkpoint[0] if checkpoint else 0
    if start == -1:
        return
    delivery_tables(db)
    if signal == "logs":
        deliver_logs(db, path, header, endpoint, start)
        return
    if signal == SUMMARY_SIGNAL:
        batches = [summary_log(header, rows)]
    elif signal in ("checkpoint_metrics", GROWTH_SIGNAL):
        with db:
            prior = db.execute("SELECT stamp FROM checkpoint WHERE session=?", (key,)).fetchone()
            now = time.time_ns() // 1_000_000 * 1_000_000
            unsure = db.execute("SELECT 1 FROM uncertain WHERE session=? AND signal=? AND resolved_at IS NULL",
                                (key, signal)).fetchone()
            # Refresh a pending checkpoint after an extended collector outage, unless an earlier
            # send may have arrived. Then the identical timestamp lets the backend see a duplicate.
            if prior is None or (now - prior[0] > 3600 * 10**9 and not unsure):
                previous = db.execute("SELECT MAX(stamp) FROM checkpoint").fetchone()[0] or 0
                stamp = max(now, previous + 1_000_000)
                db.execute("INSERT OR REPLACE INTO checkpoint VALUES (?,?)", (key, stamp))
            else:
                stamp = prior[0]
        batches = metrics(header, rows, stamp)
        if signal == GROWTH_SIGNAL:
            batch, = batches
            scope = batch["resourceMetrics"][0]["scopeMetrics"][0]
            scope["metrics"] = [m for m in scope["metrics"] if m["name"] in GROWTH_NAMES]
            batches = [batch] if scope["metrics"] else []
    else:
        batches = traces(header, rows)
    route = {TRACE_SIGNAL: "traces", SUMMARY_SIGNAL: "logs"}.get(signal, "metrics")
    for i, payload in enumerate(batches):
        if i < start:
            continue
        send(db, key, signal, i, endpoint, route, payload)
        with db:
            db.execute("INSERT OR REPLACE INTO delivery VALUES (?, ?, ?)", (key, signal, i + 1))
    with db:
        db.execute("INSERT OR REPLACE INTO delivery VALUES (?, ?, -1)", (key, signal))
        if signal == "checkpoint_metrics":
            db.execute("INSERT OR REPLACE INTO delivery VALUES (?, ?, -1)", (key, GROWTH_SIGNAL))


def delivery_tables(db):
    db.execute("CREATE TABLE IF NOT EXISTS attempt (session TEXT, signal TEXT, at REAL, ack REAL, error TEXT,"
               " PRIMARY KEY(session, signal))")
    columns = {row[1] for row in db.execute("PRAGMA table_info(attempt)")}
    for name, kind in (("failures", "INTEGER NOT NULL DEFAULT 0"), ("next_at", "REAL"),
                       ("permanent", "INTEGER NOT NULL DEFAULT 0")):
        if name not in columns:
            db.execute(f"ALTER TABLE attempt ADD COLUMN {name} {kind}")
    db.execute("CREATE TABLE IF NOT EXISTS tail (session TEXT PRIMARY KEY, bytes INTEGER)")
    db.execute("CREATE TABLE IF NOT EXISTS health (id INTEGER PRIMARY KEY, at REAL, ready INTEGER)")
    db.execute("CREATE TABLE IF NOT EXISTS inflight (session TEXT, signal TEXT, batch INTEGER, digest TEXT, at REAL,"
               " PRIMARY KEY(session, signal))")
    db.execute("CREATE TABLE IF NOT EXISTS uncertain (session TEXT, signal TEXT, batch INTEGER, digest TEXT,"
               " first_at REAL, resolved_at REAL, outcome TEXT, PRIMARY KEY(session, signal, batch))")
    db.execute("CREATE TABLE IF NOT EXISTS partial (session TEXT, signal TEXT, batch INTEGER, rejected INTEGER,"
               " total INTEGER, reason TEXT, payload TEXT, at REAL, PRIMARY KEY(session, signal, batch))")


def observe_collector(db, positions, endpoint, folder):
    try:
        with urlopen(endpoint, timeout=2) as response:
            ready = response.status == 200
    except OSError:
        ready = False
    try:
        data = positions.read_text()
    except OSError:
        data = ""
    # Alloy file tailer persists YAML complex keys with exact path, label set and byte offset.
    offsets = re.findall(r'^  \? path: /exports/([0-9a-f]{64})\.jsonl\n    labels: [^\n]+\n  : "(\d+)"$', data, re.M)
    with db:
        live = {p.stem for p in folder.glob("*.jsonl")}
        stale = [r for r in db.execute("SELECT session FROM tail") if r[0] not in live]
        db.executemany("DELETE FROM tail WHERE session=?", stale)
        db.executemany("INSERT INTO tail VALUES (?,?) ON CONFLICT(session) DO UPDATE SET bytes=max(tail.bytes,excluded.bytes)",
                       ((key, size) for key, size in offsets if key in live))
        db.execute("INSERT OR REPLACE INTO health VALUES (1,?,?)", (time.time(), ready))


def scan(db, folder, endpoint, retry_now=None):
    """Deliver what is due. Returns the keys that still have undelivered signals."""
    delivery_tables(db)
    if retry_now is not None and retry_now.exists():
        with db:
            db.execute("UPDATE attempt SET next_at=NULL")
        retry_now.unlink(missing_ok=True)
        logging.info("Retrying all waiting deliveries now")
    done = set(db.execute("SELECT session, signal FROM delivery WHERE next_batch=-1"))
    old_offsets = dict(db.execute("SELECT session, bytes FROM tail"))
    previous = {(key, signal): failures for key, signal, failures in
                db.execute("SELECT session, signal, failures FROM attempt WHERE error IS NOT NULL")}
    due_at = dict(((key, signal), at) for key, signal, at in
                  db.execute("SELECT session, signal, next_at FROM attempt WHERE next_at IS NOT NULL"))
    pending = []
    for path in folder.glob("*.jsonl"):
        signals = [s for s in ("checkpoint_metrics", TRACE_SIGNAL) if (path.stem, s) not in done]
        if (path.stem, "logs") not in done and old_offsets.get(path.stem, -1) != path.stat().st_size:
            signals.append("logs")
        if (path.stem, "checkpoint_metrics") in done and (path.stem, GROWTH_SIGNAL) not in done:
            signals.append(GROWTH_SIGNAL)
        if (path.stem, SUMMARY_SIGNAL) not in done:
            signals.append(SUMMARY_SIGNAL)
        if not signals:
            continue
        try:
            with path.open(encoding="utf-8") as stream:
                pending.append((json.loads(next(stream))["ts"], path, signals))
        except (OSError, ValueError, KeyError, StopIteration) as exc:
            logging.warning("Cannot read %s: %s", path.name, exc)
    waiting = set()
    for _, path, signals in sorted(pending):
        for signal in signals:
            started = time.time()
            if due_at.get((path.stem, signal), 0) > started:
                waiting.add(path.stem)
                continue
            try:
                deliver(db, path, signal, endpoint)
                with db:
                    db.execute("INSERT OR REPLACE INTO attempt (session, signal, at, ack, error, failures, next_at, permanent)"
                               " VALUES (?,?,?,?,NULL,0,NULL,0)", (path.stem, signal, started, time.time()))
                logging.info("Sent %s for %s", signal, path.name)
            except (OSError, ValueError, KeyError, StopIteration) as exc:
                reason, permanent, wait = describe(exc)
                if signal == SUMMARY_SIGNAL and permanent:
                    # Derived from the session file and optional. A stack that refuses it (for example
                    # because the session is older than it accepts) should not hold the session.
                    with db:
                        db.execute("INSERT OR REPLACE INTO delivery VALUES (?, ?, -1)", (path.stem, signal))
                        db.execute("INSERT OR REPLACE INTO attempt (session, signal, at, ack, error, failures, next_at,"
                                   " permanent) VALUES (?,?,?,NULL,?,1,NULL,2)", (path.stem, signal, started, reason))
                    continue
                waiting.add(path.stem)
                failures = previous.get((path.stem, signal), 0) + 1
                delay = ATTENTION_DELAY if permanent else min(RETRY_BASE * 2 ** min(failures - 1, 16), RETRY_MAX)
                with db:
                    db.execute("INSERT OR REPLACE INTO attempt (session, signal, at, ack, error, failures, next_at, permanent)"
                               " VALUES (?,?,?,?,?,?,?,?)",
                               (path.stem, signal, started, None, reason, failures, started + max(delay, wait), int(permanent)))
                logging.warning("%s %s for %s after %d attempts: %s", "Holding" if permanent else "Retrying",
                                signal, path.name, failures, reason)
    return waiting


COMPANION_SERVICE = "wow-alloyroute-companion"


def reviewed_partials(folder):
    """Partial deliveries a person has reviewed in the journal, read through the read-only export mount."""
    journal = folder / ".journal.sqlite"
    try:
        db = sqlite3.connect(journal.as_uri() + "?mode=ro", uri=True, timeout=1)
        try:
            return set(db.execute("SELECT session, signal, batch FROM partial_review"))
        finally:
            db.close()
    except sqlite3.Error:
        return set()


def companion_metrics(db, folder, waiting, now=None):
    """Bounded gauges about the exporter itself, so a Cloud alert can spot a stalled pipeline."""
    now = time.time() if now is None else now
    live = {p.stem: p for p in folder.glob("*.jsonl")}
    retrying = blocked = 0
    for key, permanent in db.execute("SELECT session, permanent FROM attempt WHERE error IS NOT NULL"
                                     " AND permanent < 2"):
        if key in live:
            blocked += bool(permanent)
            retrying += not permanent
    partial = len({key for key, signal, batch in db.execute("SELECT session, signal, batch FROM partial")
                   if (key, signal, batch) not in reviewed_partials(folder)})
    uncertain = db.execute("SELECT COUNT(*) FROM uncertain WHERE resolved_at IS NULL").fetchone()[0]
    exported = [live[k].stat().st_mtime for k in waiting if k in live]
    last_ack = db.execute("SELECT MAX(ack) FROM attempt").fetchone()[0]
    values = {"exported_sessions": len(live), "pending_sessions": len(exported),
              "retrying_deliveries": retrying, "blocked_deliveries": blocked,
              "oldest_pending_seconds": int(now - min(exported)) if exported else 0,
              "partial_sessions": partial, "uncertain_batches": uncertain}
    if last_ack:
        values["last_ack_timestamp_seconds"] = int(last_ack)
    stamp = str(int(now) * 10**9)
    measures = [{"name": "wow_companion_" + name, "gauge": {"dataPoints": [{"timeUnixNano": stamp, "asInt": str(value)}]}}
                for name, value in values.items()]
    # One series per signal family. Character names, sessions and errors stay out of labels.
    points = [{"timeUnixNano": stamp, "asInt": str(int(at)), "attributes": attributes({"signal": family})}
              for family, at in last_delivery(db).items()]
    if points:
        measures.append({"name": "wow_companion_last_delivery_timestamp_seconds", "gauge": {"dataPoints": points}})
    return {"resourceMetrics": [{"resource": {"attributes": attributes({"service.name": COMPANION_SERVICE})},
             "scopeMetrics": [{"scope": {"name": COMPANION_SERVICE}, "metrics": measures}]}]}


FAMILY = {"logs": "logs", "checkpoint_metrics": "metrics", GROWTH_SIGNAL: "metrics", TRACE_SIGNAL: "traces",
          SUMMARY_SIGNAL: "logs"}


def last_delivery(db):
    """Latest acknowledgement for logs, metrics and traces."""
    latest = {}
    for signal, ack in db.execute("SELECT signal, MAX(ack) FROM attempt WHERE ack IS NOT NULL GROUP BY signal"):
        family = FAMILY.get(signal)
        if family:
            latest[family] = max(latest.get(family, 0), ack)
    return latest


def report_health(db, folder, endpoint, waiting):
    try:
        post(endpoint, "metrics", companion_metrics(db, folder, waiting))
    except (OSError, ValueError) as exc:
        logging.debug("Companion health metrics not sent: %s", exc)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    db = sqlite3.connect("/state/delivery.sqlite")
    db.execute("CREATE TABLE IF NOT EXISTS delivery (session TEXT, signal TEXT, next_batch INTEGER,"
               " PRIMARY KEY(session, signal))")
    db.execute("CREATE TABLE IF NOT EXISTS checkpoint (session TEXT PRIMARY KEY, stamp INTEGER)")
    delivery_tables(db)
    with db:
        # Sends still marked in flight did not record a result before the exporter stopped.
        adopt_inflight(db)
    reported = 0
    heartbeat = Path("/tmp/heartbeat")
    while True:
        observe_collector(db, Path("/alloy-data/loki.source.file.recordings/positions.yml"), "http://alloy:12345/-/ready", Path("/exports"))
        waiting = scan(db, Path("/exports"), "http://alloy:4318", Path("/state") / RETRY_NOW)
        if time.time() - reported >= 60:
            report_health(db, Path("/exports"), "http://alloy:4318", waiting)
            reported = time.time()
        heartbeat.touch()
        time.sleep(10)
