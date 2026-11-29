"""Preview and import sessions from saves archived on this computer."""
import re
from pathlib import Path

from journal import note_read
from read_recording import RecordingError, read_bytes, session_files, write_sessions
from watch_recordings import HISTORY

REJECTED = ".rejected-saves"
ARCHIVE_ID = re.compile(r"(?:\.save-history/[^/\\]+/[^/\\]+/[^/\\]+|\.rejected-saves)/[0-9A-Za-z-]+\.lua")


def archives(folder):
    """Healthy save history and rejected or repaired saves, newest first."""
    found = []
    for path in (folder / HISTORY).glob("*/*/*/*.lua"):
        account, realm, character = path.parent.parts[-3:]
        found.append({"id": path.relative_to(folder).as_posix(), "source": "Healthy save", "account": account,
                      "realm": realm, "character": character, "archived_at": path.stat().st_mtime,
                      "bytes": path.stat().st_size})
    for path in (folder / REJECTED).glob("*.lua"):
        report = next(path.parent.glob(path.stem + ".*.txt"), None)
        try:
            reason = report.read_text(errors="replace")[:300] if report else ""
        except OSError:
            reason = ""
        found.append({"id": path.relative_to(folder).as_posix(), "source": "Rejected or repaired save",
                      "archived_at": path.stat().st_mtime, "bytes": path.stat().st_size, "reason": reason})
    return sorted(found, key=lambda a: a["archived_at"], reverse=True)


def resolve(folder, archive):
    if not isinstance(archive, str) or not ARCHIVE_ID.fullmatch(archive):
        raise ValueError("Choose an archived save from the list.")
    path = (folder / archive).resolve()
    if folder.resolve() not in path.parents or not path.is_file():
        raise ValueError("That archived save is no longer available.")
    return path


def parse(path):
    recovery, damaged = [], []
    try:
        sessions, events = read_bytes(path.read_bytes(), allow_empty=True, recovery=recovery, damaged=damaged)
    except RecordingError as exc:
        raise ValueError(f"No session in this archive can be verified: {exc}") from exc
    return sessions, events, recovery, damaged


def preview(folder, archive, delivered):
    """Classify each session: new, already exported (delivered or pending), or conflicting."""
    sessions, events, recovery, damaged = parse(resolve(folder, archive))
    result = {"sessions": len(sessions), "new": 0, "delivered": 0, "pending": 0, "conflicts": 0,
              "damaged": len(damaged), "notes": recovery + [d["reason"] for d in damaged], "characters": []}
    for session, key, body in session_files(sessions, events):
        dest = folder / (key + ".jsonl")
        if session["character"] not in result["characters"]:
            result["characters"].append(session["character"])
        if not dest.exists():
            result["new"] += 1
        elif dest.read_bytes() != body:
            result["conflicts"] += 1
        elif delivered(key):
            result["delivered"] += 1
        else:
            result["pending"] += 1
    return result


def recover(folder, archive):
    """Publish only sessions that are not exported yet. Running it again recovers nothing."""
    sessions, events, _, _ = parse(resolve(folder, archive))
    conflicts = []
    published = write_sessions(folder, sessions, events, conflicts)
    note_read(folder, sessions, events, published, "real", latest=False)
    return {"recovered": len(published), "conflicts": len(conflicts)}
