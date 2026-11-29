"""Local observations about save reads. Immutable session files remain the export queue."""
from contextlib import closing
import hashlib
import json
import sqlite3
import time
from pathlib import Path

from export_signals import session_summary
from read_recording import session_key


def connect(folder):
    db = sqlite3.connect(folder / ".journal.sqlite", timeout=5)
    db.execute("CREATE TABLE IF NOT EXISTS entry (key TEXT PRIMARY KEY, header TEXT, stats TEXT, origin TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS latest (id INTEGER PRIMARY KEY, report TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS character_name (character_key TEXT PRIMARY KEY, full_name TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS save_state (path TEXT PRIMARY KEY, character_key TEXT, bytes INTEGER,"
               " rows INTEGER, sessions TEXT, read_at REAL)")
    columns = {row[1] for row in db.execute("PRAGMA table_info(save_state)")}
    for name in ("status", "detail", "code", "archived", "backup"):
        if name not in columns:
            db.execute(f"ALTER TABLE save_state ADD COLUMN {name} TEXT")
    for name in ("damaged", "conflicts"):
        if name not in columns:
            db.execute(f"ALTER TABLE save_state ADD COLUMN {name} INTEGER NOT NULL DEFAULT 0")
    db.execute("CREATE TABLE IF NOT EXISTS partial_review (session TEXT, signal TEXT, batch INTEGER, at REAL,"
               " PRIMARY KEY(session, signal, batch))")
    db.execute("CREATE TABLE IF NOT EXISTS rejection (path TEXT, character_key TEXT, at REAL, reason TEXT, backup TEXT,"
               " PRIMARY KEY(path, backup))")
    return db


SIMULATED = "simulated"  # local-only queue; the exporter reads top-level files only


def character_key(header):
    return hashlib.sha256((header["region"] + "/" + header["player_guid"]).encode()).hexdigest()


def index(db, key, header, rows, origin):
    fields = ("ts", "ended", "duration_seconds", "character", "realm", "region", "rows", "session_id")
    summary = {k: header[k] for k in fields}
    if "end_reason" in header:
        summary["end_reason"] = header["end_reason"]
    summary["character_key"] = character_key(header)
    stats = session_summary(header, rows)
    for field in ("race", "class", "faction"):
        if field in header:
            stats[field] = header[field]
    for row in rows:
        if row["type"] == "pet_snapshot":
            stats["pet"] = {k: v for k, v in row.items() if k.startswith("pet_") or k == "state"}
        if row["type"] == "snapshot":
            for field in ("xp", "xp_max", "health", "health_max", "power", "power_max", "power_type", "money_copper"):
                if field in row:
                    stats[field] = row[field]
        if row["type"] == "combat_vitals" and row.get("npc_name"):
            stats["last_hostile_target"] = row["npc_name"]
        if row["type"] == "gear_swap":
            stats["last_swap"] = row["slot"] + " · " + row["item_name"]
        if row["type"] in ("quest_accepted", "quest_turned_in") and row.get("quest_title"):
            stats["last_quest"] = row["quest_title"]

    positions = [r for r in rows if {"map_id", "x", "y"} <= r.keys()]
    stats["map_id"] = positions[-1]["map_id"] if positions else None
    if positions:
        last_map = positions[-1]["map_id"]
        run = []
        for point in reversed(positions):
            if point["map_id"] != last_map:
                break
            run.append([point["x"], point["y"]])
        run.reverse()
        stats["map_points"] = run[::max(1, len(run)//100)] + [run[-1]]
        stats["map_zone"] = positions[-1].get("zone", f"Map {last_map}")
    db.execute("INSERT INTO entry VALUES (?,?,?,?) ON CONFLICT(key) DO UPDATE SET "
               "origin=COALESCE(entry.origin, excluded.origin), header=excluded.header, stats=excluded.stats",
               (key, json.dumps(summary), json.dumps(stats), origin))


def saved_name(character, directory):
    parts = character.split()
    if len(parts) == 2:
        first, surname = parts
    else:
        first, _, surname = (directory or "").partition("-")
        if first.casefold() != character.casefold():
            return None
    if not surname or not all(c.isalpha() or c in "-’'" for c in surname):
        return None
    return first + " " + surname


def note_read(folder, sessions, events, new, origin, directory=None, latest=True):
    """Index read sessions. Only a character's current save, not WoW's backup or an archive, is the latest read."""
    if not sessions:
        return
    last = max(sessions, key=lambda h: h["ts"])
    report = {k: last[k] for k in ("character", "region", "realm", "ended", "rows")}
    report.update(key=session_key(last), origin=origin, read_at=time.time(), new_sessions=len(new), known=len(sessions)-len(new),
                  new_rows=sum(h["rows"] for h in sessions if session_key(h) in new))
    with closing(connect(folder)) as db, db:
        offset = 0
        for header in sessions:
            key = session_key(header)
            name = saved_name(header["character"], directory)
            if name and origin == "real":
                db.execute("INSERT OR REPLACE INTO character_name VALUES (?,?)", (character_key(header), name))
            if not db.execute("SELECT 1 FROM entry WHERE key=? AND origin IS NOT NULL", (key,)).fetchone():
                index(db, key, header, events[offset:offset+header["rows"]], origin)
            offset += header["rows"]
        if latest:
            db.execute("INSERT OR REPLACE INTO latest VALUES (?,?)", (1 if origin == "real" else 2, json.dumps(report)))


SAVE_COLUMNS = ("path", "character_key", "bytes", "rows", "sessions", "read_at", "status", "detail", "code",
                "archived", "backup", "damaged", "conflicts")


def note_save(folder, path, size, sessions, status="ok", code=None, archived=None, damaged=0, conflicts=0,
              backup=None):
    """Record what a character's in-game buffer holds, so the journal can say when clearing is safe."""
    keys = [session_key(h) for h in sessions]
    owner = character_key(sessions[0]) if sessions else None
    values = (str(path), owner, size, sum(h["rows"] for h in sessions), json.dumps(keys), time.time(), status, None,
              code, str(archived) if archived else None, backup, damaged, conflicts)
    updates = ", ".join(f"{c}=excluded.{c}" for c in SAVE_COLUMNS[2:])
    with closing(connect(folder)) as db, db:
        db.execute(f"INSERT INTO save_state ({','.join(SAVE_COLUMNS)}) VALUES ({','.join('?' * len(SAVE_COLUMNS))}) "
                   f"ON CONFLICT(path) DO UPDATE SET character_key=COALESCE(excluded.character_key, "
                   f"save_state.character_key), {updates}", values)


def note_rejected(folder, path, reason, backup):
    """The current save could not be read. Its earlier contents no longer describe the in-game buffer."""
    with closing(connect(folder)) as db, db:
        owner = db.execute("SELECT character_key FROM save_state WHERE path=?", (str(path),)).fetchone()
        db.execute("INSERT INTO save_state (path, character_key, read_at, status, detail, code, backup, sessions) "
                   "VALUES (?,?,?,?,?,NULL,?,'[]') ON CONFLICT(path) DO UPDATE SET read_at=excluded.read_at, "
                   "status=excluded.status, detail=excluded.detail, code=NULL, backup=excluded.backup",
                   (str(path), owner[0] if owner else None, time.time(), "rejected", reason, backup))
        db.execute("INSERT OR IGNORE INTO rejection VALUES (?,?,?,?,?)",
                   (str(path), owner[0] if owner else None, time.time(), reason, backup))


def saved_buffer(folder, character):
    """The most recently read save for a character, or None."""
    with closing(connect(folder)) as db:
        row = db.execute(f"SELECT {','.join(SAVE_COLUMNS)} FROM save_state WHERE character_key=? "
                         "ORDER BY read_at DESC LIMIT 1", (character,)).fetchone()
    if not row:
        return None
    save = dict(zip(SAVE_COLUMNS, row))
    save["sessions"] = json.loads(save["sessions"] or "[]")
    save["status"] = save["status"] or "ok"
    return save


GAP_SECONDS = 120


def gaps(folder, entries, character):
    """Explain the time between consecutive sessions from the evidence available. Elapsed time alone is not loss."""
    with closing(connect(folder)) as db:
        rejections = list(db.execute("SELECT at, reason, backup FROM rejection WHERE character_key=?", (character,)))
    ordered = sorted(entries, key=lambda e: e["ts"])
    result = []
    for before, after in zip(ordered, ordered[1:]):
        ended = before["ts"] + before["duration_seconds"]
        if after["ts"] - ended < GAP_SECONDS:
            continue
        gap = {"from": ended, "to": after["ts"], "after": before["key"], "recoverable": None}
        reason = before.get("end_reason")
        found = [r for r in rejections if ended <= r[0] <= after["ts"] + 60]
        if found:
            gap["cause"] = "save_rejected"
            gap["evidence"] = f"A save was rejected: {found[0][1]} The original is kept locally."
            gap["recoverable"] = Path(found[0][2]).name if found[0][2] else None
        elif reason == "full":
            gap["cause"], gap["evidence"] = "buffer_full", "The in-game buffer filled, so recording stopped."
        elif reason == "stop":
            gap["cause"], gap["evidence"] = "stopped", "Recording was stopped with /chronicle stop."
        elif reason in ("save", "logout"):
            gap["cause"] = "not_playing"
            gap["evidence"] = "The earlier session ended with a reload or logout. The next one began when you returned."
        else:
            gap["cause"] = "unknown"
            gap["evidence"] = "Not recorded. The earlier session was saved by an addon before 2.8, so the reason is unknown."
        result.append(gap)
    return result


def history(folder, mode="real", selected=None):
    with closing(connect(folder)) as db, db:
        keys = {key for key, in db.execute("SELECT key FROM entry WHERE json_extract(header,'$.character_key') IS NOT NULL "
                                              "AND json_type(stats,'$.map_id') IS NOT NULL")}
        for path in [*folder.glob("*.jsonl"), *(folder / SIMULATED).glob("*.jsonl")]:
            if path.stem in keys:
                continue
            try:
                with path.open() as stream:
                    header = json.loads(next(stream))
                    origin = "simulated" if path.parent.name == SIMULATED else None
                    index(db, path.stem, header, [json.loads(line) for line in stream], origin)
                keys.add(path.stem)
            except (OSError, ValueError, KeyError, StopIteration):
                continue
        last = db.execute("SELECT report FROM latest WHERE id=?", (1 if mode == "real" else 2,)).fetchone()
        report = json.loads(last[0]) if last else None
        full_names = dict(db.execute("SELECT character_key,full_name FROM character_name"))
        characters = []
        for raw, origin in db.execute("SELECT header,origin FROM entry GROUP BY json_extract(header,'$.character_key') "
                                     "ORDER BY max(json_extract(header,'$.ts')) DESC"):
            h = json.loads(raw)
            characters.append({k: h[k] for k in ("character_key","character","realm","region")} | {"origin":origin, "full_name":full_names.get(h["character_key"])})
        if selected not in {c["character_key"] for c in characters}:
            selected = None
        if selected is None and report:
            ref = db.execute("SELECT json_extract(header,'$.character_key') FROM entry WHERE key=?", (report["key"],)).fetchone()
            selected = ref[0] if ref else None
        if not selected and characters:
            selected = characters[0]["character_key"]
        entries = [dict(json.loads(header), key=key, stats=json.loads(stats), origin=origin, full_name=full_names.get(selected))
                   for key, header, stats, origin in db.execute(
                       "SELECT key,header,stats,origin FROM entry WHERE json_extract(header,'$.character_key')=? "
                       "ORDER BY json_extract(header,'$.ts') DESC LIMIT 40", (selected,))]
    return entries, report, characters
