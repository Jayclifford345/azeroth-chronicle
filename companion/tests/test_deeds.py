"""Exercise the added journal evidence from client events through decoding."""

from test_recording import Workspace, needs_lua, read_recording
import export_signals


@needs_lua
class DeedTests(Workspace):
    def recording(self, scenario):
        saved, _ = self.run_scenario(scenario)
        return read_recording.saved_variables(saved)["AlloyRouteRecording"]

    def test_event_time_positions_and_older_saves(self):
        recording = self.recording("""
            local dead = false
            function UnitIsDeadOrGhost() return dead end
            H.slash("start")
            S.npc = {guid="Creature-0-1-1-1-123-0001", name="Instructor"}
            S.x = 0.2
            H.fire("GOSSIP_SHOW")
            S.x = 0.3
            H.fire("QUEST_ACCEPTED", 101)
            S.x = 0.4
            H.fire("QUEST_TURNED_IN", 101, 50, 5)
            dead, S.x = true, 0.5
            H.fire("PLAYER_DEAD")
            S.x = 0.6
            H.fire("PLAYER_DEAD")
            dead, S.x = false, nil
            H.fire("PLAYER_UNGHOST")
            H.logout()
        """)
        _, events = read_recording.decode(recording)
        deeds = [e for e in events if e["type"] in {"life", "interaction", "quest_accepted", "quest_turned_in"}]
        self.assertEqual([(r["type"], r.get("x")) for r in deeds],
                         [("life", 1000), ("interaction", 2000), ("quest_accepted", 3000),
                          ("quest_turned_in", 4000), ("life", 5000), ("life", None)])
        old = ";".join(line.rsplit("|", 4)[0] if line.startswith(("q|", "n|", "d|")) else line
                       for line in recording.split(";"))
        _, old_events = read_recording.decode(old)
        self.assertEqual(len(events), len(old_events))
        self.assertTrue(all("x" not in r for r in old_events if r["type"] in {e["type"] for e in deeds}))

    def test_logout_ignores_released_player_and_keeps_a_real_zero(self):
        recording = self.recording("""
            S.money = 1565
            function UnitArmor() return S.armor, S.armor end
            S.armor = 90
            H.slash("start")
            S.money = 0
            H.advance(10)
            S.hpMax, S.xpMax, S.powerMax, S.armor = 0, 0, 0, 0
            H.logout()
        """)
        headers, events = read_recording.decode(recording)
        self.assertEqual(headers[0]["end_reason"], "logout")
        shots = [r for r in events if r["type"] == "snapshot"]
        self.assertEqual([r["money_copper"] for r in shots], [1565, 0])
        self.assertEqual(shots[-1]["health_max"], 300)
        self.assertEqual(shots[-1]["xp_max"], 7600)
        self.assertEqual([r["armor"] for r in events if r["type"] == "armor"], [90])

    def test_confirmed_spend_and_progression(self):
        recording = self.recording("""
            local hooks, bill = {}, 25
            function hooksecurefunc(name, callback) hooks[name] = callback end
            function RepairAllItems() end
            function TakeTaxiNode() end
            function BuyTrainerService() end
            function GetRepairAllCost() return bill, true end
            function NumTaxiNodes() return 1 end
            function TaxiNodeCost() return 15 end
            function TaxiNodeName() return "Camp" end
            function UnitOnTaxi() return true end
            function GetNumTrainerServices() return 1 end
            function GetTrainerServiceCost() return 10 end
            function GetTrainerServiceInfo() return "Tracking" end
            C_Spell = {GetSpellName=function(id) if id == 79 then return "Tracking" end end}
            Constants = {LegacyConsts={LEGACY_REWARD_TRACK_FACTION_ID=42}}
            C_MajorFactions = {GetMajorFactionData=function() return {isUnlocked=true, renownLevel=2} end}
            S.money = 1000
            H.load()
            H.slash("start")
            local function pay(cost) S.money = S.money-cost; H.fire("PLAYER_MONEY") end
            H.fire("TRAINER_SHOW"); hooks.BuyTrainerService(1); pay(10)
            H.fire("LEARNED_SPELL_IN_SKILL_LINE", 79); H.fire("LEARNED_SPELL_IN_SKILL_LINE", 79)
            H.advance(3)
            H.fire("NEW_RECIPE_LEARNED", 99, 1)
            H.fire("TAXIMAP_OPENED"); hooks.TakeTaxiNode(1); pay(15); H.advance(3)
            H.fire("MERCHANT_SHOW"); hooks.RepairAllItems(); pay(25); bill=0; H.advance(3)
            bill=25; H.fire("MERCHANT_SHOW"); hooks.RepairAllItems(true); pay(25); H.advance(3)
            hooks.TakeTaxiNode(1); pay(14); H.advance(3)
            hooks.TakeTaxiNode(1); hooks.TakeTaxiNode(1); pay(15); H.advance(3)
            hooks.BuyTrainerService(1); pay(10); H.advance(3)
            H.fire("MAJOR_FACTION_RENOWN_LEVEL_CHANGED", 43, 7, 6)
            H.fire("MAJOR_FACTION_RENOWN_LEVEL_CHANGED", 42, 3, 2)
            H.fire("MAJOR_FACTION_RENOWN_LEVEL_CHANGED", 42, 3, 2)
            H.logout()
        """)
        headers, events = read_recording.decode(recording)

        def of(kind):
            return [row for row in events if row["type"] == kind]

        cash = {r["seq"]: r for r in of("money_change")}
        confirmed = of("expense_confirmed")
        self.assertEqual(len(cash), 7)
        self.assertEqual([r["expense_kind"] for r in confirmed], ["training", "flight", "repair"])
        for row in confirmed:
            self.assertEqual(row["cost_copper"], -cash[row["money_seq"]]["delta_copper"])
        self.assertEqual([r["spell_id"] for r in of("spell_learned")], [79])
        self.assertEqual(of("spell_learned")[0]["spell_name"], "Tracking")
        self.assertEqual(of("recipe_learned")[0]["recipe_id"], 99)
        self.assertNotIn("recipe_name", of("recipe_learned")[0])
        self.assertEqual([(r["scope"], r["observation"], r["renown_level"]) for r in of("legacy_progress")],
                         [("account", "baseline", 2), ("account", "change", 3)])
        debit = next(iter(cash.values()))
        attrs = {a["key"]: a["value"] for a in export_signals.trace_event(debit)["attributes"]}
        self.assertEqual(attrs["wow.seq"]["intValue"], str(debit["seq"]))
        batch, = export_signals.metrics(headers[0], events, 123456789)
        for metric in batch["resourceMetrics"][0]["scopeMetrics"][0]["metrics"]:
            for point in metric["gauge"]["dataPoints"]:
                self.assertLessEqual({a["key"] for a in point["attributes"]},
                                     {"region", "realm", "character", "power_type"})
