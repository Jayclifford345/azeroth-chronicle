#!/usr/bin/env python3
"""Export completed per-character checkpoints from a WoW Forever installation."""
import argparse
import hashlib
import os
import sqlite3
import sys
import time
from pathlib import Path

from journal import note_read, note_rejected, note_save
from read_recording import publish_once, read_bytes, write_sessions

SAVE_GLOB = "WTF/Account/*/*/*/SavedVariables/AlloyRoute.lua"
HISTORY = ".save-history"
HISTORY_PER_SAVE = 20             # newest healthy copies kept for each character save
HISTORY_BYTES = 200 * 1024 * 1024  # all characters together; the newest copy of each save is always kept


def private_copy(dest, content):
    """Write content to dest once, atomically, readable only by this user."""
    if not dest.exists():
        publish_once(dest, content)


def backup_save(output, raw, reason):
    """Publish the exact bytes parsed. The exporter only watches top-level JSONL."""
    folder = output / ".rejected-saves"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    digest = hashlib.sha256(raw).hexdigest()
    message = reason.encode("utf-8", errors="replace")
    report = "." + hashlib.sha256(message).hexdigest()[:12] + ".txt"
    for suffix, content in ((".lua", raw), (report, message)):
        private_copy(folder / (digest + suffix), content)
    return folder / (digest + ".lua")


def history_folder(output, path):
    """One folder per character save: account, realm and character directory names."""
    account, realm, character = path.parents[3].name, path.parents[2].name, path.parents[1].name
    return output / HISTORY / account / realm / character


def archive_save(output, path, raw):
    """Keep the exact bytes of a healthy save. Identical copies are stored once and storage is capped."""
    folder = history_folder(output, path)
    output.mkdir(parents=True, exist_ok=True)
    for level in (output / HISTORY, folder.parent.parent, folder.parent, folder):
        level.mkdir(mode=0o700, exist_ok=True)
    digest = hashlib.sha256(raw).hexdigest()
    existing = next(folder.glob(f"*-{digest[:16]}.lua"), None)
    if existing:
        return existing
    now = time.time_ns()
    # Names sort by archive time, to the nanosecond, so pruning always keeps the newest copy.
    stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime(now // 10**9)) + f"{now % 10**9:09d}Z"
    dest = folder / f"{stamp}-{digest[:16]}.lua"
    private_copy(dest, raw)
    prune_history(output)
    return dest


def prune_history(output):
    root = output / HISTORY
    copies = {}
    for item in root.glob("*/*/*/*.lua"):
        copies.setdefault(item.parent, []).append(item)
    removable = []
    for folder, items in copies.items():
        items.sort(key=lambda p: p.name, reverse=True)  # names start with the UTC archive time
        for old in items[HISTORY_PER_SAVE:]:
            old.unlink(missing_ok=True)
        removable += items[1:HISTORY_PER_SAVE]
    total = sum(p.stat().st_size for items in copies.values() for p in items[:HISTORY_PER_SAVE] if p.exists())
    for old in sorted(removable, key=lambda p: p.name):
        if total <= HISTORY_BYTES:
            break
        total -= old.stat().st_size
        old.unlink(missing_ok=True)


def describe_client(root, found):
    """Explain an empty scan: a missing drive, the wrong folder, or simply no saves yet."""
    if not root.exists():
        volume = next((p for p in (root, *root.parents) if p.parent == Path("/Volumes")), None)
        if volume is not None and not volume.exists():
            return f"The drive {volume.name} is not connected. Reading resumes when it is mounted."
        return f"No WoW installation at {root}. Check the client folder in Settings."
    if not (root / "WTF").is_dir():
        return f"{root} has no WTF folder. Choose the _forever_ folder, or start WoW once so it creates one."
    if not found:
        return "No Azeroth Chronicle saves yet. Start recording in game, then Save & Reload."
    return ""


def scan(root, output, seen):
    errors = []
    paths = set(root.glob(SAVE_GLOB))
    backups = {p.with_name(p.name + ".bak") for p in paths} | set(root.glob(SAVE_GLOB + ".bak"))
    backups = {p for p in backups if p.exists()}
    status = describe_client(root, paths)
    if status:
        errors.append(status)
    order = sorted(paths, key=lambda p: p.stat().st_mtime_ns) + sorted(backups, key=lambda p: p.stat().st_mtime_ns)
    for path in order:
        primary = path.name == "AlloyRoute.lua"
        save = path if primary else path.with_name("AlloyRoute.lua")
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
            recovery, damaged, conflicts, usage = [], [], [], {}
            notice = ""
            try:
                sessions, events = read_bytes(raw, allow_empty=True, recovery=recovery, usage=usage, damaged=damaged)
                published = write_sessions(output, sessions, events, conflicts)
                archived = archive_save(output, save, raw)
                notes = list(recovery)
                notes += [f"Session {d['session_id'] or 'without a header'} (rows {d['first_row']}–{d['last_row']}) "
                          f"is damaged: {d['reason']}" for d in damaged]
                notes += [f"Conflicting contents for session {c['session_id']}. The existing export is kept."
                          for c in conflicts]
                backup = backup_save(output, raw, "\n".join(notes)) if notes else None
                if recovery:
                    notice = f"Recovered recording order. {recovery[-1]} Original saved to {backup}."
                if damaged:
                    notice += (f" Exported {len(sessions)} verifiable sessions. {len(damaged)} damaged session"
                               f"{'s are' if len(damaged) > 1 else ' is'} kept in {backup}.")
                if conflicts:
                    notice += f" {notes[-1]} Backup: {backup}."
                note_read(output, sessions, events, published, "real", save.parents[1].name, latest=primary)
                if primary:
                    state = "conflict" if conflicts else "damaged" if damaged else "ok"
                    note_save(output, path, usage.get("bytes", 0), sessions, status=state, code=usage.get("code"),
                              archived=archived, damaged=len(damaged), conflicts=len(conflicts),
                              backup=str(backup) if backup else None)
                elif published:
                    notice = (f"Recovered {len(published)} session{'s' if len(published) > 1 else ''} for "
                              f"{sessions[0]['character']} from WoW's backup save. " + notice).strip()
                notice = notice.strip()
            except (ValueError, OverflowError) as exc:
                backup = backup_save(output, raw, str(exc))
                if primary:
                    notice = f"Waiting for a complete character save. {exc} Backup: {backup}."
                    note_rejected(output, path, str(exc), str(backup))
                else:
                    # WoW's previous generation is a safety net. Its own problems are not the player's.
                    print(f"Could not read WoW's backup save {path.name}: {exc}", file=sys.stderr, flush=True)
            except (OSError, sqlite3.Error) as exc:
                backup = backup_save(output, raw, str(exc))
                errors.append(f"Could not publish this save. Retrying. Backup: {backup}.")
                continue
            else:
                if sessions and published and primary:
                    print(f"Exported {len(published)} new saved sessions for {sessions[0]['character']}.", flush=True)
            seen[path] = (signature, notice)
            if notice:
                errors.append(notice)
                print(notice, file=sys.stderr, flush=True)
        except OSError as exc:
            errors.append(f"Save or backup I/O failed. Retrying: {exc}")
    for missing in seen.keys() - paths - backups:
        del seen[missing]
    return " ".join(dict.fromkeys(errors))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client", type=Path, default=Path("/Volumes/T7/Blizzard/World of Warcraft/_forever_"))
    parser.add_argument("--export-dir", type=Path, default=Path(__file__).resolve().parents[1] / "exports")
    parser.add_argument("--port", type=int, default=8096, help="local companion UI port")
    parser.add_argument("--cloud-env", type=Path, help="private Cloud configuration used by this installation")
    args = parser.parse_args()
    if args.cloud_env:
        os.environ["AZEROTH_CHRONICLE_CLOUD_ENV"] = str(args.cloud_env.resolve())
    from control import Companion, serve
    serve(Companion(args.export_dir, args.client, scan), args.port)


if __name__ == "__main__":
    main()
