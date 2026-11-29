# Azeroth Chronicle · from gameplay to Grafana

The Lua addon captures what the game exposes. The companion runs outside WoW and turns the saved recording into telemetry. Selecting a mode changes who supplies the game events. Both modes use the same Lua recorder, file format, exporter and dashboards.

```mermaid
flowchart TD
    W["Your character in WoW"] --> A["Azeroth Chronicle Lua addon"]
    S["Companion simulator with mock WoW APIs"] --> A
    A --> F["Completed per-character SavedVariables"]
    F --> R["Companion validates the save and writes one JSONL file per session"]
    R --> E["Companion builds OpenTelemetry logs, metrics and traces"]
    O --> LK["Cloud Loki"]
    E --> O["Alloy OTLP receiver"]
    O --> M["Cloud Metrics"]
    O --> T["Cloud Tempo"]
    R --> J["Local journal: last read, new rows and known sessions"]
    O --> D["OTLP batch receipts in SQLite"]
    J --> UI["Companion field notes"]
    D --> UI
    LK --> G["Grafana dashboard and Explore"]
    M --> G
    T --> G
```

## One session, three views

These are the synthetic observations in the [gear test session](companion/simulation/gear.lua). Times are UTC. The names and IDs are test data.

| Time | What happened | What Grafana shows |
| --- | --- | --- |
| 14:13:20 | Recording starts with Training Vest equipped and 42 armour | Starting equipment shows Chest → Training Vest and the other 18 slots. The armour chart starts at 42. |
| 14:14:20 | The player equips Reinforced Vest | Equipment changes shows Chest, Training Vest → Reinforced Vest. The character sheet now reads 55. |
| 14:15:20 | The character sheet changes to 60 without a swap | The chart rises to 60. The equipment table has no new entry. |
| 14:16:20 | The player takes off the vest | Chest changes from Reinforced Vest to Empty. Armour falls to 20. |
| 14:16:50 | The player logs out | WoW writes the completed recording, including the final reading of 20. |

**Starting gear** is the equipment present when you typed `/chronicle start`. **Total armour** is the effective value on the character sheet, including bonuses. The addon reads it at the start, on equipment and character-stat events, at regular ten-second checks and at save/stop. It records changes and boundary readings. Restricted readings are omitted. A gap between sessions represents time outside the recording.

## What each component handles

**1. WoW writes a per-character save.** The addon uses its own `AlloyRouteRecording` string. A semicolon separates records, a pipe separates fields, and text uses percent encoding. These are four selected rows from the example save, shown on separate lines for readability.

```text
b|1790000000|5|Chest|1001|Training%20Vest
a|1790000000|20|42
c|1790000060|22|Chest|1001|Training%20Vest|1002|Reinforced%20Vest
a|1790000060|23|55
```

The first field identifies starting gear (`b`), an equipment change (`c`), or effective armour (`a`). The next two fields give Unix seconds and the sequence within the session. The header identifies the character and session. The footer gives its end time and row count. The same file can hold multiple sessions. [Full recording format](companion/FORMAT.md)

**2. The reader converts the save to JSON Lines.** By default, every five seconds the watcher checks `_forever_/WTF/Account/*/*/*/SavedVariables/AlloyRoute.lua`. It parses the saved text as data, checks event order and footer counts, and retries incomplete saves. It publishes a complete file into `exports/` for each session. Reading the same session again leaves its file intact. The vest swap becomes this JSON object, formatted here for readability.

```json
{
  "type": "gear_swap",
  "time": "2026-09-21T14:14:20Z",
  "ts": 1790000060,
  "seq": 22,
  "ts_ns": "1790000060000000022",
  "session_id": "6ab13b809e37",
  "region": "eu",
  "realm": "Fixture",
  "character": "AlloyGearDemo",
  "player_guid": "Player-Test-Gear",
  "slot": "Chest",
  "previous_item_id": 1001,
  "previous_item_name": "Training Vest",
  "item_id": 1002,
  "item_name": "Reinforced Vest"
}
```

**3. The companion sends log records to Alloy at `/v1/logs`.** Each record carries the original JSON line as its string body and its gameplay timestamp in `timeUnixNano`. The resource has `service.name=wow-alloyroute`. Log attributes include region, realm, character, type, source and session ID. Alloy forwards all three signals to the configured Cloud OTLP gateway. Cloud stores logs in Loki with the service name as a stream label and the log attributes as structured metadata.

A log record inside `resourceLogs[].scopeLogs[].logRecords[]` looks like this (body abbreviated).

```json
{
  "timeUnixNano": "1790000000000000001",
  "body": {"stringValue": "{\"type\":\"gear_swap\",\"slot\":\"Wrists\"}"},
  "attributes": [{"key": "type", "value": {"stringValue": "gear_swap"}}]
}
```

**4. Grafana queries the saved observations.** Choose a region, realm and character. The dashboard reads `gear_start` for the starting slots, `gear_swap` for the change table and `armor` for the chart. Paste a session ID from either table to isolate one recording. Include its start in the time picker to see the opening equipment. The Loki panels read up to 5,000 records per query. For a long history, narrow the date range or select one session.

For example, this Explore query retrieves the vest swaps from the test character. Open any line to see the full JSON payload.

```logql
{service_name="wow-alloyroute",region="eu",realm="Fixture",character="AlloyGearDemo"} | type="gear_swap"
```

## What happens to one saved session

```mermaid
sequenceDiagram
    participant W as WoW or simulator
    participant C as Companion
    participant A as Grafana Alloy
    participant G as Grafana Cloud
    W->>C: Completed save after reload or logout
    C->>C: Validate footer and publish session JSONL
    C->>A: POST /v1/logs with gameplay timestamps
    A->>G: Forward logs through OTLP to Cloud Logs
    C->>A: POST /v1/traces with timestamped session spans
    A->>G: Export spans to Tempo
    C->>A: POST /v1/metrics with session gauges
    A->>G: Export gauges to Cloud Metrics
    A-->>C: Acknowledge each native signal batch
    C->>C: Save delivery progress in SQLite
```

**Metrics.** Cloud Metrics enforces a historical ingestion window. The companion summarizes the complete session at export time so that a long play session still contributes all its observations. The following is one point from the gear example’s decoded OTLP metric payload. At this export the starting, lowest and highest armour gauges are 42, 20 and 60. The final armour gauge is 20. The gameplay-time chart in Loki shows exactly when each change occurred.

```json
{"name":"wow_addon_checkpoint_armor","gauge":{"dataPoints":[{
  "timeUnixNano":"1790000220000000000","asInt":"20",
  "attributes":[{"key":"region","value":{"stringValue":"eu"}},
                {"key":"realm","value":{"stringValue":"Fixture"}},
                {"key":"character","value":{"stringValue":"AlloyGearDemo"}}]
}]}}
```

**Traces.** The companion turns intervals into spans and attaches point observations as events. The `wow.session` root covers gameplay time. Each contiguous visit to a recorded zone gets a span. Moving within the zone adds coordinate samples. Returning to a zone starts a new visit. The companion nests a combat span inside its visit when both boundaries fit there. A fight that crosses a zone boundary sits under the session.

An accepted quest opens a span. Its turn-in closes it. If the recording ends first, the span carries `wow.quest_end=session_end`, so the displayed duration covers only the observed interval. A turn-in whose acceptance predates the session remains a timestamped event. Long visits group observations into batches of up to 64 events to preserve their detail.

This excerpt shows the zone span containing the vest swap in the gear example.

```json
{"name":"Visit · Test zone","traceId":"05df16880983eb29a3157c66d10fbf47",
 "spanId":"fd01658a3c92effd","parentSpanId":"d03e6e8657117d74",
 "events":[{"name":"equipment.change","timeUnixNano":"1790000060000000022",
 "attributes":[{"key":"wow.slot","value":{"stringValue":"Chest"}},
               {"key":"wow.item_id","value":{"intValue":"1002"}}]}]}
```

Upgrading rebuilds the activity traces from local JSONL exports with versioned trace IDs. Previous Tempo links remain valid for the stack’s retention period. The dashboard and companion open the new traces. Logs and metrics keep their existing delivery checkpoints.

**Active pets.** A pet change or a ten-second character checkpoint samples the player's active pet. The addon writes a row when the readable attributes or pet identity change. For example, this fictional SavedVariables row reports 54 of 80 health and 30 of 100 focus.

```text
p|1790000010|7|changed|Fern|Wolf|7|54|80|FOCUS|30|100|12
```

The companion decodes it into a `pet_snapshot` log and a `pet.snapshot` trace event at gameplay time. The journal displays the latest observation for the selected session. At export, the companion emits `wow_addon_checkpoint_pet_health` and the other available gauges with the same character, realm and region labels as the player's health. A pet disappearing produces a presence gauge of zero. An unavailable health reading stays empty.

**Combat and quests.** Entering or leaving combat creates a `combat` log with the state, game time and available map coordinates. The corresponding trace events are `combat.entered` and `combat.left`. Recording can start during combat or stop before it ends. The exporter counts observed entries and clips observed combat time to the recording. Quest records become `quest.accepted` and `quest.turned_in` trace events, with IDs, titles, NPC details and reported rewards when available. The dashboard’s **Combat and quest journal** puts both activities in gameplay order. Open the session trace to see them alongside `map.position` events. Saved coordinates are in hundredths of a map percent.

The companion writes immutable JSONL files and keeps separate delivery progress for native metrics and traces. Its acknowledgements identify successful requests to the local collector. Grafana queries show what the remote backends actually retained. Logs and traces keep their gameplay timestamps, so their maximum accepted age and retention depend on the stack. [Signal exporter](companion/export_signals.py) · [Alloy configuration](cloud/config.alloy)

## Save limits and retention

The addon stops at 4,096 data rows or 1,000,000 bytes and warns at 80%. **Clear…** unlocks after you click **Save & Reload** and WoW writes that character’s buffer. An ordinary logout or reload that adds a session locks Clear again. The same rule applies to the slash command. Confirm delivery before clearing the character’s buffer. Local exports and Cloud history survive clearing the in-game recording. Older saves retain the fields their addon version captured. The optional Battle.net profile tracker polls public profiles independently. The optional local atlas consumes a replay generated by the companion simulator.

## Following a quest across reloads

The recorder writes the quest ID and objective index on each observed change. A second session starts with its own baseline. For example, these three synthetic rows record one objective before and after a reload. Sequence numbers restart in the new session.

```text
o|1790000100|32|change|380|1|Night%20web%20spiders|1|2|0
o|1790000110|28|baseline|380|1|Night%20web%20spiders|1|2|0
o|1790000140|30|change|380|1|Night%20web%20spiders|2|2|1
```

Journey displays those readings alongside combat, receipts and equipment. A loot receipt confirms that the player received an item. Equipping it later produces a separate gear swap. Progression displays observed XP gain, XP per hour, signed net copper, profession and skill ranks and faction reputation. XP across a single level boundary uses the previous level’s XP maximum. An ambiguous jump leaves the XP measure empty.

## Reading the companion's receipts

The **Latest save read** card reports local wall-clock time, the character’s gameplay end time and the numbers of new sessions, new events and known sessions. The reader stores this report and session summaries in `exports/.journal.sqlite`. Reopening a save verifies the immutable files and reports zero new records. Older exports acquire summaries on first use. Their source stays unknown until the reader observes the save.

A failed batch backs off per session and signal, from 10 seconds to 15 minutes, and honours `Retry-After`. A 4xx refusal other than 408 or 429 is marked as needing attention, keeps the collector’s reply with token-like text redacted, and waits six hours. The companion writes `.delivery/retry-now` when the Cloud settings change or you click **Retry now**, which clears every wait on the next pass. Once a minute the exporter also sends unlabelled `wow_companion_*` gauges under `service.name=wow-alloyroute-companion`: exported and pending sessions, retrying and refused deliveries, the age of the oldest pending export and the last acknowledgement time. [`cloud/companion-alerts.yaml`](cloud/companion-alerts.yaml) alerts on them.

The watcher also records each character save’s current size and session list, its checkpoint code, and whether it was rejected, damaged or in conflict. The journal compares this with the delivery receipts and gives a per-character verdict. A rejected save, conflict, damaged session, refusal, unreviewed partial acceptance or pending delivery blocks it. Only a safe verdict shows `/chronicle clear <code>`. The code is a hash of the exact recording string the journal read. The addon computes the same hash over the save it loaded, so a code from an older save or another character does not match. The companion never writes to WoW's files.

**Saves kept locally.** Healthy saves are archived by content hash in `.save-history`: 20 per character save, 200 MB in all, and always the newest. The watcher also reads WoW's `AlloyRoute.lua.bak`. A session found only there is published once, a byte-identical one is skipped, and a different version of a known session is kept as a conflict without blocking the other sessions. If one session in a save fails validation, the companion publishes the independently closed sessions around it and keeps the original with the damaged rows named. The standalone reader stays strict.

**Partial and uncertain deliveries.** A reply with OTLP `partialSuccess` advances the checkpoint, so accepted records aren't resent. The batch, rejected count and reason are kept in the delivery database, and the session needs attention until someone reviews it. Before each send the exporter records the batch identity and payload digest. A timeout, a reset connection, or a restart with a send still marked in flight makes that batch *uncertain*. It is resent with identical contents, including the original metric timestamp. The ledger then records whether the resend matched. A refused connection or an HTTP reply is not uncertain.

**Session summaries.** One `session_summary` log record per session sits at its gameplay end. It carries the level-up-aware XP gain, XP per hour, net copper and the other session totals, so Progression plots a backlog on the days it was played. If a stack refuses a summary, the refusal is recorded without holding the session.

**Simulations** are written to `simulated/` under the export directory. The exporter reads only top-level files, so a simulation reaches Cloud only when you choose **Send to Grafana Cloud**.




The worker resumes each immutable JSONL file at its acknowledged log byte offset. On upgrade it also reads the previous Alloy file positions and the persisted offsets in the delivery database. Completed legacy files are skipped. New OTLP batches advance their checkpoint only after a successful response. A lost acknowledgement can cause a retry. The journal distinguishes legacy file reads from OTLP acknowledgements.
