# KEBOOZ Bot
Standalone Python 3.11+ bot adapted from Phenioxx V2.1. Keep it separate from any running bot.

1. Extract the entire folder. Copy .env.example to .env and enter the new bot's DISCORD_TOKEN privately. KEBOOZ's server ID is prefilled. Keep the token out of Git. Upload logo.png and banner.png separately in the Discord developer portal if desired.
2. Install with python -m pip install -r requirements.txt and configure the following intents and permissions before starting.
4. Discord Developer Portal → application → Bot → Privileged Gateway Intents: enable **Server Members Intent** and **Message Content Intent**. Both are enabled in the code and must be allowed by the portal.
5. Give the bot these permissions as needed: View Channels, Send Messages, Embed Links, Attach Files, Read Message History, Manage Channels, Manage Roles (channel overwrites), Manage Messages, Kick Members, Ban Members, Moderate Members. Move Members is optional to disconnect a user when locking ticket VC access. Keep the bot role above roles it moderates. The `bot` and `applications.commands` installation scopes are required. Administrator is not required. Ensure staff-only log channel permissions are restricted to trusted staff and the bot, including any role and member overrides.

Run python bot.py. Try /welcome preview as an admin before selecting a channel with /settings open. The preview is private. Choosing a welcome channel also enables goodbye messages. Disable duplicate Sapphire greetings if switching over. The buttons use your KEBOOZ channel IDs in card.py. The ticket uses Discord username and current member count. Long names are shortened. If the card fails the bot tries a text welcome.

For hosted deployments: set `KEBOOZ_DB` to a writable persistent disk location if the host has one. A free host with an ephemeral filesystem will lose stored data on redeploy. No hosting provider or external database has been configured for you.

## First-time configuration in Discord

- Make a staff role, private staff-only `#bot-logs` text channel, `Tickets` category, and public `#support` channel. The logs channel should only be readable by trusted staff and the bot. Inform members that ticket text is retained and audit logging can record deleted/edited public messages.
- Run `/settings open`. Choose welcome channel, staff role, ticket category, private logs channel, and enable XP and/or audit logging if desired. Both toggles are off by default.
- Run `/ticket setup` with your public support channel, ticket category, staff role and logs channel. It publishes the three topic buttons.
- Run `/welcome messages` to customize messages using `{user}`, `{name}`, `{server}`, `{count}`.
- Test opening and closing a ticket with a regular (non-admin) account. Ensure the private chat and VC are visible only to the opener, invited members, authorized staff and the bot. Administrators and the server owner bypass Discord channel overwrites. A ticket uses two channels in the configured category, not a new category per ticket.

## Command reference

| Command | Function |
| --- | --- |
| `/post send`, `/post edit`, `/post delete` | Existing commands; unchanged by this add-on |
| `/embed create` | Create a rich embed; optional thumbnail and URL button, modal editor, preview and publish |
| `/ticket setup` | Publish persistent ticket panel |
| `/ticket claim` | Staff claim a ticket |
| `/ticket lock` | Toggle ticket owner's VC access (admin permissions bypass) |
| `/ticket rename` | Rename chat and VC |
| `/ticket add`, `/ticket remove` | Grant/revoke guest access to both channels |
| `/ticket transcript` | Staff download recent text history |
| `/ticket close` | Confirm close; archive text, delete VC and chat |
| `/welcome messages`, `/welcome disable` | Customize/disable welcome and goodbye |
| `/mod kick`, `/mod ban` | Moderation with permission and hierarchy checks |
| `/mod timeout`, `/mod untimeout` | Apply/remove timeouts |
| `/mod warn`, `/mod warnings` | Record/list warnings |
| `/mod purge` | Delete up to 100 messages |
| `/giveaway start`, `/giveaway end`, `/giveaway reroll` | Timed giveaways with enter/leave button; use message ID for end/reroll |
| `/poll create` | Create a poll using `Option A | Option B` etc.; vote, see results, close via buttons |
| `/level rank`, `/level leaderboard` | XP rank and top 10; 60-second anti-spam cooldown |
| `/fun coinflip`, `/fun dice`, `/fun rps`, `/fun 8ball` | Fun commands |
| `/settings open` | Interactive settings with channel/role selectors and toggles |

## Persistence and operational limits

- The database defaults to `data/kebooz.sqlite3`. Set `KEBOOZ_DB` to a path on your host's persistent writable storage if needed. Back up the database while the bot is stopped. Do not commit it to GitHub. If your host wipes local files on restart/redeploy, settings, ticket links, votes, warnings, giveaway data and XP will be lost. Persistent Discord buttons require both a working bot and retained database. One running bot process per database.
- Tickets create text and voice channels together and enforce one open ticket per member. Staff can invite guests. The VC is temporary for the lifetime of the ticket; it is not removed when empty. Closing requires a working private log channel and saves up to the latest 2,000 text messages and attachment links before deletion. Voice audio is never recorded. Attachments themselves are not archived. Inactive tickets are not auto-closed by this release. Staff can close them manually. Large transcripts may fail upload; ticket remains open for retry. If manual channel deletion or API failures leave orphan channels, staff may need to delete those manually.
- Audit logs cover member joins/leaves and cached edits/deletions in public text channels, not a complete Discord audit trail. Bot-issued moderation and ticket events are logged whenever private logs are configured. Ticket content is excluded from ordinary edit/delete audit logs. There is no automatic retention deletion; delete old transcripts and logs according to your community's retention policy.
- Giveaways finish on a 30-second check while online and catch up after reconnect. Polls use one changeable vote per person. Poll totals are shown via the Results button and on close. No external database or dashboard.
- Level data and warnings remain in SQLite until removed manually. All stored data is server-scoped. Role hierarchy, channel permissions, cache state, Discord rate limits and host availability still apply.
- This source passed Python compilation and offline storage smoke tests. The original source has now been integrated and the original post handlers checked for equivalence. Live Discord integration has not been tested because discord.py installation and authenticated server access were unavailable in the build environment. Test with a private server before production.

---


## Optional YouTube alerts

3. Visit https://console.cloud.google.com/ and create/select a project. Enable **YouTube Data API v3** at https://console.cloud.google.com/apis/library/youtube.googleapis.com . Under APIs & Services → Credentials, create an API key. Restrict the key to YouTube Data API v3. Do not publish the key. No OAuth login is needed for public channel data.
4. Add `YOUTUBE_API_KEY=your_actual_key` to your existing `.env` (on its own line). Keep the existing DISCORD_TOKEN and DISCORD_GUILD_ID. If the key is omitted, the bot's other features still start; YouTube automatic checks are disabled.
5. Let the host install the updated requirements (or run `python -m pip install -r requirements.txt` if needed). Start with the same `python bot.py` command. No extra Discord privileged intents are needed beyond the ones above.
6. Create three text channels and optional ping roles. Make sure the bot can view/send/embed links in each channel. The ping role must be mentionable, or the bot needs the Mention Everyone permission in that destination. The code only permits the configured role to be pinged, never @everyone/@here or arbitrary users.
7. Use `/youtube setup` three times, selecting kind `live`, `video`, then `shorts`, with their own channel and optional role. Configure destinations before subscribing. Use `/youtube add` with the channel's @handle or UC ID (or its corresponding YouTube channel URL). Older uploads on the initial playlist page are seeded silently, while currently live streams may be announced. `/youtube list` shows destinations and subscribed IDs.
8. Use `/youtube test` for a private sample (no real role ping). Wait for a real new upload or stream to verify live delivery.

## Commands (Manage Server only)

- `/youtube setup kind channel [role]`: sets one content type's destination and role. Omitting role disables the ping.
- `/youtube add channel`: adds one public channel, e.g. `@YourHandle`.
- `/youtube remove channel_id`: removes a subscription using its UC ID.
- `/youtube list`: shows configuration and subscriptions.
- `/youtube test kind`: private notification preview.
- `/youtube settings kind [enabled] [message]`: pause/resume or customize one type. Message placeholders: `{creator}`, `{title}`, `{url}`. Use `default` to reset the text. The enabled option defaults to true.

## Important limitations and design decisions

- The system polls uploads every five minutes. Live streams exposed through the uploads playlist may be detected at that cadence, and there is a separate live search at most every 30 minutes per subscribed channel. There is no guarantee of instant notifications, and short streams can be missed. Search results may be delayed by YouTube. The live search is limited to two subscriptions and a persisted rolling limit of 96 requests per 24 hours, assuming a dedicated API project with the documented default 100 search calls/day. Other apps using the same project consume its quota too. Normal upload polling uses low-cost playlistItems.list and videos.list calls. See https://developers.google.com/youtube/data/determine_quota_cost .
- The public Data API has no definitive Shorts flag. This version treats a non-live video of 180 seconds or less with `#shorts` in its title or description as a Short; otherwise it routes to normal uploads. This is a heuristic: tag your Shorts consistently, and note that short horizontal videos with the hashtag could be misclassified. This does not scrape YouTube or use undocumented endpoints.
- Scheduled broadcasts are not announced until live; completed streams are not re-announced as uploads. YouTube premieres may be treated as live events.
- Notification IDs, settings, subscriptions, and search budget persist in the same SQLite database as V2. Only the most recent 50 playlist entries are inspected each cycle. Long outages, very frequent uploads or missing API results can cause missed alerts. A crash after sending but before recording may cause a duplicate. Disabled/unconfigured destinations do not backfill previously observed items.
- This package was syntax-checked and its pure classification/URL parsing logic tested locally. A real Discord/API integration test requires your bot token, API key, installed discord.py, and host. Never share those secrets.
