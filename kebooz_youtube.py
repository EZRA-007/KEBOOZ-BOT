"""Kebooz V2.1: YouTube alerts using the official YouTube Data API v3."""
import asyncio
import logging
import os
import re
import time
from typing import Literal, Optional
from urllib.parse import urlparse

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks
from kebooz_v2 import Store, admin, reply

LOG = logging.getLogger(__name__)
Kind = Literal['live', 'video', 'shorts']
LABEL = {'live': '🔴 LIVE NOW', 'video': '🎬 NEW VIDEO', 'shorts': '⚡ NEW SHORT'}
COLOUR = {'live': 0xED4245, 'video': 0xEF321E, 'shorts': 0xF1C40F}
DEFAULT = {'live': '{creator} is live! Come join the squad.',
           'video': '{creator} just uploaded a new video!',
           'shorts': '{creator} just posted a new Short!'}
CHANNEL_ID = re.compile(r'UC[A-Za-z0-9_-]{22}\Z')
VIDEO_ID = re.compile(r'[A-Za-z0-9_-]{11}\Z')
MAX_SUBS = 2  # Keep live-search use below the documented 100 calls/day default.


class YouTubeError(Exception):
    pass


def channel_selector(raw):
    raw = raw.strip()
    if raw.startswith(('https://', 'http://')):
        parsed = urlparse(raw)
        if parsed.hostname not in ('youtube.com', 'www.youtube.com', 'm.youtube.com'):
            raise ValueError('Use a YouTube channel URL, @handle or UC channel ID.')
        parts = parsed.path.strip('/').split('/')
        raw = parts[1] if len(parts) >= 2 and parts[0] == 'channel' else parts[0]
    if CHANNEL_ID.fullmatch(raw):
        return {'id': raw}
    if raw.startswith('@') and 1 < len(raw) <= 100 and not any(c.isspace() or c in '/?#' for c in raw):
        return {'forHandle': raw}
    raise ValueError('Use a YouTube @handle or UC channel ID (or the corresponding channel URL).')


def duration_seconds(value):
    match = re.fullmatch(r'P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?', value or '')
    if not match:
        return None
    d, h, m, s = (int(x or 0) for x in match.groups())
    return d * 86400 + h * 3600 + m * 60 + s


def classify(video):
    """Return an alert type, or None for scheduled/ended broadcasts."""
    snippet = video.get('snippet', {})
    details = video.get('liveStreamingDetails', {})
    state = snippet.get('liveBroadcastContent')
    if details.get('actualEndTime'):
        return None
    if state == 'live' or details.get('actualStartTime'):
        return 'live'
    if state == 'upcoming' or details.get('scheduledStartTime'):
        return None
    duration = duration_seconds(video.get('contentDetails', {}).get('duration'))
    if not duration:
        return None
    text = snippet.get('title', '') + '\n' + snippet.get('description', '')
    if duration <= 180 and re.search(r'(?<!\w)#shorts\b', text, re.IGNORECASE):
        return 'shorts'
    return 'video'


class KeboozYouTube(commands.Cog):
    youtube = app_commands.Group(name='youtube', description='YouTube creator notifications',
                                 guild_only=True,
                                 default_permissions=discord.Permissions(manage_guild=True))

    def __init__(self, bot):
        self.bot = bot
        self.store = Store()
        self.key = os.getenv('YOUTUBE_API_KEY', '').strip()
        self.session = None
        self.lock = asyncio.Lock()

    async def cog_load(self):
        if self.key:
            self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20))
            self.check_updates.start()
        else:
            LOG.info('YouTube alerts disabled until YOUTUBE_API_KEY is set.')

    async def cog_unload(self):
        self.check_updates.cancel()
        if self.session:
            await self.session.close()
        self.store.db.close()

    async def interaction_check(self, i):
        # Prefix command check; slash commands additionally use explicit checks below.
        return admin(i)

    async def authorized(self, i):
        if admin(i):
            return True
        await reply(i, 'You need Manage Server permission.')
        return False

    async def api(self, endpoint, **params):
        if not self.session:
            raise YouTubeError('Set YOUTUBE_API_KEY in .env and restart the bot.')
        try:
            async with self.session.get('https://www.googleapis.com/youtube/v3/' + endpoint,
                                        params={**params, 'key': self.key}) as response:
                if response.status != 200:
                    # Never log the full URL, as it contains the key.
                    raise YouTubeError(f'YouTube API returned HTTP {response.status}. Check the API key, API restrictions and quota.')
                result = await response.json()
                return result.get('items', [])
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            raise YouTubeError('YouTube API connection failed; try again later.') from None

    def config(self, guild_id):
        return self.store.get('yt_config', guild_id, {})

    def subscriptions(self, guild_id):
        return [(k, s) for k, s in self.store.all('yt_subscription') if s['guild'] == guild_id]

    async def uploads(self, playlist):
        items = await self.api('playlistItems', part='contentDetails', playlistId=playlist, maxResults=50)
        return [x['contentDetails']['videoId'] for x in items if VIDEO_ID.fullmatch(x.get('contentDetails', {}).get('videoId', ''))]

    async def videos(self, ids):
        ids = list(dict.fromkeys(x for x in ids if VIDEO_ID.fullmatch(x)))
        out = []
        for start in range(0, len(ids), 50):
            out.extend(await self.api('videos', part='snippet,contentDetails,liveStreamingDetails', id=','.join(ids[start:start+50])))
        return out

    def seen(self, subkey, vid):
        return self.store.get('yt_seen', f'{subkey}:{vid}', False)

    def mark(self, subkey, vid):
        self.store.put('yt_seen', f'{subkey}:{vid}', True)

    def make_alert(self, video, kind, cfg):
        s = video['snippet']
        creator = s.get('channelTitle', 'Creator')
        title = s.get('title', 'New content')
        url = 'https://www.youtube.com/watch?v=' + video['id']
        if kind == 'shorts':
            url = 'https://www.youtube.com/shorts/' + video['id']
        body = cfg.get('message') or DEFAULT[kind]
        body = body.replace('{creator}', creator).replace('{title}', title).replace('{url}', url)
        e = discord.Embed(title=LABEL[kind], description=body[:4096], color=COLOUR[kind], url=url)
        e.add_field(name='Watch now', value=title[:1024], inline=False)
        thumbs = s.get('thumbnails', {})
        for size in ('maxres', 'standard', 'high', 'medium', 'default'):
            if thumbs.get(size, {}).get('url'):
                e.set_image(url=thumbs[size]['url'])
                break
        e.set_author(name=creator[:256])
        e.set_footer(text='Kebooz • YouTube Notifications')
        view = discord.ui.View(timeout=None)
        view.add_item(discord.ui.Button(label='Watch on YouTube', url=url, emoji='▶️'))
        return e, view

    async def send_alert(self, guild, video, kind, cfg):
        ch = guild.get_channel(cfg['channel'])
        if not isinstance(ch, discord.TextChannel):
            raise YouTubeError(f'{kind} destination channel is missing.')
        p = ch.permissions_for(guild.me)
        if not (p.view_channel and p.send_messages and p.embed_links):
            raise YouTubeError(f'Missing send/embed permissions in channel {ch.id}.')
        role = guild.get_role(cfg.get('role') or 0)
        if role and role.is_default():
            role = None
        if role and not (role.mentionable or p.mention_everyone):
            raise YouTubeError(f'Role {role.id} is not mentionable by the bot.')
        e, view = self.make_alert(video, kind, cfg)
        await ch.send(content=role.mention if role else None, embed=e, view=view,
                      allowed_mentions=discord.AllowedMentions(everyone=False, users=False,
                                                              roles=[role] if role else False, replied_user=False))

    async def scan(self, subkey, sub):
        guild = self.bot.get_guild(sub['guild'])
        if not guild:
            return
        config = self.config(guild.id)
        if not any(config.get(k, {}).get('enabled', True) and config.get(k, {}).get('channel') for k in LABEL):
            return
        ids = await self.uploads(sub['playlist'])
        # Search every 30 minutes at most; persist the timestamp across restarts.
        if config.get('live', {}).get('channel') and config['live'].get('enabled', True) and time.time() - sub.get('last_search', 0) >= 1800:
            sub['last_search'] = time.time()
            self.store.put('yt_subscription', subkey, sub)
            # Rolling 24-hour budget is conservative even across quota reset boundaries.
            used = [t for t in self.store.get('yt_quota', 'search', []) if time.time() - t < 86400]
            if len(used) < 96:
                used.append(time.time())
                self.store.put('yt_quota', 'search', used)
            else:
                used = None
            try:
                if used is None:
                    raise YouTubeError('Local live-search budget reached; uploads checks continue.')
                live = await self.api('search', part='snippet', channelId=sub['channel_id'], type='video', eventType='live', maxResults=10)
                ids.extend(x.get('id', {}).get('videoId', '') for x in live)
            except YouTubeError as exc:
                LOG.warning('YouTube live discovery: %s', exc)
        # Remember scheduled/live or failed-to-send candidates, even if they disappear from uploads.
        ids.extend(sub.get('pending', []))
        pending = []
        items = await self.videos([x for x in ids if VIDEO_ID.fullmatch(x) and not self.seen(subkey, x)])
        for video in reversed(items):
            vid = video['id']
            kind = classify(video)
            if kind is None:
                details = video.get('liveStreamingDetails', {})
                if details.get('actualEndTime'):
                    self.mark(subkey, vid)  # Never announce a completed broadcast as a video.
                elif video.get('snippet', {}).get('liveBroadcastContent') == 'upcoming' or details.get('scheduledStartTime'):
                    pending.append(vid)
                continue
            cfg = config.get(kind, {})
            if not cfg.get('channel') or not cfg.get('enabled', True):
                # Do not backfill disabled/unconfigured alert types later.
                self.mark(subkey, vid)
                continue
            try:
                await self.send_alert(guild, video, kind, cfg)
            except (YouTubeError, discord.HTTPException) as exc:
                LOG.warning('YouTube alert failed for %s: %s', vid, exc)
                pending.append(vid)
            else:
                self.mark(subkey, vid)
        sub['pending'] = pending[-100:]
        self.store.put('yt_subscription', subkey, sub)

    @tasks.loop(minutes=5)
    async def check_updates(self):
        async with self.lock:
            for subkey, sub in self.store.all('yt_subscription'):
                try:
                    await self.scan(subkey, sub)
                except YouTubeError as exc:
                    LOG.warning('YouTube check: %s', exc)
                except Exception:
                    LOG.exception('Unexpected YouTube alert error')

    @check_updates.before_loop
    async def before_check(self):
        await self.bot.wait_until_ready()

    @youtube.command(name='setup', description='Set the destination and optional ping role for one alert type')
    async def setup_alert(self, i: discord.Interaction, kind: Kind, channel: discord.TextChannel,
                          role: Optional[discord.Role] = None):
        if not await self.authorized(i):
            return
        if not channel.permissions_for(i.user).send_messages:
            return await reply(i, 'You cannot send messages in that channel.')
        p = channel.permissions_for(i.guild.me)
        if not (p.view_channel and p.send_messages and p.embed_links):
            return await reply(i, 'Give the bot View Channel, Send Messages and Embed Links in the destination.')
        if role and (role.is_default() or not (role.mentionable or p.mention_everyone)):
            return await reply(i, 'Choose a non-@everyone role that the bot can mention.')
        await i.response.defer(ephemeral=True)
        async with self.lock:
            config = self.config(i.guild.id)
            config[kind] = {**config.get(kind, {}), 'channel': channel.id,
                            'role': role.id if role else None, 'enabled': True}
            self.store.put('yt_config', i.guild.id, config)
        await reply(i, f'{LABEL[kind]} alerts configured for {channel.mention}.' + (' Role ping enabled.' if role else ' No role ping.'))

    @youtube.command(name='add', description='Subscribe to a YouTube channel using its @handle, ID or channel URL')
    async def add_channel(self, i: discord.Interaction, channel: str):
        if not await self.authorized(i):
            return
        await i.response.defer(ephemeral=True)
        try:
            selector = channel_selector(channel)
            async with self.lock:
                result = await self.api('channels', part='snippet,contentDetails', **selector)
                if not result:
                    raise YouTubeError('No YouTube channel found.')
                c = result[0]
                key = f'{i.guild.id}:{c["id"]}'
                if self.store.get('yt_subscription', key):
                    raise YouTubeError('Already subscribed to this channel.')
                if len(self.store.all('yt_subscription')) >= MAX_SUBS:
                    raise YouTubeError('This bot supports two subscriptions by default to stay within the free live-search quota.')
                playlist = c['contentDetails']['relatedPlaylists']['uploads']
                # Seed old content before enabling alerts. Active/upcoming streams are not seeded.
                items = await self.videos(await self.uploads(playlist))
                pending = []
                for v in items:
                    if classify(v) in ('video', 'shorts') or v.get('liveStreamingDetails', {}).get('actualEndTime'):
                        self.mark(key, v['id'])
                    else:
                        pending.append(v['id'])
                self.store.put('yt_subscription', key, {'guild': i.guild.id, 'channel_id': c['id'],
                    'name': c['snippet']['title'], 'playlist': playlist, 'last_search': 0, 'pending': pending})
            await reply(i, f'Subscribed to **{c["snippet"]["title"]}**. Existing uploads will not be announced.')
        except (YouTubeError, ValueError) as exc:
            await reply(i, str(exc))

    @youtube.command(name='remove', description='Unsubscribe from a YouTube channel by its UC channel ID')
    async def remove_channel(self, i: discord.Interaction, channel_id: str):
        if not await self.authorized(i):
            return
        await i.response.defer(ephemeral=True)
        async with self.lock:
            key = f'{i.guild.id}:{channel_id.strip()}'
            if not self.store.get('yt_subscription', key):
                return await reply(i, 'Subscription not found. Use /youtube list for the exact ID.')
            self.store.delete('yt_subscription', key)
        await reply(i, 'Subscription removed. Prior notification history is retained.')

    @youtube.command(name='list', description='Show YouTube subscriptions and alert destinations')
    async def list_channels(self, i: discord.Interaction):
        if not await self.authorized(i):
            return
        lines = ['**YouTube subscriptions**', 'API key configured: ' + ('Yes' if self.key else 'No')]
        lines += [f'• {s["name"]} — `{s["channel_id"]}`' for _, s in self.subscriptions(i.guild.id)] or ['No subscriptions.']
        config = self.config(i.guild.id)
        for kind in LABEL:
            c = config.get(kind, {})
            dest = f'<#{c["channel"]}>' if c.get('channel') else 'Not configured'
            lines.append(f'{LABEL[kind]}: {dest}' + (' (paused)' if not c.get('enabled', True) else '') + (f' • <@&{c["role"]}>' if c.get('role') else ''))
        await reply(i, '\n'.join(lines))

    @youtube.command(name='test', description='Preview a sample notification privately, without pinging anyone')
    async def test_alert(self, i: discord.Interaction, kind: Kind):
        if not await self.authorized(i):
            return
        video = {'id': 'EXAMPLE0000', 'snippet': {'title': 'Example content — preview only', 'channelTitle': 'Your YouTube channel'}}
        e, _ = self.make_alert(video, kind, self.config(i.guild.id).get(kind, {}))
        e.url = None
        e.description = e.description.replace('https://www.youtube.com/watch?v=EXAMPLE0000', '[video URL]').replace('https://www.youtube.com/shorts/EXAMPLE0000', '[Short URL]')
        await reply(i, 'Preview only — no notification or role ping sent.', embed=e)

    @youtube.command(name='settings', description='Enable, pause or customize one alert type')
    async def alert_settings(self, i: discord.Interaction, kind: Kind, enabled: bool = True,
                             message: Optional[str] = None):
        if not await self.authorized(i):
            return
        if message is not None and len(message) > 1000:
            return await reply(i, 'Custom text must be at most 1000 characters.')
        await i.response.defer(ephemeral=True)
        async with self.lock:
            cfg = self.config(i.guild.id)
            if not cfg.get(kind, {}).get('channel'):
                return await reply(i, 'Set up this alert type first using /youtube setup.')
            cfg[kind]['enabled'] = enabled
            if message is not None:
                cfg[kind]['message'] = message if message != 'default' else ''
            self.store.put('yt_config', i.guild.id, cfg)
        await reply(i, f'{LABEL[kind]} settings updated. Use /youtube test to preview.')
