# Local profile tracker and Forsaken atlas

Run these commands from the repository root. This optional roster polls the Battle.net Profile API. The gameplay recorder and Cloud companion run independently.

Start the tracker and the local observability stack with Docker Compose.

```sh
docker compose -f docker-compose.yml -f docker-compose.coda.yml up -d --build
```

1. For live profiles, set `BLIZZARD_CLIENT_ID` and `BLIZZARD_CLIENT_SECRET` in a local `.env` file and rerun the startup command. The simulated journey and addon reader work without these credentials. Open the [character roster](http://localhost:8095), enter the character’s first name and surname, choose the region, and select **Start tracking**. Public profiles generally appear after the first logout at level 10 or above.
2. Once the first sync completes, select **View history** on the character card. The [Grafana dashboard](http://localhost:3000/d/wow-progression/character-progression) also lets you select the region and character. Allow a minute or two for backend startup and the first telemetry batches.
3. Add other characters to the same roster. **Stop tracking** removes a character from the roster and ends polling for that character. Previously recorded telemetry remains available for the backends’ retention periods.

The tracker, Grafana, and [Alloy](http://localhost:12345) bind to localhost. Override `TRACKER_PORT`, `GRAFANA_PORT`, or `ALLOY_PORT` in a local `.env` file if those ports are in use. Use the same Compose files when stopping the stack:

```sh
docker compose -f docker-compose.yml -f docker-compose.coda.yml down
```

For a fresh local deployment using Docker Hardened Images for Grafana, Prometheus and Tempo, sign in with `docker login dhi.io`. With Compose 2.24.4 or later, run `docker compose -p wow-hardened -f docker-compose.yml -f docker-compose.coda.yml -f docker-compose.hardened.yml up -d` and use the same project and files when stopping. The separate Cloud collector uses public Alloy and Python base images.

The roster, last observed values, and backend data use Docker volumes and survive ordinary restarts.

## Character data

The tracker uses the Battle.net Profile API for live profile lookups. It caches an application token until shortly before expiry and requests the profile summary and achievements from the regional Forever namespace. A missing item level appears as a dash. A failed lookup preserves the last successful sync time and retries at the next scheduled poll. `POLL_SECONDS` controls the polling interval (default 900, minimum 60). [Battle.net developer portal](https://develop.battle.net/) · [Forever endpoint examples](https://mhuijskens.com/WoWForever/Api/)

## Follow a poll through Alloy

| Signal | What to look for in Grafana |
| --- | --- |
| Metrics · Prometheus | The dashboard charts `wow_character_level`, `wow_character_item_level`, and `wow_character_achievements`. Each series carries the character slug and region. |
| Logs · Loki | **Progression events** shows the first observation, individual changes with old and new values, and lookup failures or recoveries. Expand a line and select **Tempo** beside the trace field to open the poll that produced it. |
| Traces · Tempo | In Explore, search `{ resource.service.name = "wow-character-tracker" }`. A `character.poll` trace contains a child span for each Blizzard request. Unchanged profiles still produce a poll trace. |
| Profiles · Pyroscope | In Explore, select Pyroscope and the `wow-character-tracker` service. The flame graph samples the Python tracker, including time spent waiting on network and worker threads. Profiling starts with the first tracked character. |

The tracker sends metrics, logs, and traces to Alloy over OTLP/gRPC. Its Python profiling SDK sends profiles to Alloy’s Pyroscope receiver. Alloy forwards the four signals to their respective backends.

## Optional local Forsaken atlas

Follow the [isolated demo setup](setup.md#try-a-local-sample-without-wow) and generate the three-hour journey. Set `ALLOYROUTE_EXPORT_DIR` in the tracker’s shell to that demo’s absolute export directory and rerun the Compose startup command. Open the [local journey dashboard](http://localhost:8095/journey/dashboard) with the optional stack running. The companion also writes an illustrative replay for this local dashboard. It shows a map, chapter traces and a quest journal. Its synthetic kill counts and rewards belong to the example. The route follows quests in Deathknell, Brill, Solliden Farmstead and Agamand Mills. [Wowhead quest sequence](https://www.wowhead.com/classic/guide/quests/horde-reputation-quests-leveling)
