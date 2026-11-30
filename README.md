# Azeroth Chronicle

![An explorer and a wolf follow a mountain trail in an illustrated field journal.](docs/images/azeroth-chronicle.jpg)

Turn a **WoW Forever** play session into a field journal. See what you wore when you set out, where you travelled, which quests you turned in and how your pet’s health changed along the way.

The addon records observations in your character’s save. When you reload or log out, the companion reads the completed session on your machine. You can browse it locally or send logs, metrics and traces through Grafana Alloy to your own Grafana Cloud stack.

## Set up your first recording

1. **Open the setup wizard.** On GitHub, choose **Code → Download ZIP** and extract it to a folder you’ll keep. In that folder, double-click **Set Up Azeroth Chronicle.command** on macOS or **Set Up Azeroth Chronicle.cmd** on Windows. If you need Python 3.9 or newer, the launcher offers the official installer.
2. **Install the addon.** In the browser wizard, select your WoW Forever client folder (`_forever_`) and choose **Install addon**. If the addon is already current, choose **Use this installation**.
3. **Record and verify a save.** Enable **Azeroth Chronicle** at character selection, enter the world and type `/chronicle start`. Move a few steps, then click **Save & Reload** in the addon. Match the character, time and row count in WoW chat to the wizard’s archived recording.
4. **Choose where to keep the recording.** Choose **Finish with local recording** to use the companion on your computer. For Grafana Cloud, start Docker Desktop and choose **Connect Grafana Cloud**. Enter your stack URL, OTLP endpoint, numeric instance ID and a token with `logs:write`, `metrics:write` and `traces:write`. Choose **Test connection**, review the queued recordings, then **Start sending**. The wizard shows a separate delivery receipt for each signal.

To start the companion automatically, choose **Start at login** on the final screen. You can also reopen the launcher or choose **Settings → Run setup checks** in the running companion.

[Setup and troubleshooting](docs/setup.md) · [Try a local sample without WoW](docs/setup.md#try-a-local-sample-without-wow) · [Architecture and example payloads](ARCHITECTURE.md)

## Inside a session

| Where to look | What you can see |
| --- | --- |
| Companion journal | Select a character to see how full their in-game recording is and whether it is safe to clear, with a one-line clear command. Recover sessions from archived saves, and see why there are gaps between sessions. Also see their latest stats, active pet, route sketch, last quest, gear change and delivery receipts. An optional Battle.net portrait shows the selected character. |
| Journey dashboard | Chart health, resources, experience, copper, pet health and combat damage at gameplay time. Follow positions and combat through a session trace. Inspect starting gear, each swap, armour changes, quests, loot and active pet history at gameplay time. The travel and crafting table shows Hearthstone casts, item effects and crafted items with their observed positions. |
| Progression dashboard | Follow experience and copper during play. Compare XP gained, XP per hour and net copper across saves. Look up observed skill ranks and faction standing. |

Recording resumes after each **Save & Reload**. Use `/chronicle start` once for each additional character. The addon captures only values WoW makes available. Older recordings can have fewer fields. [Recording format and limits](companion/FORMAT.md)

## Personal use and privacy

Azeroth Chronicle is an independent community project. Blizzard has not endorsed it or confirmed that using it is exempt from account action. WoW writes the addon’s per-character SavedVariables on reload or logout. Exported recordings include character name, realm, character GUID and gameplay details such as positions, equipment, quests, NPC encounters and pet names. Anyone with access to the relevant data sources can read that history. Use your own recordings and a destination whose access you control. [Blizzard’s add-on policy](https://eu.forums.blizzard.com/en/wow/t/wow-user-interface-add-on-development-policy/1642/1) · [Blizzard EULA](https://www.blizzard.com/en-gb/legal/08b946df-660a-40e4-a072-1fbde65173b1/blizzard-end-user-license-agreement)

## Other entry points

- **Setting this up with an agent?** Open this checkout and ask it to “Use `$setup-azeroth-chronicle` to set up my journal.” [Repository setup skill](.agents/skills/setup-azeroth-chronicle/SKILL.md)
- **Looking for the optional Battle.net roster, local Grafana stack or Forsaken replay?** [Local profile tracker and atlas](docs/local-profile-tracker.md)
