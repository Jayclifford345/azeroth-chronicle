---
name: setup-azeroth-chronicle
description: Set up, restart, upgrade or verify the Azeroth Chronicle WoW Forever addon, local companion and Grafana Cloud delivery. Use for first recordings, isolated demos, missing saves and pending delivery.
---

# Set up Azeroth Chronicle

Use the [player setup guide](../../../docs/setup.md) for commands and UI labels. Run commands from this repository’s root. The [architecture reference](../../../ARCHITECTURE.md) shows which component owns each signal.

## Choose the runtime

- **Existing installation.** Check the loopback journal at `http://127.0.0.1:8096/` and its `/status` endpoint first. Inspect only the fields you need. Identify the current watcher or service, its export directory, the private Cloud env file path and the configured client. Reuse those paths and its service manager. The saved client setting and mode persist across restarts.
- **First real recording.** Follow the install and first-session sections of the guide. Install beneath the actual `_forever_` client. The game owns writes to its per-character SavedVariables. An in-game reload or logout supplies the first checkpoint. If the player has yet to save, report the specific remaining in-game action.
- **Demo or unattended setup check.** Follow the isolated demo section with an empty client path, fresh export directory and free port. Local receipt status can remain pending. Starting the collector from a demo can reconfigure the shared Compose project `wow-route-cloud` and send fictional records to the live destination. Keep it off for local tests.

## Connect and verify

1. For Cloud setup, check the intended destination before starting the collector. Use one stack-scoped OTLP write credential for logs, metrics and traces. Enter secrets through local Settings or an authorized secret manager. Run **Test connection** before starting the collector. It sends empty batches only, so it adds no data to the stack. Keep real saves, credentials, runtime files and raw status responses out of commits and chat.
2. Offer `companion/install_service.sh` only when the player wants the journal to start at login. It installs a per-user launchd agent. For upgrades, restart the reader and rebuild the exporter before installing the updated addon. Keep the existing session files and delivery database together. Reuse installed dashboards by UID (`wow-character-gear` and `wow-chronicle-progression`). Fetch the current dashboard revision before applying any requested update.
3. Verify the local read from **Latest save read** and the selected session. Check the log, metric and trace receipts independently. A legacy log receipt can say **Read before OTLP migration**. If delivery is pending, inspect the affected signal and collector status while preserving checkpoints. **Needs attention** means Cloud or Alloy refused the batch. Report the reply shown and use **Retry now** after the cause is fixed. Before the player clears the in-game recording, confirm that **In-game recording** gives a safe verdict, and have them paste its **Copy clear command** into WoW. For a missed or damaged save, use **Recover from an archived save** and report the preview counts before recovering. Recommend `companion/backup.py create` before moving or reinstalling, so the session files and receipts stay together.
4. When asked to verify Cloud delivery, query the intended stack. Look up the session’s log records and trace at gameplay time and the character’s metrics at export time. Pet names, gear names and session IDs belong in event details rather than new metric labels. For a claim that *everything* arrived, compare each saved session with returned rows, spans and metric samples. A readiness check alone proves only that Alloy is running.

Report which runtime you used, what you verified locally and in Cloud, and any step that still requires the player or stack owner.
