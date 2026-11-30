# Set up Azeroth Chronicle

## Use the setup wizard on Mac or Windows

1. Download the repository with **Code → Download ZIP**, extract it to a folder you intend to keep, and open **Set Up Azeroth Chronicle.command** on Mac or **Set Up Azeroth Chronicle.cmd** on Windows. If Python 3.9 or newer is missing, the launcher offers its official installer. On Windows, reopen the launcher after installation if the terminal still has the old PATH.
2. In your browser, choose the WoW Forever folder and install the addon. If the folder picker is unavailable, paste the path to `_forever_`. Start WoW once if it has yet to create the `WTF` folder.
3. Follow the in-game steps and look for the character, time and row count from your save. The companion verifies that it archived the recording. **Finish with local recording** works without Docker or a Grafana account.
4. For Cloud, open Docker Desktop and choose **Connect Grafana Cloud**. Test your stack details and review the queue before **Start sending**. The wizard verifies logs, metrics and traces for the same recording. The dashboards and Battle.net portraits are optional.
5. On the last screen, choose **Start at login** if desired. The Mac login item or Windows current-user scheduled task takes effect at the next sign-in. Keep the extracted repo in place. On Mac, remove the item with `sh companion/install_service.sh --uninstall`. On Windows, open Task Scheduler and remove the **Azeroth Chronicle** task for your user.

Reopen the launcher to resume, or choose **Settings → Run setup checks** in the companion. Default private storage is `~/Library/Application Support/Azeroth Chronicle` on Mac and `%LOCALAPPDATA%\Azeroth Chronicle` on Windows. An existing companion on port 8096 keeps its own storage, settings and receipts. Restart older versions from their original checkout and storage before opening the wizard.

**Release smoke test with WoW:** On each platform, enable the installed addon, record a character, click **Save & Reload** and compare the in-game receipt with the wizard. For the Cloud path, verify the three delivery receipts and open the session in your stack. Sign out and back in to verify optional background startup.

The manual macOS walkthrough follows. For an offline trial, see [Try a local sample without WoW](#try-a-local-sample-without-wow).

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
3. Click **Save & Reload**. A normal `/reload` or logout also writes the recording. The addon resumes at the next login or reload until you use `/chronicle stop`. After the reload, chat shows a receipt such as `Morrow · 19:47 · 274 rows saved`.
4. In the journal, choose the character. **Latest save read** shows the same receipt and moves it from **Read** to **Archived** to **Delivered**. If the line differs from the one in game, the journal hasn't read that save yet. It shows the time of the last save it did read. Expand the session to see duration, gear changes and quest counts. This verifies the local recording even if delivery is pending.

At 80% full the addon also estimates the minutes left at your recent pace, and names the limit that is closer: 4,096 rows or 1 MB. When you leave combat above 80%, it reminds you that it's a good moment to Save & Reload.

## Connect Grafana Cloud

Start Docker with Compose v2.24.4 or later. In your Grafana Cloud stack’s OpenTelemetry connection details, find the HTTPS OTLP endpoint and numeric instance ID. Create a token scoped to this stack with `logs:write`, `metrics:write` and `traces:write`. All three signals use that token and endpoint.

| Companion field under Settings → Grafana Cloud | Value |
| --- | --- |
| Stack URL | The HTTPS address you use to open Grafana. The journal builds dashboard links from this address. |
| OpenTelemetry endpoint | The gateway URL from the stack, including its final `/otlp`. |
| OTLP instance ID | The numeric username from the stack’s OpenTelemetry connection details. |
| Logs, metrics and traces write token | The stack-scoped write token. Enter it directly in the local form. |

Click **Test connection** to check the values in the form before you save them. It checks local Alloy, then the Cloud endpoint, then authorization for each signal. It sends empty batches marked as a connection test, so no session is sent and nothing is stored. A saved token is only reused for the saved endpoint and instance ID. Then click **Save and start collector**. For an existing configuration, click **Start configured collector**. Once the journal shows **Alloy ready**, expand a session and check its three receipts. Starting the collector sends the queued recordings from the configured export directory. Simulations stay local unless you send one.

If a delivery fails, the exporter waits 10 seconds before resending, doubling up to 15 minutes. When Grafana Cloud or Alloy refuses a batch, for example because the logs are older than the stack accepts or the token lacks a scope, the session shows **Needs attention** with the reply. The exporter then waits six hours before resending. After you fix the cause, **Start configured collector** and **Retry now** in the session ledger resend straight away.

The exporter also sends its own `wow_companion_*` gauges once a minute: exported and pending sessions, retrying and refused deliveries, and the age of the oldest pending session. To be alerted when delivery stalls, import [`cloud/companion-alerts.yaml`](../cloud/companion-alerts.yaml) under **Alerting → Alert rules**.

The exporter container runs as your user, with a read-only filesystem. The companion passes your user and group IDs when it starts the collector. If you start the Compose project yourself on Linux, export `CHRONICLE_UID=$(id -u)` and `CHRONICLE_GID=$(id -g)` first. Make sure your user owns `.delivery` in the export directory.

For scripted provisioning, the repository includes a [Cloud access-policy helper](../cloud/create_access_policy.py). Run its `--help` for stack, domain and output options. Use `--env` to target the same private Cloud settings path as the companion.

To link delivered recordings to your Grafana Assistant Adventure Journal, set `ALLOYROUTE_ADVENTURE_PAGE` in the private Cloud settings file to the slug that follows `/pages/` in its URL. Expand a delivered real session and choose **Open in Adventure Journal**. The link opens the gameplay time range and passes the character, sitting and last recorded map to the page.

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

- **Restart the companion.** Open the checkout, set `client` again, then rerun the launch block in step 4 with the same paths. Leave the terminal running. With the login item installed, `sh companion/install_service.sh --status` shows whether it is running, and launchd restarts it if it stops. If the WoW drive is unplugged, the journal says so and resumes reading when the drive is mounted again.
- **Resume Cloud delivery.** Start Docker and choose **Start configured collector** if the collector is down. Keep the export directory intact, including the session files, journal database and `.delivery/delivery.sqlite`. The companion uses session identities and delivery checkpoints to skip previously acknowledged data.
- **Upgrade.** Update the checkout, restart the companion and choose **Start configured collector** to rebuild the exporter. Rerun the addon installer and reload the game to load the new recorder.
- **Free the in-game buffer.** The addon warns at 80% and stops at 4,096 data rows or 1,000,000 bytes. Click **Save & Reload**. Under **In-game recording**, the journal checks every session in the exact save it read. A rejected save, a conflict, a damaged session, a refusal, an unreviewed partial delivery or a pending delivery keeps the verdict at **Keep this save**. When it reads, for example, `Morrow · 7 of 7 sessions delivered`, click **Copy clear command** and paste the command into WoW chat. The command looks like `/chronicle clear 745aea08`. It clears only the save the journal checked, and recording continues. After another save the code no longer matches, so copy a fresh one. **Clear…** in game still works after a Save & Reload, without that check.
- **Back up the journal.** Copy the exports and their delivery receipts together, so a restore doesn't send delivered sessions again. The backup also keeps the archived saves. It's safe to run while the companion and collector are running.

  ```sh
  python3 companion/backup.py create --export-dir "$runtime/exports" --to "$HOME/Azeroth Chronicle backup"
  ```

  To restore, stop the companion and collector, then restore into a new export directory and start them with that directory. Restoring checks every file against the backup manifest first.

  ```sh
  python3 companion/backup.py restore --from "$HOME/Azeroth Chronicle backup" --export-dir "$runtime/exports-restored"
  ```

## Try a local sample without WoW

Install Python 3.9 or later and Lua 5.1 or LuaJIT. On macOS with Homebrew, `brew install luajit` supplies the simulator runtime. If you have not cloned the repository yet, use the clone command above. From the repository root, start a second journal in a temporary directory on a free port. The empty client path and separate export folder keep this exercise independent of your real saves.

```sh
demo=$(mktemp -d)
AZEROTH_CHRONICLE_CLOUD_ENV="$demo/cloud.env" python3 companion/watch_recordings.py \
  --port 8097 --client "$demo/client" --export-dir "$demo/exports"
```

Open the [demo journal](http://127.0.0.1:8097), select **Simulated → Equipment changes → Generate recording**, and inspect the new entry. Starting armour is 42 and final armour is 20. **Forsaken journey** runs three hours of fictional gameplay on a simulated clock. Simulations stay in a local `simulated` folder, so a running collector doesn't send them. To send one to Grafana Cloud, expand it and choose **Send to Grafana Cloud**. Stop the demo with Ctrl-C. Both sources exercise the same Lua recorder and companion reader.

## Recover a recording

The companion keeps local copies so a missed or damaged save can be recovered. All copies are private to your user.

- **Healthy saves.** The exact bytes of the last 20 distinct saves of each character go in `.save-history` under your export directory. All characters together are capped at 200 MB, and the newest copy of each save is always kept.
- **WoW's backup save.** The companion also reads `AlloyRoute.lua.bak`, which WoW keeps from the previous write. A session found only there joins the delivery queue once. For example, this happens after two quick reloads and an in-game clear between scans. A different version of a known session stays local for inspection.
- **Rejected or repaired saves.** The companion repairs row order within a closed session. If one session in a save is damaged, it exports the sessions around it that verify, and names the damaged rows. Each rejected or repaired save keeps one `.lua` copy in `.rejected-saves`, with a text report.

To recover sessions, open **Settings → Recover from an archived save**. Click **List archived saves**, choose one and click **Preview**. The preview counts new, delivered, pending, conflicting and damaged sessions, for example `2 new, 5 already delivered, 1 conflict`. Then choose **Recover 2 new sessions**. Running the same recovery again finds zero new sessions.

The session ledger also explains gaps between sessions. It shows when recording was stopped, when the buffer filled, when a save was rejected (with a link to preview its recovery), and when the cause is unknown. A gap after an ordinary reload or logout just means you weren't playing.

To inspect a backup offline, run the following from the checkout, using the path shown in the journal. The output is a separate local file. Keep the original backup for any further repairs.

```sh
python3 companion/read_recording.py --recover-order "/path/from/the/journal.lua" -o "$HOME/recovered-recording.jsonl"
```

If validation still fails, the command reports the reason. An incomplete file may require another save or manual recovery. [Row recovery rules](../companion/FORMAT.md#reader-output)

## Troubleshooting

| What you see | What to check |
| --- | --- |
| No new session | The journal says whether the drive is disconnected, the folder isn't a WoW installation, or there are no saves yet. Confirm **Real character**, the selected client directory and that recording started on that character. Save and reload. From the repo root, `sh companion/find_saves.sh "$client"` lists the addon saves on macOS. |
| The same save is read again | Already-known sessions are expected. Preserve the session files and delivery database when moving the installation. |
| Delivery pending or retrying | Expand the session for the affected signal to see the reply and next attempt. Run **Test connection** in Cloud settings. Check Docker, the endpoint suffix, instance ID and token scopes. |
| Needs attention | Grafana Cloud or Alloy refused the batch, or accepted only part of it. Logs older than the stack’s ingestion limit can’t be sent. A rejected token shows one message under the collector status. Fix the cause, then click **Retry now**. For a partial delivery, the full record stays in the local export. Check the reason, then choose **Mark reviewed**. |
| Delivery uncertain | The exporter stopped or lost the reply while sending. It resends the identical batch, with the same timestamps and IDs. The ledger notes whether the resend matched. |
| Dashboard is empty | Check the stack, data sources, selected character, session and time range. Open the session from the journal to include the export time. |
| No portrait | Portraits are optional. In **Settings → Battle.net portraits**, enter your application client ID and secret. Select a real character with published media. The companion checks the returned character ID and displays a still portrait when available. |
| Port 8096 is in use | Open the existing journal first. To run a separate trial, use the isolated demo command above. |

[Architecture and payloads](../ARCHITECTURE.md) · [Save format and offline reader](../companion/FORMAT.md) · [Local profile tracker](local-profile-tracker.md)
