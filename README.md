# Azeroth Chronicle

![An explorer and a wolf follow a mountain trail in an illustrated field journal.](docs/images/azeroth-chronicle.jpg)

Turn a **WoW Forever** play session into a field journal. See what you wore when you set out, where you travelled, which quests you turned in and how your pet’s health changed along the way.

The addon records observations in your character’s save. When you reload or log out, the companion reads the completed session on your machine. You can browse it locally or send logs, metrics and traces through Grafana Alloy to your own Grafana Cloud stack.

**Start here:** Download and extract the repo, then double-click **Set Up Azeroth Chronicle.command** (Mac) or **Set Up Azeroth Chronicle.cmd** (Windows). The wizard opens in your browser and verifies your first character save. Choose local recording or connect your own Grafana Cloud stack.

**[Setup and troubleshooting](docs/setup.md)** · [Try a local sample without WoW](docs/setup.md#try-a-local-sample-without-wow) · [Architecture and example payloads](ARCHITECTURE.md)

## Inside a session

| Where to look | What you can see |
| --- | --- |
| Companion journal | Select a character to see how full their in-game recording is and whether it is safe to clear, with a one-line clear command. Recover sessions from archived saves, and see why there are gaps between sessions. Also see their latest stats, active pet, route sketch, last quest, gear change and delivery receipts. An optional Battle.net portrait shows the selected character. |
| Journey dashboard | Chart health, resources, experience, copper, pet health and combat damage at gameplay time. Follow positions and combat through a session trace. Inspect starting gear, each swap, armour changes, quests, loot and active pet history at gameplay time. The travel and crafting table shows Hearthstone casts, item effects and crafted items with their observed positions. |
| Progression dashboard | Follow experience and copper during play. Compare XP gained, XP per hour and net copper across saves. Look up observed skill ranks and faction standing. |

Start once per character with `/chronicle start`. **Save & Reload** writes the session and resumes recording. The addon captures only values WoW makes available. Older recordings can have fewer fields. [Recording format and limits](companion/FORMAT.md)

## Personal use and privacy

Azeroth Chronicle is an independent community project. Blizzard has not endorsed it or confirmed that using it is exempt from account action. WoW writes the addon’s per-character SavedVariables on reload or logout. Exported recordings include character name, realm, character GUID and gameplay details such as positions, equipment, quests, NPC encounters and pet names. Anyone with access to the relevant data sources can read that history. Use your own recordings and a destination whose access you control. [Blizzard’s add-on policy](https://eu.forums.blizzard.com/en/wow/t/wow-user-interface-add-on-development-policy/1642/1) · [Blizzard EULA](https://www.blizzard.com/en-gb/legal/08b946df-660a-40e4-a072-1fbde65173b1/blizzard-end-user-license-agreement)

## Other entry points

- **Setting this up with an agent?** Open this checkout and ask it to “Use `$setup-azeroth-chronicle` to set up my journal.” [Repository setup skill](.agents/skills/setup-azeroth-chronicle/SKILL.md)
- **Looking for the optional Battle.net roster, local Grafana stack or Forsaken replay?** [Local profile tracker and atlas](docs/local-profile-tracker.md)
