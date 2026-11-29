#!/usr/bin/env python3
"""Export completed per-character checkpoints from a WoW Forever installation."""
import argparse
import hashlib
import os
import sqlite3
import tempfile
import sys
from pathlib import Path

from journal import note_read, note_save
from read_recording import read_bytes, write_sessions


def backup_save(output, raw, reason):
    """Publish the exact bytes parsed. The exporter only watches top-level JSONL."""
    folder = output / ".rejected-saves"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    digest = hashlib.sha256(raw).hexdigest()
    message = reason.encode("utf-8", errors="replace")
    report = "." + hashlib.sha256(message).hexdigest()[:12] + ".txt"
    for suffix, content in ((".lua", raw), (report, message)):
        dest = folder / (digest + suffix)
        if dest.exists():
            continue
        with tempfile.NamedTemporaryFile(dir=folder) as tmp:
            tmp.write(content)
            tmp.flush()
            os.fsync(tmp.fileno())
            try:
                os.link(tmp.name, dest)
            except FileExistsError:
                pass
    return folder / (digest + ".lua")


def scan(root, output, seen):
    errors = []
    paths = set(root.glob("WTF/Account/*/*/*/SavedVariables/AlloyRoute.lua"))
    for path in sorted(paths, key=lambda p: p.stat().st_mtime_ns):
        try:
            with path.open("rb") as handle:
                stat = os.fstat(handle.fileno())
                signature = (stat.st_ino, stat.st_size, stat.st_mtime_ns)
                previous, notice = seen.get(path, (None, ""))
                if previous == signature:
                    if notice:
                        errors.append(notice)
                    continue
                raw = handle.read()
            recovery = []
            notice = ""
            try:
                usage = {}
                sessions, events = read_bytes(raw, allow_empty=True, recovery=recovery, usage=usage)
                if recovery:
                    backup = backup_save(output, raw, "\n".join(recovery))
                    notice = f"Recovered recording order. {recovery[-1]} Original saved to {backup}."
                published = write_sessions(output, sessions, events)
                note_read(output, sessions, events, published, "real", path.parents[1].name)
                note_save(output, path, usage.get("bytes", 0), sessions)
            except (ValueError, OverflowError) as exc:
                backup = backup_save(output, raw, str(exc))
                notice = f"Waiting for a complete character save. {exc} Backup: {backup}."
            except (OSError, sqlite3.Error) as exc:
                backup = backup_save(output, raw, str(exc))
                errors.append(f"Could not publish this save. Retrying. Backup: {backup}.")
                continue
            else:
                if sessions:
                    print(f"Exported {len(published)} new saved sessions for {sessions[0]['character']}.", flush=True)
            seen[path] = (signature, notice)
            if notice:
                errors.append(notice)
                print(notice, file=sys.stderr, flush=True)
        except OSError as exc:
            errors.append(f"Save or backup I/O failed. Retrying: {exc}")
    for missing in seen.keys() - paths:
        del seen[missing]
    return " ".join(dict.fromkeys(errors))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client", type=Path, default=Path("/Volumes/T7/Blizzard/World of Warcraft/_forever_"))
    parser.add_argument("--export-dir", type=Path, default=Path(__file__).resolve().parents[1] / "exports")
    parser.add_argument("--port", type=int, default=8096, help="local companion UI port")
    args = parser.parse_args()
    from control import Companion, serve
    serve(Companion(args.export_dir, args.client, scan), args.port)


if __name__ == "__main__":
    main()
