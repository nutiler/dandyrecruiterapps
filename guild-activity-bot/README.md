# Guild activity bot

Read one Discord channel with a bot account and generate a private activity leaderboard on the officer's computer. The program uses HTTPS GET requests to Discord's official API. It does not post, change roles, run game commands or connect to a webhook. No hosted service, package installation or Gateway connection is needed. The bot may look offline in Discord even during a successful REST sync.

## Combined Windows app

Open **Guild Sync.pyw** from the parent folder or launch **Guild Discord Relay** from the helper tray with WoW running. The window verifies your bot, server and channel and creates a 60-day profile on first sync. Select **Member links** to verify each character and record consent. The optional WoW checkbox lets the relay save scoring features for this character when delivery is confirmed. Revoke a link to prune both sources. The bot never sends messages. Only the separate relay uses the webhook.

The desktop reader counts channel volume even with no opted-in members. Those aggregate counts do not contain names or messages. The Windows app can remember verified credentials in Windows Credential Manager. The standalone CLI uses its own prompt. Use one polling session per folder.

## Standalone quick start

Use Python 3.10 or newer in this folder. Keep the working copy on a trusted local machine. GitHub stores source code only.

1. [Create a Discord application](https://discord.com/developers/applications) and enable **Message Content Intent** on its Bot page. Use the [Discord installation settings](https://docs.discord.com/developers/quick-start/getting-started) to install its bot in your guild. Set only **View Channel** and **Read Message History** for the intended text channel. Check effective access including inherited permissions. Leave administrator, send messages and manage roles off.
2. Create a folder named `private` here. Copy `config.example.json` to `private/config.json`. In Discord's Developer Mode, copy the server ID and channel ID as strings. Use a channel with existing history.
3. Tell members how the leaderboard works. Verify each participating member's Discord user ID, character ownership and agreement to score the configured period. Add one record per member. Use a unique character name per ID. These example values are fictional.

```json
{
  "guild_id": "333333333333333333",
  "channel_id": "444444444444444444",
  "poll_seconds": 900,
  "history_days": 60,
  "members": [
    {"discord_id": "111111111111111111", "character": "Example Player", "opt_in": true}
  ]
}
```

4. Run `python bot.py offline` to validate local configuration and build a report without contacting Discord. Run `python bot.py sync` to sync once. The interactive prompt masks the **bot token**. Never use an account token or webhook. A process-only `DISCORD_BOT_TOKEN` is also supported. Never put a token into Git, chat, command arguments or configuration.
5. Open `private/standings.html`. Run `python bot.py run` to poll on this computer while the process is open. Stop with Ctrl+C. Reopen or refresh the report to see updates. The minimum interval is five minutes. `python bot.py sync --full` reconciles older changes inside the window.

## Scoring

The board covers 60 UTC dates including today. Older configs without `history_days` retain 30 days. Both values are supported. A qualifying original message or reply earns 10 XP. Each member has one 90-second cooldown and a cap of 20 awards per UTC date across both sources. The same normalized text can earn credit again after 24 hours. The text filter requires five normalized characters and three distinct letters. It ignores commands, link-only posts and common automated notices. Discord bot, webhook, game integration, forwarded and system messages are excluded.

Members with `wow_opt_in` explicitly true can receive credit for the original game line from the local relay. Confirmed journal entries use WoW time. Live-only entries use Discord receipt time. A receipt and line position prevent replay from earning duplicate credit. Local scoring stores the character, receipt key, member ID, time and content fingerprint. The report refreshes on sync. Existing Discord-only members retain their previous scope until they opt in to both sources.

| Chat level | XP | Active UTC dates |
|---|---:|---:|
| 1 | 50 | 1 |
| 2 | 150 | 3 |
| 3 | 350 | 5 |
| 4 | 700 | 10 |
| 5 | 1,200 | 15 |

Both thresholds must be met. The board sorts by level, then XP, then active days. Chat levels can decrease when old activity expires. Nothing changes a guild rank.

## Scope and data handling

- [Channel history](https://docs.discord.com/developers/resources/message#get-channel-messages) is returned in pages. The bot checks the server and channel before reading. Discord sends pages containing other authors too. Only opted-in human messages are retained. [Message Content Intent](https://docs.discord.com/developers/events/gateway#message-content-intent) is required. The initial pass covers the configured 30 or 60 days and incremental runs rescan the past day. Interrupted pages resume from a checkpoint. If a request fails, fix the reported problem and restart. A failed pass does not replace the last completed slice.
- Keep `private/` private. SQLite holds user and message IDs, timestamps, text length, word count, a SHA-256 content fingerprint and an eligibility flag. No raw messages are written. Fingerprints are sensitive, particularly for short phrases. Local HTML and JSON contain names and aggregate standings. No tracking or remote assets are loaded.
- Removing a member or changing `opt_in` to false and running `python bot.py offline` removes their active records and updates the reports. Historical credit follows a linked Discord account. Revoke and sync before reassigning an account. Stop the worker and remove its private files to retire this installation. Backups and copies must be handled separately. Use a separate private folder per channel. Review the [Discord Developer Policy](https://support-dev.discord.com/hc/en-us/articles/8563934450327-Discord-Developer-Policy) and your server rules before enabling.
- To combine a trusted game archive with Discord, consume the completed cache read-only with the matching window through `discord_reader.configure(server_id, channel_id, history_days=60)` and `iter_discord(db)`. Verify both IDs, link characters independently, and apply cooldowns once across both sources. Never sum independent XP totals.

## Verification

Run `python -B -m unittest discover -v` in this directory. The tests use synthetic accounts, local temporary databases and simulated HTTP responses. No credentials are required.
