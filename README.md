# DandyRecruiter Apps 1.2.0

Pair these Windows tools with [DandyRecruiter 1.6.4 for WoW Forever](https://www.curseforge.com/wow/addons/dandyrecruiter/files/10569372). The addon handles eligibility, cooldowns and chat history. The Windows helper advances one reviewed action per tap.

| What you want | What to run |
| --- | --- |
| Recruitment, scans, announcements and Guild Purge | **DandyRecruiterHelper.ahk** with [AutoHotkey v2](https://www.autohotkey.com/) |
| Guild chat relay, catch-up and optional Discord sync | The full Windows package with AutoHotkey v2 and [Python 3.10 or later](https://www.python.org/downloads/windows/) with Tcl/Tk. Choose **Guild Discord Relay** from the helper tray. |
| Discord sync, member links and XP without WoW | Open **Guild Sync.pyw** with Python or choose **Guild Sync** from the tray. |

[GitHub downloads](https://github.com/nutiler/dandyrecruiterapps/releases) · [Source ZIP](https://github.com/nutiler/dandyrecruiterapps/archive/refs/heads/main.zip) · [Standalone helper source](https://github.com/nutiler/dandyrecruiterapps/blob/main/DandyRecruiterHelper.ahk)

Use the **1.2.0** files together. The standalone AHK is identical to the helper in **DandyRecruiter-Apps-1.2.0.zip**. The previous **1.1.4** release predates Guild Purge, the combined window and journal recovery.

## Upgrade safely

1. Stop both services, close the window and exit older helpers from their tray menu. Keep a backup of the old Windows folder, `%APPDATA%\DandyRecruiterAHK` and `%LOCALAPPDATA%\DandyRecruiter\GuildRelay`. Keep the WoW WTF folder intact.
2. Extract the new ZIP into a separate folder outside WoW. Keep the scripts and **guild-activity-bot** together inside **DandyRecruiterHelper**. In a source ZIP they sit directly in the repository folder. The historical **DandyGuildRelay** source folder is for reference only.
3. If upgrading the combined app, copy the backed-up **guild-activity-bot/private** folder into the matching location for the **same channel** while both copies are closed. It holds links, sync state and local XP. Keep that folder private. Do not replace an existing profile or run both copies. Older standalone previews may require entering settings again.
4. Enable the regular DandyRecruiter addon on your character. Disable **DandyRecruitDev**, **DandyGuildRelay** and **DandyGuildRelayDev** there. Reload WoW and check your guild and message banks before using the helper.

## Recruiting with Left and F8

1. Run **DandyRecruiterHelper.ahk**. Check for **stable-1.2.0** in its tray tooltip. Existing keys carry over. Fresh installs default to Up and F8. For a keypad that sends Left, choose **Left** and **F8** in Setup. Saving disarms all clients.
2. Open `/dandyrecruiter inviter`. The addon supplies F8. For a different key, match the helper to **Key Bindings → Dandy Suite → DandyRecruiter → Recruit next**.
3. Close chat and copy input. With WoW in front, press and release **Ctrl+Alt+Left** to arm the selected client. Substitute your chosen step key for Left. Tap once per Ready prompt. **Esc** disarms the active cycle.

## Six separate taps

| Tap | Action |
| --- | --- |
| 1 | Request Recruit next, or prepare the next due scan or announcement |
| 2 | Copy the highlighted command |
| 3 | Finish copying |
| 4 | Open native WoW chat |
| 5 | Paste the matching command |
| 6 | Submit after checking the chat line |

For invites and announcements the helper checks the addon's response before opening chat. If the command, destination or clipboard changes, close the unfinished input and start fresh. At guild capacity, wait for the addon to confirm a roster opening.

The next tap starts another cycle. Holding a key does not repeat steps. Busy taps are discarded, and final Enter always needs its own tap. A one-button keypad should send one ordinary key press and release per physical tap.

The same cycle handles validated `/ginvite`, `/who`, and exactly `/reload` when the matching addon prepares a stuck-scan recovery. Scan and reload commands do not count as invitation attempts. Native/server waits remain in force. A freshly copied **DandyRecruiter is waiting.** status uses one separate Escape tap before requesting another action. The status is never pasted or sent.

In the addon's Inviter, check **Include scans between invites** to offer due searches between invitation cycles and during the preventive invite cooldown. Zero freshly Ready players includes scans automatically, even with Older candidates remaining. A submitted scan gives a freshly Ready recruit the following turn; pending replies and scan delays still permit eligible invitations. The addon chooses the command, while every copy/chat phase and final send still needs your separate tap.

For ads, open the Inviter and enable **Include announcements (AHK)**. Let the helper copy the selected line. **Manual copy** gives you the plain command for pasting by hand. Preview the destination and text before the final tap. If the saved ad or its destination changes mid-cycle, close the unfinished copy or chat and start a fresh step.

## Guild Purge

1. Disarm recruitment. Bind **Ctrl+Shift+F9** to **Review next guild kick** under DandyRecruiter. Build a queue in Guild Purge. **Require both filters** matches inactivity and level together. The addon protects level 60 and unverified levels.
2. With the queue open, press and release **Ctrl+Alt+Shift+Left** using your step key. The helper prepares the native roster sort. Follow the prompts one tap at a time to select the member, review Remove and check the named confirmation. Stop if a name changes. Missing or blocked review signals reset the review.
3. Optional guild notices are due every ten confirmed removals. Review and submit the notice separately. Press Esc and leave Purge before arming recruitment again.

## Guild relay and Discord sync

1. For game capture, enable **Guild Discord Relay** in the Inviter. Close any sync-only window, then open **Guild Discord Relay** from the tray with WoW running. Reopen it after restarting the WoW client. Check the in-game toggle again after a reload or login.
2. Use **Copy Channel Link** on the destination Discord text channel. Enter the WoW character and guild exactly as shown in game. Paste the incoming webhook into its masked field. Use one installation folder per channel. Avoid a second sender forwarding the same guild chat.
3. For sync or catch-up, enter the [bot application](https://discord.com/developers/applications) ID and bot token. Give the bot **View Channel** and **Read Message History**. Enable **Message Content Intent** for catch-up and Discord XP. The bot reads the channel. Only the webhook posts.
4. Check **Catch up after reconnecting** to compare the retained journal with the selected webhook's posts on startup and reconnect. Choose **Start both**, **Start relay** or **Start sync**. Return to WoW and keep its relay panel visible for game capture. Use `/dgrjournalstatus` to check the journal.
5. With **Remember** enabled the combined app restores the verified channel, character, guild and catch-up choice on its next launch. Credentials stay in Windows Credential Manager. Leave secret fields blank to reuse them. To import a previous Guild Activity token, enter the original guild and application ID, choose the import option and leave the token blank. **Forget saved credentials** removes the selected vault entries and preserves links, XP and relay history.

**Catch-up** checks complete pages up to the reported cutoff, sends missing groups oldest first and then follows new entries. The journal covers up to 10,000 entries seen in the last 24 hours. The app cannot reconstruct chat the game never captured. If history stalls, keep the panel in front and check the selected character, guild and reader access. Ambiguous matches and unconfirmed posts pause delivery for review. Preserve the queue and checkpoints.

**Live only** needs just the channel, webhook, guild and character. Captured lines are queued locally before sending. Resume a pending queue with the same character, guild, realm and Discord destination. The relay groups consecutive lines from the same speaker, uses a near-white Priest accent and marks joins and leaves with Peacebloom. Stop the relay separately to keep Discord sync running.

**Activity** uses 60 UTC dates and a 15-minute polling interval for new profiles. Start sync once, then open **Member links** to verify ownership and opt-in. WoW credit requires separate consent. Confirmed game lines use the receipt and line position to prevent duplicate XP. Membership notices earn no XP. Review **Leaderboard** locally. Guild ranks remain manual. See the [activity guide](https://github.com/nutiler/dandyrecruiterapps/blob/main/guild-activity-bot/README.md) or the README in **guild-activity-bot**.

## Mouse and interruptions

Mouse movement does not pause the helper. Step taps while a main mouse button is held are ignored. Releasing ordinary mouse input silently discards an unfinished cycle without sending any key. The next step requests a fresh command. It does not leave a mouse STOPPED state or require re-arming just because the mouse was used. Floating-button clicks keep their normal step behavior.

There is no idle timeout between taps. A clean or partially completed sequence waits for the next press. Keep the expected copy/chat input focused while advancing it. After a mouse interruption, close any unfinished native chat before starting fresh if it remains open. The addon can reselect its own current copy command on F8 without whispering another player. A separate press of the WoW Recruit next key during a helper cycle stops the remaining helper steps. Close unfinished input and re-arm.

A missing or empty copy returns to step one and stays armed. The next tap requests a fresh action. Temporary clipboard read failures retry without sending another copy key. Old clipboard text never authorizes a command or waiting step.

An unrecognized nonempty copy or unverified paste still stops. Close unfinished input, then click the stopped button or use Ctrl+Alt+your step key to re-arm. The client, reason and attempt counter are retained after Windows input errors. Foreground window/PID, modifier, strict command and clipboard checks remain.

Changing clients before chat starts retires the old copy/WAIT work; after returning, the next tap requests a fresh action. If native chat could already be open, the helper stops with a cleanup reason. A final Enter already injected keeps its attempt count and clears to a fresh cycle. A stopped reason is shown when you return even if the floating button is hidden.

**Esc** disarms an active cycle. **Alt-Tab** pauses that client using the recovery rules above. Tray **Setup** changes controls, **Show click button** toggles the floating widget, and **Exit** stops the helper. Windowed or Windowed Fullscreen may be needed for the floating widget to appear above WoW.

## Counts and cooldowns

The addon owns pacing and its countdown. The helper has no separate invite limiter. **Invite attempts** is helper telemetry. It does not give a count of confirmed invitations or joins.

The matching addon uses a fifty-second preventive hold after ten counted native invite submissions, excludes attributed offline outcomes and can reset a partial batch after thirty seconds without a counted attempt. Native rate errors retain their separate fifty-second recovery. These are local policies; WoW continues to enforce its own limits. Waiting, scans and reloads do not count as invitations.

Previous accepted versions and their instructions remain in GitHub history and Releases. Publishing a new helper is separate from publishing the addon.

## Offline checks

From the source root run `python -B -m unittest discover` and `python -B -m unittest discover -s guild-activity-bot`. Build the reviewed downloads with `python -B .github/scripts/release.py build --output-dir build/checked` using a new output directory. The manual release workflow verifies the public tree and asset hashes before uploading.
