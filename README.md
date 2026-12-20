# DandyRecruiter Apps

The Windows helper for WoW Forever includes one **Guild relay & activity** window. Run the game relay, a read-only Discord bot and the private XP leaderboard together or independently. Recruitment still uses the helper's existing keys and floating button.

## Combined source preview

Use the files from this branch together. The published **1.1.4** ZIP below predates the bot. Download the repository ZIP and extract it into a new folder, or run `python .github/scripts/release.py preview --output-dir preview` from a checkout to build a clean Windows package. Use Python 3.10 or later with Tkinter. Keep the `guild-activity-bot` subfolder beside the relay scripts. Leave any existing private data in its original folder.

| Goal | Where to start |
|---|---|
| Relay and sync together | With WoW open, choose **Guild Discord Relay** from the AHK tray and select **Start both** after setup. |
| Sync while logged out | Open **Guild Sync.pyw** directly, or leave the combined window open and stop only the relay. |
| Send live guild messages only | Enter the channel link, character, guild and webhook. Leave catch-up off and select **Start relay**. |
| Review activity | Use **Member links** to verify each account and **Leaderboard** for the private report. |

1. Use **Copy Channel Link** on the intended Discord text channel. Use one installation folder for each channel. If a sync-only window is open, close it before switching to the tray launcher.
2. For Discord sync, install a [bot](https://discord.com/developers/applications) with View Channel and Read Message History. Enable Message Content Intent for text scoring. Enter the bot's application ID and token in the window. Use the **Channel webhook** field only for the relay's incoming webhook. Each credential is verified separately against the same destination.
3. Leave the credential fields blank to reuse Windows Credential Manager. For a previous Guild Activity installation, enter the former WoW guild name and application ID, select **Import the previous Guild Activity token**, and leave the token blank. The old entry stays intact. **Forget saved credentials** removes this app's entries for the selected IDs. The leaderboard, member links and history cache stay under `guild-activity-bot/private/`. Never share this folder or commit credentials.
4. New profiles use 60 UTC dates and poll every 15 minutes while open. Start sync once before opening Member links. Review character ownership and opt-in. WoW credit requires separate consent. A shared cooldown and duplicate filter apply across both sources. Discord copies from bots, game integrations and webhooks earn no extra XP. Ranks and promotions stay manual.
5. The bundled **DandyGuildRelay** addon provides live capture. For **Catch up after reconnecting**, use a DandyRecruiter build with the history-capable Guild Discord Relay panel in Inviter and disable the separate relay addon. The bot compares the captured journal to posts from the selected webhook before forwarding missing lines. Ambiguous matches or uncertain deliveries stop catch-up for review. Messages outside the available journal cannot be reconstructed. Keep the panel visible and WoW in front during capture.

The [activity guide](guild-activity-bot/README.md) covers scoring, consent and the standalone command line. In the preview ZIP the guide is under `DandyRecruiterHelper/guild-activity-bot/`. Run `python -B -m unittest discover` and `python -B -m unittest discover -s guild-activity-bot` from the source root for the offline tests.

## Published downloads

[Download the standalone AHK helper](https://github.com/nutiler/dandyrecruiterapps/releases/latest/download/DandyRecruiterHelper.ahk) | [Download the Guild Discord Relay ZIP](https://github.com/nutiler/dandyrecruiterapps/releases/download/v1.1.4/DandyRecruiter-Guild-Relay-1.1.4.zip) | [Latest release](https://github.com/nutiler/dandyrecruiterapps/releases/latest)

## Version 1.1.4

**1.1.4** adds the optional **Guild Discord Relay** preview to the helper's tray menu. The recruitment workflow still uses six separate taps. Use **DandyRecruiter 1.6.2 or later** for ads and **1.4.0 or later** for scans and invites. [DandyRecruiter on CurseForge](https://www.curseforge.com/wow/addons/dandyrecruiter)

## Guild Discord Relay

1. Extract the ZIP. Copy the included **DandyGuildRelay** folder into WoW's `_forever_/Interface/AddOns` folder. Restart WoW and enable **DandyGuildRelay** on the relay character. If you already use **DandyGuildRelayDev**, disable it on that character.
2. Install [AutoHotkey v2](https://www.autohotkey.com/) and [Python 3.10 or later](https://www.python.org/downloads/windows/) with Tcl/Tk. Keep the scripts together in **DandyRecruiterHelper**. Start **DandyRecruiterHelper.ahk** and select **Guild Discord Relay** from its tray menu while WoW is open.
3. In WoW, log in on the character that should relay your guild chat and run `/dandyguildrelay live`. Enter the character and guild names in the relay window as they appear in WoW.
4. In Discord, use **Copy Channel Link** on the destination channel. Create an incoming webhook in that channel's **Integrations** settings. Paste the channel link and webhook URL into their respective fields. The published 1.1.4 app keeps the webhook URL in memory for the current run.
5. Select **Start relay**, then return to WoW. Keep WoW in the foreground with the relay panel visible. To finish, select **Stop** in the relay window and run `/dandyguildrelay live` again to turn off the panel in WoW.

The relay sends new guild lines after it connects, groups consecutive lines from each speaker, and uses class colors and Horde icons. Expect gaps while the game is in the background or WoW restricts chat access. You can keep WoW's built-in link for Discord messages coming into the game. If the built-in link also starts forwarding guild messages to Discord, stop the relay to avoid duplicate posts.

## Setup

1. Install [AutoHotkey v2](https://www.autohotkey.com/). AutoHotkey v1 is incompatible.
2. Install DandyRecruiter, use a character with guild invite permission and save an enabled recruitment message.
3. Exit older helper copies using their tray menu, then run **DandyRecruiterHelper.ahk**. Check for **stable-1.1.4** in its tray tooltip. Editing the file does not update a running copy.
4. In Setup, choose a **Step key** and **WoW Recruit next key**, then Save. Defaults are Up/F8. For a one-button keypad sending Left, choose **Left/F8**. Existing saved choices are preserved.
5. The addon normally supplies F8. If choosing another action key, assign that same key under **Key Bindings > Dandy Suite > DandyRecruiter > Recruit next**. No action-bar macro is needed.
6. Focus WoW, close unfinished chat/copy input and press Ctrl+Alt+your step key once. For Left, use **Ctrl+Alt+Left**. Release the full chord, then tap the step key about once a second.

The helper detects Forever installations on different drives and sends nothing to background clients. Arm each client separately. Setup saves controls for your Windows user; changing controls disarms clients. WoW must stay foreground while using the remote button.

## Six separate taps

| Tap | Action |
| --- | --- |
| 1 | Request Recruit next, or prepare the next due scan or announcement |
| 2 | Copy the highlighted command |
| 3 | Finish copying |
| 4 | Open native WoW chat |
| 5 | Paste the matching command |
| 6 | Submit after checking the chat line |

Brief UI settling lets WoW update before the next separate input, including after final submission.

The next tap starts another cycle. Holding a key does not repeat steps. Busy taps are discarded rather than queued, and final Enter always needs its own tap. A one-button keypad should send one ordinary key press and release per physical tap.

The same cycle handles validated `/ginvite`, `/who`, and exactly `/reload` when the matching addon prepares a stuck-scan recovery. Scan and reload commands do not count as invitation attempts. Native/server waits remain in force. A freshly copied **DandyRecruiter is waiting.** status uses one separate Escape tap before requesting another action; the status is never pasted or sent.

In the addon's Inviter, check **Include scans between invites** to offer due searches between invitation cycles and during the preventive invite cooldown. Zero freshly Ready players includes scans automatically, even with Older candidates remaining. A submitted scan gives a freshly Ready recruit the following turn; pending replies and scan delays still permit eligible invitations. The addon chooses the command, while every copy/chat phase and final send still needs your separate tap.

For ads, open the Inviter and enable **Include announcements (AHK)**. Let the helper copy the selected line. **Manual copy** gives you the plain command for pasting by hand. Preview the destination and text before the final tap. If the saved ad or its destination changes mid-cycle, close the unfinished copy or chat and start a fresh step.

## Mouse and interruptions

Mouse movement does not pause the helper. Step taps while a main mouse button is held are ignored. Releasing ordinary mouse input silently discards an unfinished cycle without sending any key; the next step requests a fresh command. It does not leave a mouse STOPPED state or require re-arming just because the mouse was used. Floating-button clicks keep their normal step behavior.

There is no idle timeout between taps. A clean or partially completed sequence waits for the next press. Keep the expected copy/chat input focused while advancing it. After a mouse interruption, close any unfinished native chat before starting fresh if it remains open. The addon can reselect its own current copy command on F8 without whispering another player. A separate press of the WoW Recruit next key during a helper cycle stops the remaining helper steps. Close unfinished input and re-arm.

A missing or empty copy returns to step one and stays armed: the next tap requests a fresh action. Temporary clipboard read failures retry without sending another copy key. Old clipboard text never authorizes a command or waiting step.

An unrecognized nonempty copy or unverified paste still stops. Close unfinished input, then click the stopped button or use Ctrl+Alt+your step key to re-arm. The client, reason and attempt counter are retained after Windows input errors. Foreground window/PID, modifier, strict command and clipboard checks remain.

Changing clients before chat starts retires the old copy/WAIT work; after returning, the next tap requests a fresh action. If native chat could already be open, the helper stops with a cleanup reason. A final Enter already injected keeps its attempt count and clears to a fresh cycle. A stopped reason is shown when you return even if the floating button is hidden.

**Esc** disarms an active cycle. **Alt-Tab** pauses that client using the recovery rules above. Tray **Setup** changes controls, **Show click button** toggles the floating widget, and **Exit** stops the helper. Windowed or Windowed Fullscreen may be needed for the floating widget to appear above WoW.

## Counts and cooldowns

The addon owns pacing and its countdown. The helper has no separate invite limiter. **Invite attempts** is helper telemetry, not a count of confirmed invitations or joins.

The matching addon uses a fifty-second preventive hold after ten counted native invite submissions, excludes attributed offline outcomes and can reset a partial batch after thirty seconds without a counted attempt. Native rate errors retain their separate fifty-second recovery. These are local policies; WoW continues to enforce its own limits. Waiting, scans and reloads do not count as invitations.

Previous accepted versions and their instructions remain in GitHub history and Releases. Publishing a new helper is separate from publishing the addon.
