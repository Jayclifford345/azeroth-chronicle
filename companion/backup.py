#!/usr/bin/env python3
"""Back up or restore a journal: session exports, archived saves and both receipt databases.

    python3 companion/backup.py create --export-dir EXPORTS --to BACKUP
    python3 companion/backup.py restore --from BACKUP --export-dir NEW_EXPORTS

Restoring the session files without their delivery receipts would make delivered sessions
look new. This copies them together. SQLite databases are copied with SQLite's online
backup, so a running companion or exporter leaves a consistent snapshot. Standard library only.
"""
import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

DATABASES = (".journal.sqlite", ".delivery/delivery.sqlite")
FILES = ("*.jsonl", "simulated/*.jsonl", ".save-history/*/*/*/*.lua", ".rejected-saves/*", ".companion.json",
         ".journey/replay.json")
MANIFEST = "manifest.json"


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def private_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)


def copy_database(source, dest):
    private_dir(dest.parent)
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=10)) as src, \
            closing(sqlite3.connect(dest)) as out:
        src.backup(out)
    os.chmod(dest, 0o600)


def create(exports, target):
    exports, target = exports.resolve(), target.resolve()
    if target.exists() and any(target.iterdir()):
        raise SystemExit(f"{target} is not empty. Choose a new folder for the backup.")
    if exports in target.parents or target == exports:
        raise SystemExit("Choose a backup folder outside the export directory.")
    private_dir(target)
    entries = {}
    for name in DATABASES:
        source = exports / name
        if source.is_file():
            copy_database(source, target / name)
            entries[name] = digest(target / name)
    for pattern in FILES:
        for source in sorted(exports.glob(pattern)):
            if not source.is_file():
                continue
            name = source.relative_to(exports).as_posix()
            dest = target / name
            private_dir(dest.parent)
            shutil.copy2(source, dest)
            os.chmod(dest, 0o600)
            entries[name] = digest(dest)
    manifest = {"created": time.time(), "source": str(exports), "files": entries}
    (target / MANIFEST).write_text(json.dumps(manifest, indent=1, sort_keys=True))
    os.chmod(target / MANIFEST, 0o600)
    return manifest


def restore(source, exports):
    source, exports = source.resolve(), exports.resolve()
    try:
        manifest = json.loads((source / MANIFEST).read_text())
    except (OSError, ValueError) as exc:
        raise SystemExit(f"{source} has no readable backup manifest: {exc}")
    if exports.exists() and any(exports.iterdir()):
        raise SystemExit(f"{exports} is not empty. Restore into a new export directory, then point the companion at it.")
    for name, expected in manifest["files"].items():
        path = (source / name).resolve()
        if source not in path.parents or not path.is_file() or digest(path) != expected:
            raise SystemExit(f"Backup file {name} is missing or changed. Nothing was restored.")
    private_dir(exports)
    for name in manifest["files"]:
        dest = exports / name
        private_dir(dest.parent)
        shutil.copy2(source / name, dest)
        os.chmod(dest, 0o600)
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("create", help="copy exports, archives and receipts into a new folder")
    make.add_argument("--export-dir", type=Path, required=True)
    make.add_argument("--to", type=Path, required=True)
    back = commands.add_parser("restore", help="restore a backup into a new, empty export directory")
    back.add_argument("--from", dest="source", type=Path, required=True)
    back.add_argument("--export-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "create":
        manifest = create(args.export_dir, args.to)
        print(f"Backed up {len(manifest['files'])} files to {args.to}.")
    else:
        manifest = restore(args.source, args.export_dir)
        print(f"Restored {len(manifest['files'])} files into {args.export_dir}. "
              "Start the companion and collector with this export directory.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
