"""Save history, damaged sessions, recovery preview, gaps and drive status. No Lua needed."""
import shutil
from pathlib import Path
from unittest.mock import patch

from test_delivery import synthetic_session
from test_recording import FIXTURES, Workspace, read_recording
import backup
import journal
import recovery
import watch_recordings
from control import Companion
from watch_recordings import scan as watch


def save_text(recording):
    return f'\nAlloyRouteRecording = "{recording}"\n'


class Saves(Workspace):
    def setUp(self):
        super().setUp()
        self.client = self.tmp / "client"
        self.save = self.client / "WTF/Account/acct/Stonewake/Morrow/SavedVariables/AlloyRoute.lua"
        self.save.parent.mkdir(parents=True)
        self.folder = self.tmp / "exports"

    def test_damaged_middle_session_keeps_the_verifiable_ones(self):
        good = [synthetic_session(5, f"{i:012x}") for i in (1, 2, 3)]
        damaged = good[1].replace("|3|10|3|", "|3|ten|3|")
        recording = ";".join([good[0], damaged, good[2]])
        with self.assertRaises(read_recording.RecordingError):
            read_recording.decode(recording)  # the standalone reader stays strict
        self.save.write_text(save_text(recording))
        notice = watch(self.client, self.folder, {})
        self.assertIn("Exported 2 verifiable sessions. 1 damaged session is kept", notice)
        exported = {read_recording.json.loads(p.read_text().splitlines()[0])["session_id"]
                    for p in self.folder.glob("*.jsonl")}
        self.assertEqual(exported, {f"{1:012x}", f"{3:012x}"})
        backup_file, = (self.folder / ".rejected-saves").glob("*.lua")
        self.assertEqual(backup_file.read_bytes(), self.save.read_bytes())
        report, = (self.folder / ".rejected-saves").glob("*.txt")
        self.assertIn("rows 8–14", report.read_text())
        with patch("control.public_cloud", return_value={"otlp_token_set": False}):
            b = Companion(self.folder, self.client, watch).status()["buffer"]
        self.assertFalse(b["safe"])
        self.assertIn("1 damaged session is kept locally", b["headline"])

    def test_healthy_history_is_deduplicated_and_capped(self):
        with patch.object(watch_recordings, "HISTORY_PER_SAVE", 3):
            for rows in range(1, 6):
                self.save.write_text(save_text(synthetic_session(rows)))
                watch(self.client, self.folder, {})
                watch(self.client, self.folder, {})  # the same bytes are archived once
        copies = sorted((self.folder / ".save-history/acct/Stonewake/Morrow").glob("*.lua"))
        self.assertEqual(len(copies), 3)
        self.assertIn(self.save.read_bytes(), [c.read_bytes() for c in copies], "the newest save is always kept")

    def test_recovery_preview_and_repeat(self):
        shutil.copyfile(FIXTURES / "night_elf_druid.lua", self.save)
        watch(self.client, self.folder, {})
        archive, = [a for a in recovery.archives(self.folder) if a["source"] == "Healthy save"]
        for path in self.folder.glob("*.jsonl"):
            path.unlink()  # as if the exports were lost
        journal_db = self.folder / ".journal.sqlite"
        journal_db.unlink()
        preview = recovery.preview(self.folder, archive["id"], lambda key: False)
        self.assertEqual((preview["new"], preview["delivered"], preview["conflicts"]), (2, 0, 0))
        self.assertEqual(recovery.recover(self.folder, archive["id"]), {"recovered": 2, "conflicts": 0})
        again = recovery.preview(self.folder, archive["id"], lambda key: True)
        self.assertEqual((again["new"], again["delivered"]), (0, 2))
        self.assertEqual(recovery.recover(self.folder, archive["id"])["recovered"], 0)
        for bad in ("../outside.lua", ".save-history/../../x.lua", "/etc/passwd", None):
            with self.assertRaises(ValueError):
                recovery.preview(self.folder, bad, lambda key: False)

    def test_gaps_explain_the_evidence(self):
        a = synthetic_session(3, "00000000000a")
        b = synthetic_session(3, "00000000000b").replace("1790000", "1790100").replace("|save", "|stop")
        c = synthetic_session(3, "00000000000c").replace("1790000", "1790200")
        self.save.write_text(save_text(";".join([a.replace("|save", "|full"), b, c])))
        watch(self.client, self.folder, {})
        status = Companion(self.folder, self.client, watch).status()
        causes = [g["cause"] for g in sorted(status["gaps"], key=lambda g: g["from"])]
        self.assertEqual(causes, ["buffer_full", "stopped"])
        self.assertTrue(all("loss" not in g["evidence"].lower() for g in status["gaps"]))

    def test_drive_and_installation_messages(self):
        missing = Path("/Volumes/AzerothChronicleTestDrive/World of Warcraft/_forever_")
        self.assertIn("drive AzerothChronicleTestDrive is not connected", watch(missing, self.folder, {}))
        self.assertIn("has no WTF folder", watch(self.tmp, self.folder, {}))
        (self.tmp / "empty/WTF").mkdir(parents=True)
        self.assertIn("No Azeroth Chronicle saves yet", watch(self.tmp / "empty", self.folder, {}))
        shutil.copyfile(FIXTURES / "undead_warrior.lua", self.save)
        self.assertEqual(watch(self.client, self.folder, {}), "")

    def test_backup_refuses_to_overwrite(self):
        shutil.copyfile(FIXTURES / "undead_warrior.lua", self.save)
        watch(self.client, self.folder, {})
        target = self.tmp / "backup"
        manifest = backup.create(self.folder, target)
        self.assertIn(".journal.sqlite", manifest["files"])
        with self.assertRaises(SystemExit):
            backup.create(self.folder, target)
        with self.assertRaises(SystemExit):
            backup.restore(target, self.folder)
        (target / ".journal.sqlite").write_bytes(b"changed")
        with self.assertRaises(SystemExit):
            backup.restore(target, self.tmp / "new")
        self.assertFalse((self.tmp / "new").exists())
