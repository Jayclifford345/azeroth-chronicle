"""Footer end reasons, the clear code, the load receipt and the time-left estimate.

    python3 -m unittest discover -s companion/tests -v
"""

import re
import time
import unittest

from test_recording import FIXTURES, Workspace, needs_lua, read_recording

MISMATCH = ("That code doesn't match this character's saved recording. "
            "Copy a fresh code from the journal after it reads your latest save.")

# One changed snapshot per second: x alternates and the zone event takes a snapshot.
STEP = """
local function step()
    S.x = (H.now % 2 == 0) and 0.1 or 0.2
    H.fire("ZONE_CHANGED_NEW_AREA")
end
local function panel() return H.fonts[2].text end
"""


def fixture_recording(name):
    return read_recording.saved_variables((FIXTURES / f"{name}.lua").read_text())["AlloyRouteRecording"]


def preload(recording):
    """Lua that loads the addon again with this save on disk, then enters the world."""
    assert "]==]" not in recording
    return f"""
H.now, H.uptime = H.now + 200000, H.uptime + 200000 -- a later login than any fixture session
AlloyRouteRecording = [==[{recording}]==]
H.load()
H.fire("PLAYER_ENTERING_WORLD", true, false)
"""


def hhmm(stamp):
    return time.strftime("%H:%M", time.localtime(stamp))


@needs_lua
class EndReasonTests(Workspace):
    def test_save_logout_and_stop(self):
        self.run_scenario("""
H.slash("start")
H.advance(15, function() S.x = S.x + 0.001 end)
assert(H.click("Save & Reload"))
H.reload()
H.advance(15, function() S.x = S.x + 0.001 end)
H.reload()
H.advance(15, function() S.x = S.x + 0.001 end)
H.slash("stop")
H.logout()
""")
        sessions, _ = read_recording.read_file(self.tmp / "AlloyRoute.lua")
        self.assertEqual([s["end_reason"] for s in sessions], ["save", "logout", "stop"])

    def test_full_and_byte_limit_estimate(self):
        long_zone = '"' + "Ẑ" * 190 + '"'  # cut to 200 bytes, about 0.7 kB per snapshot row
        saved, messages = self.run_scenario(STEP + """
H.slash("start")
H.advance(1600, step)
H.logout()
""", zone=long_zone)
        warning = re.search(r"Recording is 80% full, about (\d+) min left at this pace \(1 MB limit is closer\)\. "
                            r"Click Save & Reload when convenient\.", messages)
        self.assertIsNotNone(warning, messages)
        self.assertIn(int(warning.group(1)), range(2, 7))
        self.assertIn("Recording full", messages)
        recording = read_recording.saved_variables(saved)["AlloyRouteRecording"]
        self.assertLessEqual(len(recording.encode()), read_recording.MAX_BYTES)
        self.assertRegex(recording, r";e\|\d+\|\d+\|full$")
        sessions, _ = read_recording.read_file(self.tmp / "AlloyRoute.lua")
        self.assertEqual([s["end_reason"] for s in sessions], ["full"])


@needs_lua
class ClearCodeTests(Workspace):
    def test_code_clears_saved_sessions_and_recording_continues(self):
        # A multi-chunk save (well over 4096 bytes) written by Save & Reload.
        saved, _ = self.run_scenario(STEP + """
H.slash("start")
H.advance(300, step)
assert(H.click("Save & Reload"))
H.reload()
""")
        recording = read_recording.saved_variables(saved)["AlloyRouteRecording"]
        self.assertGreater(len(recording), 3 * 4096)
        rows = read_recording.decode(recording)[0][0]["rows"]
        code = read_recording.checkpoint_code(recording)
        wrong = code[:-1] + ("0" if code[-1] != "0" else "1")
        saved, messages = self.run_scenario(preload(recording) + f"""
H.advance(20, function() S.y = S.y + 0.001 end)
H.slash("clear {wrong}")
assert(AlloyRouteRecording ~= nil)
H.slash("clear {code[:4].upper()}-{code[4:].upper()}")
assert(AlloyRouteRecording == nil)
H.advance(20, function() S.y = S.y + 0.001 end)
H.logout()
""")
        self.assertIn(MISMATCH, messages)
        self.assertIn(f"Cleared {rows} saved rows for Morrow. Recording continues.", messages)
        sessions, events = read_recording.read_file(self.tmp / "AlloyRoute.lua")
        self.assertEqual(len(sessions), 1, "only the session recorded across the clear remains")
        self.assertEqual(sessions[0]["end_reason"], "logout")
        self.assertEqual(sessions[0]["duration_seconds"], 40)
        self.assertNotIn(sessions[0]["session_id"], recording)
        self.assertEqual([e["seq"] for e in events], list(range(1, len(events) + 1)))

    def test_code_from_an_earlier_save_fails_after_another_save(self):
        recording = fixture_recording("undead_warrior")
        stale = read_recording.checkpoint_code(recording)
        saved, messages = self.run_scenario(preload(recording) + f"""
H.advance(20, function() S.x = S.x + 0.001 end)
H.reload() -- writes another session to disk
H.slash("clear {stale}")
H.logout()
""")
        self.assertIn(MISMATCH, messages)
        self.assertNotIn("Cleared", messages)
        newer = read_recording.saved_variables(saved)["AlloyRouteRecording"]
        self.assertTrue(newer.startswith(recording + ";"), "the earlier save is intact")
        self.assertEqual(len(read_recording.decode(newer)[0]), 3, "fixture, reload, logout")

    def test_code_from_another_character_fails(self):
        druid = fixture_recording("night_elf_druid")
        saved, messages = self.run_scenario(preload(druid) + f"""
H.slash("clear {read_recording.checkpoint_code(fixture_recording("undead_warrior"))}")
assert(AlloyRouteRecording == [==[{druid}]==])
H.slash("clear {read_recording.checkpoint_code(druid)}")
assert(AlloyRouteRecording == nil)
""")
        self.assertIn(MISMATCH, messages)
        self.assertIn("Cleared 11 saved rows for Morrow. Recording continues.", messages)

    def test_nothing_to_clear(self):
        _, messages = self.run_scenario("""
H.slash("start")
H.slash("clear 1234-abcd")
H.logout()
""")
        self.assertIn("Nothing to clear.", messages)
        self.assertNotIn(MISMATCH, messages)


@needs_lua
class ReceiptTests(Workspace):
    def test_receipt_for_the_most_recent_saved_session(self):
        _, messages = self.run_scenario(preload(fixture_recording("night_elf_druid")))
        lines = messages.splitlines()
        receipt = f"Azeroth Chronicle|r Morrow · {hhmm(1790086475)} · 4 rows saved"
        hint = "11 previously saved rows. Click Save & Reload to unlock Clear."
        index = [i for i, line in enumerate(lines) if line.endswith(receipt)]
        self.assertEqual(len(index), 1, messages)
        self.assertTrue(lines[index[0] + 1].endswith(hint), messages)

    def test_no_receipt_without_a_save(self):
        _, messages = self.run_scenario('H.slash("start")\nH.logout()\n')
        self.assertNotIn("rows saved", messages)


@needs_lua
class TimeLeftTests(Workspace):
    def test_warning_status_panel_and_out_of_combat_reminder(self):
        saved, messages = self.run_scenario(STEP + """
H.slash("start")
H.slash("status") -- no estimate before two minutes of samples
H.advance(3400, step)
H.slash("status")
print("panel: " .. panel())
local function fight()
    H.fire("PLAYER_REGEN_DISABLED")
    H.advance(5)
    H.fire("PLAYER_REGEN_ENABLED")
end
fight()      -- reminds
fight()      -- within five minutes: quiet
H.advance(300)
fight()      -- reminds again
assert(H.click("Save & Reload"))
H.advance(300)
fight()      -- a save is already requested: quiet
H.logout()
""")
        warning = re.search(r"Recording is 80% full, about (\d+) min left at this pace \(row limit is closer\)\. "
                            r"Click Save & Reload when convenient\.", messages)
        self.assertIsNotNone(warning, messages)
        self.assertEqual(int(warning.group(1)), 14)  # 819 rows left at one row a second
        self.assertRegex(messages, r"Recording\. \d+ rows, [\d.]+ KiB of 976 KiB, 0% full\.\n")
        self.assertRegex(messages, r"Recording\. 34\d\d rows, [\d.]+ KiB of 976 KiB, 8\d% full\. "
                                   r"About \d+ min left at this pace \(row limit is closer\)\.")
        self.assertRegex(messages, r"panel: 8\d% full  ·  ~\d+ min left")
        reminders = re.findall(r"Out of combat: recording is 8\d% full, about \d+ min left\. "
                               r"A good moment to Save & Reload\.", messages)
        self.assertEqual(len(reminders), 2, messages)
        sessions, _ = read_recording.read_file(self.tmp / "AlloyRoute.lua")
        self.assertEqual(sessions[0]["end_reason"], "save")

    def test_no_reminder_below_eighty_percent(self):
        _, messages = self.run_scenario(STEP + """
H.slash("start")
H.advance(600, step)
H.fire("PLAYER_REGEN_DISABLED")
H.advance(5)
H.fire("PLAYER_REGEN_ENABLED")
print("panel: " .. panel())
H.logout()
""")
        self.assertNotIn("Out of combat", messages)
        self.assertRegex(messages, r"panel: \d+ rows  ·  [\d.]+ KiB  ·  \d+% full")


if __name__ == "__main__":
    unittest.main()
