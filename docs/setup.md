# Set up Azeroth Chronicle

This walkthrough takes you from a fresh checkout to a saved WoW Forever session on macOS. You can stop after the local journal works. Docker and Grafana Cloud are needed only for Cloud delivery. For an offline trial, skip to [Try a local sample without WoW](#try-a-local-sample-without-wow).

## Install the addon and start the journal

1. Install Python 3.9 or later and locate your WoW installation. The client directory you need is named `_forever_` and contains `Interface` and `WTF` after the game has run.
2. Clone the repository. If you already have a checkout, open a terminal in that directory and continue with step 3.

   ```sh
   git clone https://github.com/Jayclifford345/azeroth-chronicle.git
   cd azeroth-chronicle
   ```

3. Replace the example path with your actual client directory. Run the installer from the repository root.

   ```sh
   client="/path/to/World of Warcraft/_forever_"
   sh companion/install_addon.sh "$client"
   ```

   Look for `Installed Azeroth Chronicle` and the destination. The in-game name is **Azeroth Chronicle**. The on-disk folder is `Interface/AddOns/AlloyRoute`, which preserves compatibility with existing saves.

4. For a fresh setup, start the journal with private storage outside the checkout. If you are returning to an existing installation, use its original export directory and Cloud settings file. An already running journal is available at the same address.

   ```sh
   runtime="$HOME/Library/Application Support/Azeroth Chronicle"
   mkdir -p -m 700 "$runtime"
   export AZEROTH_CHRONICLE_CLOUD_ENV="$runtime/cloud.env"
   python3 companion/watch_recordings.py --client "$client" --export-dir "$runtime/exports"
   ```

   To start the journal at every login instead of keeping a terminal open, install the macOS login item. Use the same client path. It runs the command above, restarts the journal if it stops, and writes its output to `companion.log` in the same private folder. Remove it with `sh companion/install_service.sh --uninstall`.

   ```sh
   sh companion/install_service.sh --client "$client"
   ```

   If the journal then finds no saves on an external drive, open **System Settings → Privacy & Security → Files and Folders**. Allow the Python interpreter named in `~/Library/LaunchAgents/com.azeroth-chronicle.companion.plist` to access removable volumes.

5. Open the [companion journal](http://127.0.0.1:8096). Select **Real character**. Under **Settings → Real character**, check the client directory and click **Save capture settings** if you changed it. The default scan interval is five seconds. A saved client setting takes precedence over the command-line default.

## Record the first session

1. Enable **Azeroth Chronicle** on the character selection screen. Enter the world and click **Start recording** or type `/chronicle start`.
2. Move, complete a quest or change a piece of gear. If you have an active combat pet, the addon samples its name, family, level, health, resource and armour when those values are available.
3. Click **Save & Reload**. A normal `/reload` or logout also writes the recording. The addon resumes at the next login or reload until you use `/chronicle stop`.
4. In the journal, choose the character and look under **Latest save read** for a new session. Expand its entry to see duration, gear changes and quest counts. This verifies the local recording even if delivery is pending.

## Connect Grafana Cloud

Start Docker with Compose v2.24.4 or later. In your Grafana Cloud stack’s OpenTelemetry connection details, find the HTTPS OTLP endpoint and numeric instance ID. Create a token scoped to this stack with `logs:write`, `metrics:write` and `traces:write`. All three signals use that token and endpoint.

| Companion field under Settings → Grafana Cloud | Value |
| --- | --- |
| Stack URL | The HTTPS address you use to open Grafana. The journal builds dashboard links from this address. |
| OpenTelemetry endpoint | The gateway URL from the stack, including its final `/otlp`. |
| OTLP instance ID | The numeric username from the stack’s OpenTelemetry connection details. |
| Logs, metrics and traces write token | The stack-scoped write token. Enter it directly in the local form. |

Click **Test connection** to send an empty batch of each signal straight to the saved endpoint. The result names any signal whose token, scope or endpoint is wrong. Nothing is stored. Then click **Save and start collector**. For an existing configuration, click **Start configured collector**. Once the journal shows **Alloy ready**, expand a session and check its three receipts. Starting the collector sends queued recordings from the configured export directory, including any simulations saved there.

If a delivery fails, the exporter waits 10 seconds before resending, doubling up to 15 minutes. When Grafana Cloud or Alloy refuses a batch, for example because the logs are older than the stack accepts or the token lacks a scope, the session shows **Needs attention** with the reply. The exporter then waits six hours before resending. After you fix the cause, **Start configured collector** and **Retry now** in the session ledger resend straight away.

The exporter also sends its own `wow_companion_*` gauges once a minute: exported and pending sessions, retrying and refused deliveries, and the age of the oldest pending session. To be alerted when delivery stalls, import [`cloud/companion-alerts.yaml`](../cloud/companion-alerts.yaml) under **Alerting → Alert rules**.

The exporter container runs as your user, with a read-only filesystem. The companion passes your user and group IDs when it starts the collector. If you start the Compose project yourself on Linux, export `CHRONICLE_UID=$(id -u)` and `CHRONICLE_GID=$(id -g)` first. Make sure your user owns `.delivery` in the export directory.

For scripted provisioning, the repository includes a [Cloud access-policy helper](../cloud/create_access_policy.py). Run its `--help` for stack, domain and output options. Use `--env` to target the same private Cloud settings path as the companion.

## Open the dashboards and verify delivery

On macOS with Homebrew, install the Grafana CLI with `brew install grafana/grafana/gcx`. Sign into the intended stack using a Grafana account with dashboard-write access. Run these commands from the repository root. You can reuse an existing context by setting `context` to its name and skipping login.

```sh
context=chronicle
gcx login "$context" --cloud --oauth
gcx --context "$context" dashboards create --api-version dashboard.grafana.app/v1beta1 -f cloud/gear-dashboard.json
gcx --context "$context" dashboards create --api-version dashboard.grafana.app/v1beta1 -f cloud/progression-dashboard.json
```

Create each dashboard once. On subsequent runs, open **Azeroth Chronicle · Journey** and **Azeroth Chronicle · Progression** in Grafana. Choose your Cloud Loki, Prometheus and Tempo data sources in the dashboard selectors if their names differ from the defaults.

In the companion, expand the session and click **View session**. Match a recorded event such as a gear swap to the Journey table, then choose **Open trace** to inspect that session’s spans. Check **Armour at export** for a metrics sample when armour was readable. Logs and traces use gameplay time. Checkpoint metrics use export time. The gameplay-time charts for health, resources, experience, copper, pet health and combat damage read the logs, so they follow play even after a backlog is exported at once. The **Journey** and **Progression** links at the top of each dashboard keep the selected character and time range. **View session** includes both in the time range. These checks verify that the records are queryable in Cloud.

## Restart, upgrade and free space

- **Restart the companion.** Open the checkout, set `client` again, then rerun the launch block in step 4 with the same paths. Leave the terminal running. If your machine already starts the companion as a service, use that service and open the existing journal.
- **Resume Cloud delivery.** Start Docker and choose **Start configured collector** if the collector is down. Keep the export directory intact, including the session files, journal database and `.delivery/delivery.sqlite`. The companion uses session identities and delivery checkpoints to skip previously acknowledged data.
- **Upgrade.** Update the checkout, restart the companion and choose **Start configured collector** to rebuild the exporter. Rerun the addon installer and reload the game to load the new recorder.
- **Free the in-game buffer.** The addon warns at 80% and stops at 4,096 data rows or 1,000,000 bytes. Click **Save & Reload**. Under **In-game recording**, the journal shows how full the character’s save is and whether every saved session has been exported and delivered. When it says you can clear, choose **Clear…** in game and confirm. Clearing is manual. Recording continues, and WoW persists the clear on the next reload or logout.

## Try a local sample without WoW

Install Python 3.9 or later and Lua 5.1 or LuaJIT. On macOS with Homebrew, `brew install luajit` supplies the simulator runtime. If you have not cloned the repository yet, use the clone command above. From the repository root, start a second journal in a temporary directory on a free port. The empty client path and separate export folder keep this exercise independent of your real saves.

```sh
demo=$(mktemp -d)
AZEROTH_CHRONICLE_CLOUD_ENV="$demo/cloud.env" python3 companion/watch_recordings.py \
  --port 8097 --client "$demo/client" --export-dir "$demo/exports"
```

Open the [demo journal](http://127.0.0.1:8097), select **Simulated → Equipment changes → Generate recording**, and inspect the new entry. Starting armour is 42 and final armour is 20. **Forsaken journey** runs three hours of fictional gameplay on a simulated clock. Leave the collector off for this local trial. Stop the demo with Ctrl-C. Both sources exercise the same Lua recorder and companion reader.

## Recover a recording

The companion automatically repairs row order within a closed session and keeps the exact original whenever it repairs or rejects a save. **Latest save read** shows the export, and the reader status gives the backup path. Each distinct save has one private `.lua` copy in `.rejected-saves` under your export directory, with a matching text report. Backups stay on your machine across reloads and restarts.

To inspect a backup offline, run the following from the checkout, using the path shown in the journal. The output is a separate local file. Keep the original backup for any further repairs.

```sh
python3 companion/read_recording.py --recover-order "/path/from/the/journal.lua" -o "$HOME/recovered-recording.jsonl"
```

If validation still fails, the command reports the reason. An incomplete file may require another save or manual recovery. [Row recovery rules](../companion/FORMAT.md#reader-output)

## Troubleshooting

| What you see | What to check |
| --- | --- |
| No new session | Confirm **Real character**, the selected client directory and that recording started on that character. Save and reload. From the repo root, `sh companion/find_saves.sh "$client"` lists the addon saves on macOS. |
| The same save is read again | Already-known sessions are expected. Preserve the session files and delivery database when moving the installation. |
| Delivery pending or retrying | Expand the session for the affected signal to see the reply and next attempt. Run **Test connection** in Cloud settings. Check Docker, the endpoint suffix, instance ID and token scopes. |
| Needs attention | Grafana Cloud or Alloy refused the batch. Logs older than the stack’s ingestion limit can’t be sent. Fix the cause, then click **Retry now**. |
| Dashboard is empty | Check the stack, data sources, selected character, session and time range. Open the session from the journal to include the export time. |
| No portrait | Portraits are optional. In **Settings → Battle.net portraits**, enter your application client ID and secret. Select a real character with published media. The companion checks the returned character ID and displays a still portrait when available. |
| Port 8096 is in use | Open the existing journal first. To run a separate trial, use the isolated demo command above. |

[Architecture and payloads](../ARCHITECTURE.md) · [Save format and offline reader](../companion/FORMAT.md) · [Local profile tracker](local-profile-tracker.md)
