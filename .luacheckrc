-- luacheck app/addon/AlloyRoute/AlloyRoute.lua
-- Any global outside these lists is a likely typo or an accidental global write.
std = "lua51"
max_line_length = false

-- Written by the addon: its SavedVariables and slash command registration.
globals = {
    "AlloyRouteAutoRecord", "AlloyRouteExportedBytes", "AlloyRoutePanelPosition", "AlloyRouteRecording",
    "SLASH_ALLOYROUTE1", "SLASH_ALLOYROUTE2", "SlashCmdList", "StaticPopupDialogs",
}

-- WoW Forever client API read by the addon.
read_globals = {
    "hooksecurefunc", "BuyTrainerService", "TakeTaxiNode", "RepairAllItems", "GetRepairAllCost",
    "GetNumTrainerServices", "GetTrainerServiceCost", "GetTrainerServiceInfo", "NumTaxiNodes", "TaxiNodeCost",
    "TaxiNodeName", "UnitOnTaxi", "Constants", "C_MajorFactions", "CANCEL", "C_Container", "C_DamageMeter", "C_Item", "C_Map", "C_QuestLog", "C_Reputation", "C_SkillInfo",
    "C_Spell", "C_Timer", "C_UI", "CreateFrame", "Enum", "GetBuildInfo", "GetCurrentRegion", "GetInventoryItemID",
    "GetInventoryItemLink", "GetInventoryItemTexture", "GetMoney", "GetNormalizedRealmName",
    "GetNumQuestLeaderBoards", "GetNumQuestLogEntries", "GetQuestID", "GetQuestLogLeaderBoard", "GetQuestLogTitle",
    "GetRealZoneText", "GetRealmName", "GetServerTime", "GetSubZoneText", "GetTime", "GetTitleText",
    "InCombatLockdown", "ItemLocation", "LOOT_ITEM_SELF", "LOOT_ITEM_SELF_MULTIPLE", "NUM_BAG_SLOTS",
    "NUM_TOTAL_EQUIPPED_BAG_SLOTS", "StaticPopup_Show", "UIParent", "UnitAffectingCombat", "UnitArmor",
    "UnitCanAttack", "UnitCastingInfo", "UnitClass", "UnitCreatureFamily", "UnitExists", "UnitFactionGroup",
    "UnitGUID", "UnitHealth", "UnitHealthMax", "UnitIsDeadOrGhost", "UnitLevel", "UnitName", "UnitPower",
    "UnitPowerMax", "UnitPowerType", "UnitRace", "UnitXP", "UnitXPMax", "date", "issecretvalue", "strsplit", "strtrim",
}
