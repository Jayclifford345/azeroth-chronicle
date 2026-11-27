"""Exercise the addon, reader and OTLP conversion together."""
import json
import sqlite3
from unittest.mock import patch

from test_recording import Workspace, needs_lua, read_recording
import export_signals
import journal


@needs_lua
class GameplaySignals(Workspace):
    def capture(self, lua):
        self.run_scenario(lua)
        sessions, events = read_recording.read_file(self.tmp / "AlloyRoute.lua")
        return sessions[0], events

    def points(self, hdr, events):
        batch, = export_signals.metrics(hdr, events, 123456789)
        gauges = batch["resourceMetrics"][0]["scopeMetrics"][0]["metrics"]
        return {m["name"]: m["gauge"]["dataPoints"][0] for m in gauges}

    def test_player_activities_and_item_attribution(self):
        hdr, rows = self.capture("""
            local items = {101, 101}
            C_Container = {
                GetContainerNumSlots=function(bag) return bag == 0 and #items or 0 end,
                GetContainerItemID=function(_, slot) return items[slot] end,
            }
            C_Item = {GetItemSpell=function(id) return "Restore", 900 end,
                      GetItemNameByID=function(id) return "Test Potion" end}
            C_Spell = {GetSpellName=function(id) return id == 8690 and "Hearthstone" or "Restore" end}
            function UnitCastingInfo() return "Linen Bandage", nil, nil, 1, 2, true, "craft" end
            H.slash("start")
            H.fire("UNIT_SPELLCAST_START", "player", "cancelled", 8690)
            H.fire("UNIT_SPELLCAST_SUCCEEDED", "party1", "other", 8690)
            H.fire("UNIT_SPELLCAST_SUCCEEDED", "player", SECRET, SECRET)
            H.fire("UNIT_SPELLCAST_SUCCEEDED", "player", "hearth", 8690)
            S.map, S.zone = 99, "Inn"
            H.advance(2)
            H.fire("UNIT_SPELLCAST_SUCCEEDED", "player", "item", 900)
            items[2] = 102; H.fire("BAG_UPDATE_DELAYED"); H.advance(10)
            H.fire("UNIT_SPELLCAST_SUCCEEDED", "player", "shared", 900)
            H.fire("UNIT_SPELLCAST_SUCCEEDED", "player", "irrelevant", 901)
            H.fire("UNIT_SPELLCAST_START", "player", "craft", 800)
            H.fire("UNIT_SPELLCAST_SUCCEEDED", "player", "craft", 800)
            H.fire("TRADE_SKILL_ITEM_CRAFTED_RESULT", {itemID=700, quantity=2,
                    hyperlink="|Hitem:700|h[Test Bandage]|h"})
            H.logout()
        """)
        actions = [r for r in rows if r["type"] == "player_activity"]
        self.assertEqual([r["activity"] for r in actions],
                         ["hearthstone", "post_hearth_position", "item_effect", "item_effect", "craft_cast", "craft_result"])
        self.assertNotEqual(actions[0]["map_id"], actions[1]["map_id"])
        self.assertEqual((actions[1]["map_id"], actions[1]["zone"]), (99, "Inn"))
        self.assertEqual((actions[2]["item_match"], actions[2]["item_id"]), ("candidate", 101))
        self.assertEqual(actions[3]["item_match"], "shared")
        self.assertNotIn("item_id", actions[3])
        self.assertEqual(actions[4]["spell_name"], "Linen Bandage")
        self.assertEqual((actions[5]["item_id"], actions[5]["item_name"], actions[5]["quantity"]), (700, "Test Bandage", 2))
        self.assertEqual(export_signals.trace_event(actions[0])["name"], "activity.hearthstone")
        point = self.points(hdr, rows)["wow_addon_session_item_effect_events"]
        self.assertEqual(point["asInt"], "2")
        self.assertEqual({v["key"] for v in point["attributes"]}, {"region", "realm", "character"})

    def test_active_pet_lifecycle_and_checkpoint(self):
        hdr, rows = self.capture("""
            H.slash("start")
            S.pet = {name="Fern", family="Wolf", guid="Pet-A", level=7, hp=60, hpMax=80,
                     powerType=2, powerToken="FOCUS", power=15, powerMax=100}
            function UnitArmor(unit) if unit=="pet" then return 10, 12 end end
            H.fire("UNIT_PET", "party1")
            H.advance(1)
            H.fire("UNIT_PET", "player"); H.fire("UNIT_PET", "player"); H.advance(10)
            S.pet.hp, S.pet.power = 0, SECRET
            H.advance(10)
            S.pet.guid = "Pet-B"; H.fire("UNIT_PET", "player")
            S.pet = nil; H.fire("UNIT_PET", "player"); H.logout()
        """)
        pets = [r for r in rows if r["type"] == "pet_snapshot"]
        self.assertEqual([r["state"] for r in pets], ["summoned", "changed", "swapped", "absent"])
        self.assertEqual(pets[0]["ts"], hdr["ts"] + 1)
        self.assertEqual((pets[0]["pet_health"], pets[0]["pet_health_max"], pets[0]["pet_family"]), (60, 80, "Wolf"))
        self.assertEqual(pets[1]["pet_health"], 0)
        self.assertNotIn("pet_power", pets[1])
        self.assertNotIn("Pet-A", json.dumps(pets))
        points = self.points(hdr, pets[:-1])
        for name, expected in (("level", 7), ("health", 0), ("health_max", 80), ("armor", 12), ("power_max", 100)):
            point = points["wow_addon_checkpoint_pet_" + name]
            self.assertEqual(point["asInt"], str(expected))
            self.assertEqual({a["key"] for a in point["attributes"]}, {"character", "realm", "region"})
        self.assertNotIn("wow_addon_checkpoint_pet_power", points)
        absent = self.points(hdr, rows)
        self.assertEqual(absent["wow_addon_checkpoint_pet_present"]["asInt"], "0")
        self.assertNotIn("wow_addon_checkpoint_pet_health", absent)
        db = journal.connect(self.tmp)
        self.addCleanup(db.close)
        for subset, expected in [(pets[:-1], 0), (pets, None)]:
            journal.index(db, "key", hdr, subset, None)
            pet = json.loads(db.execute("SELECT stats FROM entry").fetchone()[0])["pet"]
            self.assertEqual(pet.get("pet_health"), expected)
        batch, = export_signals.traces(hdr, rows)
        spans = batch["resourceSpans"][0]["scopeSpans"][0]["spans"]
        self.assertEqual(sum(e["name"] == "pet.snapshot" for s in spans for e in s.get("events", [])), 4)

    def test_baseline_with_and_without_pet(self):
        hdr, rows = self.capture('S.pet={name="Fern", hp=22}; H.slash("start"); H.advance(10); H.logout()')
        self.assertEqual([r["state"] for r in rows if r["type"] == "pet_snapshot"], ["present"])
        hdr, rows = self.capture('H.slash("start"); H.advance(10); H.logout()')
        self.assertFalse(any("checkpoint_pet_" in key for key in self.points(hdr, rows)))

    def test_partial_fights_quest_rewards_and_trace_order(self):
        hdr, events = self.capture("""
            function UnitAffectingCombat() return true end
            H.slash("start")
            H.advance(6)
            H.fire("PLAYER_REGEN_ENABLED")
            H.fire("PLAYER_REGEN_ENABLED")
            S.questLog = {[99]="Training"}
            H.fire("QUEST_ACCEPTED", 1, 99)
            H.fire("QUEST_TURNED_IN", 99, 80, 23)
            H.advance(4)
            H.fire("PLAYER_REGEN_DISABLED")
            H.fire("PLAYER_REGEN_DISABLED")
            H.advance(3)
            H.logout()
        """)
        combat = [r for r in events if r["type"] == "combat"]
        self.assertEqual([r["state"] for r in combat], ["already_active", "left", "entered"])
        self.assertEqual([r["x"] for r in combat], [1000] * 3)
        quests = [r for r in events if r["type"].startswith("quest_")]
        self.assertEqual([r["quest_id"] for r in quests], [99, 99])
        self.assertEqual((quests[1]["reward_xp"], quests[1]["reward_copper"]), (80, 23))
        points = self.points(hdr, events)
        for name, expected in (("combat_seconds", 9), ("combat_entries", 1), ("quest_accepts", 1), ("quest_turn_ins", 1)):
            point = points["wow_addon_session_" + name]
            self.assertEqual((point["asInt"], point["timeUnixNano"]), (str(expected), "123456789"))
        batch, = export_signals.traces(hdr, events)
        spans = batch["resourceSpans"][0]["scopeSpans"][0]["spans"]
        root, = [s for s in spans if s["name"] == "wow.session"]
        visit, = [s for s in spans if s["name"] == "Visit · Tirisfal Glades"]
        fights = [s for s in spans if s["name"] == "Combat"]
        quest, = [s for s in spans if s["name"] == "Quest · Training"]
        self.assertEqual(quest["parentSpanId"], root["spanId"])
        self.assertEqual([s["parentSpanId"] for s in fights], [visit["spanId"]] * 2)
        self.assertEqual(fights[0]["startTimeUnixNano"], root["startTimeUnixNano"])
        self.assertEqual(fights[1]["endTimeUnixNano"], root["endTimeUnixNano"])
        self.assertEqual([e["name"] for e in quest["events"]], ["quest.accepted", "quest.turned_in"])
        self.assertEqual(sorted(int(e["timeUnixNano"]) for s in spans for e in s.get("events", [])),
                         [int(r["ts_ns"]) for r in events])
        self.assertEqual(root["traceId"], export_signals.activity_trace_id(read_recording.session_key(hdr)))

    def test_zone_revisit_and_cross_zone_fight(self):
        hdr, events = self.capture("""
            H.slash("start")
            H.advance(5)
            H.fire("PLAYER_REGEN_DISABLED")
            H.advance(5)
            S.zone, S.map = "Brill", 999
            H.fire("ZONE_CHANGED_NEW_AREA")
            H.advance(5)
            H.fire("PLAYER_REGEN_ENABLED")
            S.zone, S.map = "Tirisfal Glades", 1420
            H.fire("ZONE_CHANGED_NEW_AREA")
            H.fire("QUEST_ACCEPTED", 99)
            H.advance(10)
            H.logout()
        """)
        batch, = export_signals.traces(hdr, events)
        spans = batch["resourceSpans"][0]["scopeSpans"][0]["spans"]
        root = spans[0]
        visits = [s for s in spans if s["name"].startswith("Visit · ")]
        self.assertEqual([s["name"] for s in visits], ["Visit · Tirisfal Glades", "Visit · Brill", "Visit · Tirisfal Glades"])
        self.assertEqual([s["endTimeUnixNano"] for s in visits[:-1]], [s["startTimeUnixNano"] for s in visits[1:]])
        self.assertEqual(next(s for s in spans if s["name"] == "Combat")["parentSpanId"], root["spanId"])
        quest = next(s for s in spans if s["name"].startswith("Quest · "))
        self.assertEqual(quest["endTimeUnixNano"], root["endTimeUnixNano"])
        self.assertIn({"key":"wow.quest_end","value":{"stringValue":"session_end"}}, quest["attributes"])

    def test_distinguish_unobserved_combat_from_idle(self):
        hdr, events = self.capture('H.slash("start"); H.logout()')
        self.assertNotIn("wow_addon_session_combat_seconds", self.points(hdr, events))
        hdr, events = self.capture('function UnitAffectingCombat() return false end; H.slash("start"); H.logout()')
        self.assertEqual(self.points(hdr, events)["wow_addon_session_combat_seconds"]["asInt"], "0")

    def test_fight_samples_local_damage_and_bounded_metric_labels(self):
        hdr, rows = self.capture("""
            local sessions = {{sessionID=8}}
            Enum.DamageMeterType = {DamageDone=0, DamageTaken=7}
            C_DamageMeter = {
                GetAvailableCombatSessions=function() return sessions end,
                GetCombatSessionFromID=function(id, kind)
                    assert(id == 9)
                    return {combatSources={{isLocalPlayer=false,totalAmount=999},
                        {isLocalPlayer=true,totalAmount=kind==0 and 123 or 45}}}
                end
            }
            local guid, name = UnitGUID, UnitName
            function UnitCanAttack() return true end
            function UnitGUID(u) if u=="target" then return "Creature-0-1-2-3-77-01" end return guid(u) end
            function UnitName(u) if u=="target" then return "Wolf" end return name(u) end
            function UnitHealth(u) if u=="target" then return SECRET end return 88 end
            function UnitHealthMax(u) return 100 end
            H.slash("start"); H.fire("PLAYER_REGEN_DISABLED")
            H.advance(20); sessions[2]={sessionID=9}; H.fire("PLAYER_REGEN_ENABLED")
            H.fire("PLAYER_REGEN_DISABLED"); H.fire("PLAYER_REGEN_ENABLED")
            H.advance(2); H.logout()
        """)
        vitals = [r for r in rows if r["type"] == "combat_vitals"]
        self.assertEqual(len(vitals), 2)
        self.assertEqual((vitals[0]["npc_name"], vitals[0]["npc_id"], vitals[0]["health"]), ("Wolf", 77, 88))
        self.assertNotIn("target_health", vitals[0])
        damage, = [r for r in rows if r["type"] == "combat_damage"]
        self.assertEqual((damage["damage_dealt"], damage["damage_taken"]), (123, 45))
        point = self.points(hdr, rows)["wow_addon_session_damage_dealt"]
        self.assertEqual({a["key"] for a in point["attributes"]}, {"character", "realm", "region"})
        self.assertEqual(point["asInt"], "123")
        batch, = export_signals.traces(hdr, rows)
        fights = [s for s in batch["resourceSpans"][0]["scopeSpans"][0]["spans"] if s["name"] == "Combat"]
        self.assertIn("combat_damage", [e["name"] for e in fights[0]["events"]])

    def test_otlp_logs_resume_after_old_offset_and_acknowledged_batches(self):
        hdr, rows = self.capture('H.slash("start"); H.advance(2000, function() S.money=S.money+1 end); H.logout()')
        read_recording.write_sessions(self.tmp, [hdr], rows)
        path, = self.tmp.glob("*.jsonl")
        lines = path.read_bytes().splitlines(keepends=True)
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE delivery(session,signal,next_batch, PRIMARY KEY(session,signal))")
        export_signals.delivery_tables(db)
        db.execute("INSERT INTO tail VALUES (?,?)", (path.stem, len(lines[0])))
        with patch.object(export_signals, "post", side_effect=[None, OSError("offline")]) as post:
            with self.assertRaises(OSError):
                export_signals.deliver(db, path, "logs", "http://collector")
            records = post.call_args_list[0].args[-1]["resourceLogs"][0]["scopeLogs"][0]["logRecords"]
            self.assertEqual(records[0]["body"]["stringValue"], lines[1].decode().rstrip())
            self.assertEqual(records[0]["timeUnixNano"], json.loads(lines[1])["ts_ns"])
            failed = post.call_args.args[-1]
        with patch.object(export_signals, "post") as post:
            export_signals.deliver(db, path, "logs", "http://collector")
            self.assertEqual(post.call_args_list[0].args[-1], failed)
            post.reset_mock()
            export_signals.deliver(db, path, "logs", "http://collector")
            post.assert_not_called()

    def test_retries_only_unacknowledged_trace_batches(self):
        hdr, events = self.capture("""
            H.slash("start")
            H.advance(4600, function() S.money = S.money + 1 end)
            H.logout()
        """)
        read_recording.write_sessions(self.tmp, [hdr], events)
        path, = self.tmp.glob("*.jsonl")
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE delivery(session,signal,next_batch, PRIMARY KEY(session,signal))")
        db.execute("CREATE TABLE checkpoint(session PRIMARY KEY,stamp)")
        with patch.object(export_signals, "post", side_effect=[None, OSError("offline")]) as post:
            with self.assertRaises(OSError):
                export_signals.deliver(db, path, export_signals.TRACE_SIGNAL, "http://collector")
            failed_payload = post.call_args.args[-1]
        with patch.object(export_signals, "post") as post:
            export_signals.scan(db, self.tmp, "http://collector")
            self.assertEqual([call.args[1] for call in post.call_args_list[:2]], ["metrics", "traces"])
            self.assertGreater(len(post.call_args_list), 2)
            self.assertTrue(all(call.args[1] == "logs" for call in post.call_args_list[2:]))
            self.assertEqual(post.call_args_list[1].args[-1], failed_payload)
            post.reset_mock()
            export_signals.scan(db, self.tmp, "http://collector")
            post.assert_not_called()
