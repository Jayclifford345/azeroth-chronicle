# Azeroth Chronicle v2 recording format

The addon saves one string per character in `AlloyRouteRecording`, in the client's per-character SavedVariables file:

```text
WTF/Account/<account>/<realm>/<character>/SavedVariables/AlloyRoute.lua
```

The string holds one or more **sessions**. Each session is a header row, its data rows and a footer row. Rows are separated by `;` and fields by `|`. Text fields are UTF-8, percent-encoded except for `A-Z a-z 0-9 _ . -`, so the string never contains quotes, backslashes or delimiters. Numbers are base-10 integers. **An empty field means the value was unavailable or restricted in game.** A real zero is written as `0`.

[`fixtures/undead_warrior.lua`](fixtures/undead_warrior.lua) and [`fixtures/night_elf_druid.lua`](fixtures/night_elf_druid.lua) are complete examples. The matching `.jsonl` files show what `read_recording.py` emits for them. Both were written by the real addon running in `simulation/harness.lua`. The characters, realms and GUIDs are synthetic.

## Active pet observations

`p|unix_seconds|sequence|state|pet_name|pet_family|pet_level|pet_health|pet_health_max|pet_power_type|pet_power|pet_power_max|pet_armor`

Version 2.6 adds this optional row. States are `present` at the first observation, `summoned` after an observed absence, `swapped` for a detected replacement, `changed` for a new reading and `absent` when a previously observed pet disappears. An absent row has empty attribute fields. Pet GUIDs stay in memory. Petless sessions need no extra rows.

## Player activities

`h|unix_seconds|sequence|activity|spell_id|spell_name|item_id|item_name|quantity|item_match|map_id|zone|x|y`

Since 2.7, `hearthstone` marks the successful standard return spell. `post_hearth_position` is a position check two seconds later if coordinates are readable. Loading screens can delay arrival beyond that check. `craft_cast` marks a successful cast identified by the client as a tradeskill. A separate `craft_result` records the reported output item and quantity. `item_effect` matches a successful player spell against effects from carried or equipped items. A unique item ID is a candidate source. A shared effect leaves the item blank. Items without an observable cast can go unrecorded. Session metrics count each activity separately. Names and IDs stay in log bodies and trace events.

## Journal events in 2.9

Quest acceptance and turn-in (`q`), NPC interaction (`n`) and life state (`d`) now end with `map_id|zone|x|y` sampled when the event fires. Coordinates range from 0 to 10,000. Use the event position when present. Older rows and areas where WoW hides coordinates can use a nearby position sample as an explicitly approximate pin. Only a life-state `change` marks a death or resurrection.

| Wire row after time and sequence | Decoded type | How to use it |
| --- | --- | --- |
| `g\|delta_copper\|balance_copper` | `money_change` | Each observed wallet change. Negative means spending, positive means income. |
| `w\|expense_kind\|cost_copper\|money_seq\|purchase_name` | `expense_confirmed` | Classifies an existing debit. Join `money_seq` to its `seq` within the same character and session. Count the debit once. |
| `j\|kind\|id\|name\|recipe_rank\|map_id\|zone\|x\|y` | `spell_learned` or `recipe_learned` | Carries `spell_id` or `recipe_id` and the corresponding name if available. Recipe rank is optional. Each learned ID and rank is recorded once per session. |
| `y\|observation\|faction_id\|renown_level\|previous_renown_level` | `legacy_progress` | Account-wide Forever Legacy reward track. A readable unlocked track gives a baseline. A level-change event gives the old and new levels. Only changes count as milestones. |

On logout, if WoW reports zero for both maximum health and maximum XP, the addon closes the session using the existing observations. The client can return zeros for wallet, armour and resources once it has released the player. Genuine zero balances during play remain valid.

The addon observes purchases the player makes. A category requires a quoted price, one matching wallet debit and a second signal within three seconds. For `training` the learned name must match the service, for `flight` the player must be on a taxi, and for `repair` the personal repair bill must reach zero at the same open merchant. Guild repairs, overlapping purchases and ambiguous changes have no attributed expense. A character can have wallet records with no confirmed expenses.

For example, the following two event bodies describe a single 15-copper fare. Shared character, session and time fields are omitted here.

```jsonl
{"type":"money_change","seq":28,"delta_copper":-15,"balance_copper":985}
{"type":"expense_confirmed","seq":29,"expense_kind":"flight","cost_copper":15,"money_seq":28,"purchase_name":"Camp"}
```

These fields travel in the existing OTLP log bodies and trace events. The metric labels stay the same across locations, purchases, abilities and ranks.

## Session header

```text
v2|session_id|started|client_build|region|realm|character|player_guid|race|race_id|class|class_id|faction
```

| Field | Example | Notes |
| --- | --- | --- |
| `session_id` | `6ab13b80d716` | Hex server time, then four random hex digits |
| `started` | `1790000000` | `GetServerTime()`, Unix seconds |
| `client_build` | `1.60.1.71139` | `GetBuildInfo()` version and build |
| `region` | `eu` | `us`, `eu`, `kr`, `tw` or `cn` |
| `realm` | `Stonewake` | `GetNormalizedRealmName()`. If empty, the reader uses `Realm-<numeric ID>` from the player GUID |
| `character`, `player_guid` | `Morrow`, `Player-1001-0A1B2C3D` | The GUID is unique across realms |
| `race`, `race_id` | `Scourge`, `5` | Locale-independent file token from `UnitRace` |
| `class`, `class_id` | `WARRIOR`, `1` | From `UnitClass` |
| `faction` | `Horde` | From `UnitFactionGroup` |

## Data rows

Every data row starts with `type|time|seq`. `time` is `GetServerTime()` in Unix seconds. `seq` starts at 1 in each session and increases by one per row, which orders rows that share a second.

| Type | Fields after `type\|time\|seq` | Written |
| --- | --- | --- |
| `s` snapshot | `level\|xp\|xp_max\|health\|health_max\|power_type_id\|power_type\|power\|power_max\|money_copper\|map_id\|zone\|x\|y` | At start, every 10 s when any value changed, after zone and level changes, at Save & Reload and `stop`, and at logout when a value changed |
| `b` starting gear | `slot\|item_id\|item_name` | Once for each of the 19 equipment slots at session start |
| `c` gear swap | `slot\|previous_item_id\|previous_item_name\|item_id\|item_name` | On a changed equipment slot, including removal |
| `a` armour | `armor` | Effective character-sheet armour at session boundaries and on observed changes |
| `f` combat | `state\|map_id\|zone\|x\|y` | Since 2.2. Initial readable state is `idle` or `already_active`. `entered` and `left` mark subsequent combat transitions. Map fields are optional. |
| `v` combat vitals | `fight_seq\|health\|health_max\|npc_id\|npc_name\|target_health\|target_health_max` | Changed samples at combat boundaries and on the ten-second timer. The target is the selected hostile NPC. |
| `m` combat damage | `fight_seq\|damage_dealt\|damage_taken` | Readable local-player totals from one newly completed Blizzard damage-meter session. Missing totals are unknown. |
| `z` zone change | `map_id\|zone` | When the map ID or zone text changes, followed by a snapshot. Kept when coordinates are unavailable, for example in an instance |
| `l` level up | `level` | On `PLAYER_LEVEL_UP`, followed by a snapshot using the event's level and a second snapshot 2 s later |
| `n` interaction | `interaction\|npc_unit_type\|npc_id\|npc_name` | Once per NPC window. `interaction` is the `Enum.PlayerInteractionType` name, such as `Gossip`, `QuestGiver`, `Merchant` or `Trainer` |
| `q` quest | `action\|quest_id\|quest_title\|reward_xp\|reward_copper\|npc_unit_type\|npc_id\|npc_name` | `action` is `accepted` or `turned_in`. Rewards come from `QUEST_TURNED_IN` and stay separate from measured XP and money |

Version 2.4 adds the following rows. Each has the same timestamp and sequence prefix. `observation` is `baseline` on the first reading in a segment and `change` on a subsequent difference.

| Row | Fields after sequence |
| --- | --- |
| `o` quest objective | observation, quest ID, objective index, text, fulfilled, required, finished (0/1) |
| `i` personal loot | item ID, name, quantity from a localized self-receipt |
| `u` subzone | observation, subzone name |
| `d` life | observation, alive/dead |
| `t` NPC target | observation, unit type, NPC ID, name |
| `k` skill rank | observation, skill/profession category, ID, name, rank, maximum rank |
| `r` reputation | observation, faction ID, name, standing, reaction |

A missing field means that the client did not expose a readable value. Objective baselines after reload carry the same quest ID and objective index. Loot receipts carry no implied kill or NPC source.

Addon 2.1 adds the gear and armour row types to v2. Item ID 0 means Empty. An unreadable slot is marked Unavailable with no ID. A readable ID without a cached name appears as `Item #<id>`. A restricted armour value produces no armour row. A change in buffs can affect armour without a gear swap.

Snapshot units:

- `power_type_id` and `power_type` are read on every snapshot from `UnitPowerType`, so a form change from `MANA` to `ENERGY` or `RAGE` shows up immediately.
- `money_copper` is `GetMoney()`.
- `map_id` is `C_Map.GetBestMapForUnit("player")`. `x` and `y` are map-local positions from `0` to `10000`, in hundredths of a map percent, the same scale as v1.
- Health is often secret during combat on this client. It is then left empty, not written as zero.

`npc_unit_type` and `npc_id` come from the NPC's GUID, for example `Creature` and `1570`. The interaction rows are deduplicated: `PLAYER_INTERACTION_MANAGER_FRAME_SHOW`, `GOSSIP_SHOW` and the quest-frame events for one opening produce a single row. Repeated `QUEST_ACCEPTED` or `QUEST_TURNED_IN` events for the same quest within 10 s are dropped.

## Session footer

```text
e|ended|rows|reason
```

`rows` counts the session's data rows. The footer is written by `PLAYER_LOGOUT`, which fires on Save & Reload, `/reload` and a normal logout, and by `/chronicle stop`. The client writes SavedVariables only after `PLAYER_LOGOUT`. A crash or force-quit leaves the previous save unchanged.

Since 2.8, `reason` says why the session ended. The reader reports it as the session's `end_reason`. Footers written before 2.8 have only three fields and no `end_reason`.

| `reason` | Written when |
| --- | --- |
| `save` | `PLAYER_LOGOUT` follows a **Save & Reload** click, including the typed `/reload` fallback |
| `logout` | Any other `PLAYER_LOGOUT`: a plain `/reload`, logout or quit |
| `stop` | `/chronicle stop` |
| `full` | The next row would not fit within the limits below |

The longest footer, `;e|<10-digit time>|4096|logout`, is 25 bytes, within the 32-byte footer reserve.

## Limits

The whole string holds at most 4,096 data rows and 1,000,000 bytes. Before appending a row the addon checks that the row and a 32-byte footer reserve still fit, so a full recording always ends with a valid footer. The panel reminds you once at 500 rows or 100 kB, warns at 80% and stops recording when full. A three-hour session with constant movement is about 1,080 rows and 92 kB.

Since 2.8 the addon estimates the time left. Every 10 seconds it samples the row and byte totals and keeps the last 10 minutes. With at least 2 minutes of samples and a positive rate, the estimate is the smaller of the rows left divided by the row rate and the bytes left before the footer reserve divided by the byte rate. The 80% warning, `/chronicle status` and the panel at 80% or more show the estimate and, in the warning and status, which limit is closer (`row limit` or `1 MB limit`). After combat ends with the recording at least 80% full, the addon suggests a Save & Reload, at most once every 5 minutes and not after a Save & Reload click.

`/chronicle start` on a character that already has a saved recording appends a new session; it never overwrites one. After the first start, recording resumes on reload and login until you use `/chronicle stop`. **Clear…** unlocks after you click **Save & Reload** and WoW writes that character’s buffer. An ordinary logout or reload that adds a session locks Clear again. The same rule applies to the slash command. Clearing requires confirmation and removes only the sessions already saved before this UI session. It preserves pending rows. The slash equivalent is `/chronicle clear confirm`. The character’s recording preference and panel position are separate SavedVariables.

### Load receipt

Since 2.8, when the addon loads a character with saved rows it first prints a receipt for the most recent saved session, `<character> · <HH:MM> · <N> rows saved`. The character comes from that session's header, `HH:MM` is the footer's `ended` in local time and `N` is the footer's row count. The previous hint about saved rows and Clear follows.

### Clear code

Since 2.8, `/chronicle clear <code>` clears the saved sessions without the Save & Reload lock. The code is an eight-digit hexadecimal hash of the exact `AlloyRouteRecording` string on disk:

```text
value = 0
for each UTF-8 byte b of the string: value = (value * 31 + b) mod 4294967291
code = value as 8 lowercase hex digits, zero-padded
```

`checkpoint_code` in `read_recording.py` computes it. The journal shows the code once every saved session in the file has been delivered. The addon hashes the string it loaded, before this UI session's rows are added, so a code read from an older save fails after another save is written, and a code from another character fails. Case, spaces and a hyphen inside the code are ignored. A matching code removes only the previously saved sessions, exactly like **Clear…**. Pending rows and the active recording continue. A wrong code leaves the save unchanged.

## Reader output

`read_recording.py` emits one JSON object per line: a `session` object for each session, then the events in order. Every event repeats `session_id`, `region`, `realm`, `character` and `player_guid`. Each object has `time` (UTC, ISO 8601), `ts` (Unix seconds) and `ts_ns`, a nanosecond timestamp that adds `seq` so Loki keeps rows in recorded order. Event types include `snapshot`, `zone_change`, `level_up`, `interaction`, `quest_accepted`, `quest_turned_in`, `gear_start`, `gear_swap`, `armor` and `combat`. Empty fields are omitted.

The companion orders recoverable events by the addon's sequence numbers within each closed session. It preserves sequence IDs across gaps. For a repeated ID it keeps the first row in file order. A clock reading outside the session is bounded by its start and end, and a backwards reading takes the previous event’s second. The sequence number orders events within the second. If fewer physical rows survive than the footer declares, recovery requires both the first and final sequence IDs. Missing observations remain gaps. The companion backs up the unmodified save and records the recovery counts before publishing. A different version of an already exported session is backed up for inspection, preserving the existing delivery receipts. A session that still fails validation is skipped: the companion publishes the independently closed sessions before and after it, and the backup's report names the damaged rows. A conflicting or damaged session keeps the journal's clear verdict at **Keep this save**.

The standalone reader uses strict validation by default. Pass `--recover-order` for the same ordering rules as the companion. In strict mode the reader exits with status 2 when:

- The Lua is malformed or cut short.
- A session has no footer.
- The footer's row count doesn't match.
- A row is missing or out of order.
- A field is malformed.
- The file holds a v1 route.

Import a v1 route from the tracker's **My map routes** page.
