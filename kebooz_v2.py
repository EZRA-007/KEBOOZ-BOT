"""Kebooz V2 add-on for discord.py 2.x. Load before syncing slash commands."""
import asyncio
import io
import json
import logging
import os
import random
import sqlite3
import time
from datetime import timedelta
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands, tasks

LOG = logging.getLogger(__name__)
COLOR = 0xEF321E
NO_MENTIONS = discord.AllowedMentions.none()


def embed(title, description='', color=COLOR):
    return discord.Embed(title=title[:256], description=description[:4096], color=color).set_footer(text='Kebooz • Community Tools')


async def reply(i, text, **kwargs):
    kwargs.setdefault('ephemeral', True)
    kwargs.setdefault('allowed_mentions', NO_MENTIONS)
    if i.response.is_done():
        return await i.followup.send(text, **kwargs)
    return await i.response.send_message(text, **kwargs)


def admin(i):
    return bool(i.guild and isinstance(i.user, discord.Member) and i.user.guild_permissions.manage_guild)


def need_admin(i):
    if not admin(i):
        raise app_commands.CheckFailure('You need Manage Server permission.')


class Store:
    def __init__(self):
        path = Path(os.getenv('KEBOOZ_DB', 'data/kebooz.sqlite3'))
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.execute('CREATE TABLE IF NOT EXISTS kv (kind TEXT, key TEXT, value TEXT, PRIMARY KEY(kind,key))')
        self.db.commit()

    def get(self, kind, key, default=None):
        row = self.db.execute('SELECT value FROM kv WHERE kind=? AND key=?', (kind,str(key))).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, kind, key, value):
        self.db.execute('INSERT OR REPLACE INTO kv VALUES (?,?,?)', (kind,str(key),json.dumps(value)))
        self.db.commit()

    def delete(self, kind, key):
        self.db.execute('DELETE FROM kv WHERE kind=? AND key=?', (kind,str(key)))
        self.db.commit()

    def all(self, kind):
        return [(k,json.loads(v)) for k,v in self.db.execute('SELECT key,value FROM kv WHERE kind=?',(kind,)).fetchall()]


class EmbedModal(discord.ui.Modal, title='Kebooz • Embed Studio'):
    heading = discord.ui.TextInput(label='Title', max_length=256)
    body = discord.ui.TextInput(label='Description', style=discord.TextStyle.paragraph, max_length=4000)
    colour = discord.ui.TextInput(label='Hex colour', default='#5865F2', max_length=7)
    picture = discord.ui.TextInput(label='Image URL (optional)', required=False, max_length=400)
    footer = discord.ui.TextInput(label='Footer (optional)', required=False, max_length=200)

    def __init__(self, channel, thumbnail=None, button_label=None, button_url=None):
        super().__init__()
        self.channel = channel
        self.thumbnail, self.button_label, self.button_url = thumbnail, button_label, button_url

    async def on_submit(self, i):
        if not admin(i) or not self.channel.permissions_for(i.user).send_messages:
            return await reply(i, 'You cannot post in that channel.')
        try:
            color = int(str(self.colour).lstrip('#'),16)
            if not 0 <= color <= 0xFFFFFF: raise ValueError
        except ValueError:
            return await reply(i,'Enter a valid colour, e.g. #5865F2.')
        e = embed(str(self.heading),str(self.body),color)
        if self.picture.value:
            if not self.picture.value.startswith(('https://','http://')):
                return await reply(i,'Use an HTTP(S) image URL.')
            e.set_image(url=self.picture.value)
        if self.footer.value: e.set_footer(text=self.footer.value)
        if self.thumbnail: e.set_thumbnail(url=self.thumbnail)
        await i.response.send_message('Preview — publish or discard:',embed=e,view=PublishView(self.channel,e,i.user.id,self.button_label,self.button_url),ephemeral=True)


class PublishView(discord.ui.View):
    def __init__(self, channel, e, owner, button_label=None, button_url=None):
        super().__init__(timeout=180)
        self.channel,self.e,self.owner=channel,e,owner
        self.button_label,self.button_url=button_label,button_url
        if button_url: self.add_item(discord.ui.Button(label=button_label,url=button_url))

    @discord.ui.button(label='Publish',style=discord.ButtonStyle.success)
    async def publish(self,i,b):
        if i.user.id!=self.owner or not admin(i) or not self.channel.permissions_for(i.user).send_messages:
            return await reply(i,'Not authorized.')
        await i.response.defer(ephemeral=True)
        try:
            view=None
            if self.button_url:
                view=discord.ui.View(timeout=None)
                view.add_item(discord.ui.Button(label=self.button_label,url=self.button_url))
            m=await self.channel.send(embed=self.e,view=view,allowed_mentions=NO_MENTIONS)
        except discord.HTTPException:
            return await reply(i,'Could not publish. Check channel permissions.')
        self.stop()
        await i.edit_original_response(content=f'Published: {m.jump_url}',embed=None,view=None)

    @discord.ui.button(label='Discard',style=discord.ButtonStyle.secondary)
    async def discard(self,i,b):
        self.stop()
        await i.response.edit_message(content='Discarded.',embed=None,view=None)


class TicketPanel(discord.ui.View):
    def __init__(self,cog):
        super().__init__(timeout=None)
        self.cog=cog

    @discord.ui.button(label='General Support', emoji='🎫', style=discord.ButtonStyle.primary, custom_id='phx:ticket:general')
    async def general(self,i,b): await self.cog.open_ticket(i,'General Support')

    @discord.ui.button(label='Report a Member', emoji='🚨', style=discord.ButtonStyle.danger, custom_id='phx:ticket:report')
    async def report(self,i,b): await self.cog.open_ticket(i,'Report a Member')

    @discord.ui.button(label='Other Enquiries', emoji='💬', style=discord.ButtonStyle.secondary, custom_id='phx:ticket:other')
    async def other(self,i,b): await self.cog.open_ticket(i,'Other Enquiries')


class TicketControls(discord.ui.View):
    def __init__(self,cog):
        super().__init__(timeout=None)
        self.cog=cog

    @discord.ui.button(label='Claim',emoji='🙋',style=discord.ButtonStyle.primary,custom_id='phx:ticket:claim')
    async def claim(self,i,b): await self.cog.ticket_action(i,'claim')

    @discord.ui.button(label='Toggle VC lock',emoji='🔒',custom_id='phx:ticket:lock')
    async def lock(self,i,b): await self.cog.ticket_action(i,'lock')

    @discord.ui.button(label='Transcript',emoji='📄',custom_id='phx:ticket:transcript')
    async def transcript(self,i,b): await self.cog.ticket_action(i,'transcript')

    @discord.ui.button(label='Close ticket',emoji='🔴',style=discord.ButtonStyle.danger,custom_id='phx:ticket:close')
    async def close(self,i,b): await self.cog.ticket_action(i,'confirm')


class CloseConfirm(discord.ui.View):
    def __init__(self,cog):
        super().__init__(timeout=60)
        self.cog=cog

    @discord.ui.button(label='Confirm close',style=discord.ButtonStyle.danger)
    async def close(self,i,b):
        self.stop()
        await self.cog.ticket_action(i,'close')

    @discord.ui.button(label='Cancel')
    async def cancel(self,i,b):
        self.stop()
        await i.response.edit_message(content='Cancelled.',view=None)


class GiveawayView(discord.ui.View):
    def __init__(self,cog):
        super().__init__(timeout=None)
        self.cog=cog

    @discord.ui.button(label='Enter / Leave',emoji='🎉',style=discord.ButtonStyle.success,custom_id='phx:giveaway:enter')
    async def enter(self,i,b):
        async with self.cog.lock:
            key=str(i.message.id)
            d=self.cog.store.get('giveaway',key)
            if not d or d.get('ended') or time.time()>=d['end']:
                return await reply(i,'This giveaway has ended.')
            if i.user.bot: return await reply(i,'Bots cannot enter.')
            uid=i.user.id
            if uid in d['entries']:
                d['entries'].remove(uid); text='You left the giveaway.'
            else:
                d['entries'].append(uid); text='You entered the giveaway!'
            self.cog.store.put('giveaway',key,d)
        await reply(i,f'{text} • {len(d["entries"])} entries')


class PollView(discord.ui.View):
    def __init__(self,cog,options=None):
        super().__init__(timeout=None)
        self.cog=cog
        select=discord.ui.Select(custom_id='phx:poll:vote',placeholder='Cast or change your vote',options=[discord.SelectOption(label=x,value=str(n)) for n,x in enumerate(options or ['Option'])])
        select.callback=self.vote
        self.add_item(select)

    async def vote(self,i):
        async with self.cog.lock:
            key=i.message.id; d=self.cog.store.get('poll',key)
            if not d or d['closed']: return await reply(i,'Poll is closed.')
            choice=int(i.data['values'][0])
            if not 0<=choice<len(d['options']): return await reply(i,'Invalid option.')
            d['votes'][str(i.user.id)]=choice
            self.cog.store.put('poll',key,d)
        await reply(i,'Vote saved. You can change it until the poll closes.')

    @discord.ui.button(label='Results',custom_id='phx:poll:results',row=1)
    async def results(self,i,b):
        d=self.cog.store.get('poll',i.message.id)
        if not d: return await reply(i,'Poll data unavailable.')
        await reply(i,'Current results:',embed=self.cog.poll_embed(d))

    @discord.ui.button(label='Close poll',style=discord.ButtonStyle.danger,custom_id='phx:poll:close',row=1)
    async def close(self,i,b):
        async with self.cog.lock:
            d=self.cog.store.get('poll',i.message.id)
            if not d: return await reply(i,'Poll data unavailable.')
            if not admin(i) and i.user.id!=d['owner']: return await reply(i,'Only the creator or an admin can close this.')
            d['closed']=True; self.cog.store.put('poll',i.message.id,d)
            await i.response.edit_message(embed=self.cog.poll_embed(d),view=None)


class SettingsView(discord.ui.View):
    def __init__(self,cog):
        super().__init__(timeout=180)
        self.cog=cog

    async def interaction_check(self,i):
        if admin(i): return True
        await reply(i,'Manage Server permission required.'); return False

    @discord.ui.select(cls=discord.ui.ChannelSelect,channel_types=[discord.ChannelType.text],placeholder='Set welcome / goodbye channel',row=0)
    async def welcome(self,i,s):
        self.cog.change(i.guild_id,welcome=s.values[0].id)
        await i.response.edit_message(embed=self.cog.settings_embed(i.guild_id),view=self)

    @discord.ui.select(cls=discord.ui.ChannelSelect,channel_types=[discord.ChannelType.text],placeholder='Set private logs channel',row=1)
    async def logs(self,i,s):
        channel=i.guild.get_channel(s.values[0].id)
        if not channel or channel.permissions_for(i.guild.default_role).view_channel:
            return await reply(i,'Choose a private staff-only text channel.')
        self.cog.change(i.guild_id,logs=channel.id)
        await i.response.edit_message(embed=self.cog.settings_embed(i.guild_id),view=self)

    @discord.ui.select(cls=discord.ui.RoleSelect,placeholder='Choose ticket staff role',row=2)
    async def staff(self,i,s):
        role=i.guild.get_role(s.values[0].id)
        if not role or role.is_default(): return await reply(i,'Choose a staff role, not @everyone.')
        self.cog.change(i.guild_id,staff=role.id)
        await i.response.edit_message(embed=self.cog.settings_embed(i.guild_id),view=self)

    @discord.ui.select(cls=discord.ui.ChannelSelect,channel_types=[discord.ChannelType.category],placeholder='Choose ticket category',row=3)
    async def category(self,i,s):
        self.cog.change(i.guild_id,category=s.values[0].id)
        await i.response.edit_message(embed=self.cog.settings_embed(i.guild_id),view=self)

    @discord.ui.button(label='Toggle XP',style=discord.ButtonStyle.primary,row=4)
    async def xp(self,i,b):
        self.cog.change(i.guild_id,xp=not self.cog.config(i.guild_id).get('xp',False))
        await i.response.edit_message(embed=self.cog.settings_embed(i.guild_id),view=self)

    @discord.ui.button(label='Toggle audit logs',row=4)
    async def audit(self,i,b):
        self.cog.change(i.guild_id,audit=not self.cog.config(i.guild_id).get('audit',False))
        await i.response.edit_message(embed=self.cog.settings_embed(i.guild_id),view=self)


class WelcomeModal(discord.ui.Modal,title='Welcome and goodbye messages'):
    welcome=discord.ui.TextInput(label='Welcome message',style=discord.TextStyle.paragraph,max_length=1000,placeholder='Welcome {user} to {server}!')
    goodbye=discord.ui.TextInput(label='Goodbye message',style=discord.TextStyle.paragraph,max_length=1000,placeholder='{name} left {server}.')
    def __init__(self,cog): super().__init__(); self.cog=cog
    async def on_submit(self,i):
        if not admin(i): return await reply(i,'Not authorized.')
        self.cog.change(i.guild_id,welcome_text=self.welcome.value,goodbye_text=self.goodbye.value)
        await reply(i,'Messages saved.')


class KeboozV2(commands.Cog):
    ticket=app_commands.Group(name='ticket',description='Private support tickets')
    studio=app_commands.Group(name='embed',description='Create rich messages')
    welcome=app_commands.Group(name='welcome',description='Welcome and goodbye settings')
    mod=app_commands.Group(name='mod',description='Moderation tools')
    giveaway=app_commands.Group(name='giveaway',description='Community giveaways')
    poll=app_commands.Group(name='poll',description='Community polls')
    level=app_commands.Group(name='level',description='XP and ranks')
    fun=app_commands.Group(name='fun',description='Community fun')
    settings=app_commands.Group(name='settings',description='Configure Kebooz')

    def __init__(self,bot):
        self.bot=bot; self.store=Store(); self.lock=asyncio.Lock()
        self.views=[TicketPanel(self),TicketControls(self),GiveawayView(self),PollView(self)]

    async def cog_load(self):
        for v in self.views: self.bot.add_view(v)
        for key, data in self.store.all('poll'):
            if not data.get('closed'):
                view = PollView(self, data['options'])
                self.bot.add_view(view, message_id=int(key))
                self.views.append(view)
        self.giveaway_timer.start()

    async def cog_unload(self):
        self.giveaway_timer.cancel()
        for v in self.views: v.stop()
        self.store.db.close()

    def config(self,gid): return self.store.get('config',gid,{})
    def change(self,gid,**kwargs):
        c=self.config(gid); c.update(kwargs); self.store.put('config',gid,c)

    def log_channel(self,guild):
        ch=guild.get_channel(self.config(guild.id).get('logs',0))
        return ch if isinstance(ch,discord.TextChannel) and not ch.permissions_for(guild.default_role).view_channel else None

    async def log(self,guild,title,body,**kwargs):
        ch=self.log_channel(guild)
        if ch:
            try: await ch.send(embed=embed(title,body),allowed_mentions=NO_MENTIONS,**kwargs)
            except discord.HTTPException: LOG.exception('Cannot send log in %s',guild.id)

    async def cog_app_command_error(self,i,error):
        original=getattr(error,'original',error)
        if isinstance(original,app_commands.CheckFailure): msg=str(original)
        elif isinstance(original,discord.Forbidden): msg='Discord denied permission. Check bot permissions and role hierarchy.'
        else: msg='Something went wrong. Check the bot console.'; LOG.error('Command failed',exc_info=(type(original),original,original.__traceback__))
        await reply(i,msg)

    def settings_embed(self,gid):
        c=self.config(gid)
        return embed('⚙️ Kebooz Control Centre', '\n'.join([
            f'**Welcome:** {"<#"+str(c["welcome"])+">" if c.get("welcome") else "Not set"}',
            f'**Private logs:** {"<#"+str(c["logs"])+">" if c.get("logs") else "Not set"}',
            f'**Staff role:** {"<@&"+str(c["staff"])+">" if c.get("staff") else "Not set"}',
            f'**Ticket category:** {"<#"+str(c["category"])+">" if c.get("category") else "Not set"}',
            f'**XP:** {"Enabled" if c.get("xp") else "Disabled"}',f'**Audit:** {"Enabled" if c.get("audit") else "Disabled"}']))

    @settings.command(name='open',description='Interactive configuration panel')
    async def settings_open(self,i:discord.Interaction):
        need_admin(i); await i.response.send_message(embed=self.settings_embed(i.guild_id),view=SettingsView(self),ephemeral=True)

    @studio.command(name='create',description='Build, preview and publish an embed')
    async def embed_create(self,i:discord.Interaction,channel:discord.TextChannel,thumbnail:str=None,button_label:app_commands.Range[str,1,80]=None,button_url:str=None):
        need_admin(i)
        if bool(button_label)!=bool(button_url): return await reply(i,"Provide both button label and URL, or neither.")
        if any(u and (not u.startswith(("https://","http://")) or len(u)>512) for u in (thumbnail,button_url)): return await reply(i,"Use valid HTTP(S) URLs up to 512 characters.")
        await i.response.send_modal(EmbedModal(channel,thumbnail,button_label,button_url))

    @welcome.command(name='messages',description='Customize welcome and goodbye messages')
    async def welcome_messages(self,i:discord.Interaction):
        need_admin(i); await i.response.send_modal(WelcomeModal(self))

    @welcome.command(name='preview',description='Privately preview your KEBOOZ welcome ticket')
    async def preview_card(self,i:discord.Interaction):
        need_admin(i)
        await i.response.defer(ephemeral=True)
        from card import welcome_payload
        await i.followup.send(ephemeral=True,**await welcome_payload(i.user,self.config(i.guild_id)))

    @welcome.command(name='disable',description='Disable automatic welcome and goodbye')
    async def welcome_disable(self,i:discord.Interaction):
        need_admin(i); self.change(i.guild_id,welcome=0); await reply(i,'Welcome and goodbye disabled.')

    @commands.Cog.listener()
    async def on_member_join(self,m):
        if m.bot: return
        await self.member_message(m,True)
        if self.config(m.guild.id).get('audit'): await self.log(m.guild,'Member joined',f'{m} ({m.id})')

    @commands.Cog.listener()
    async def on_member_remove(self,m):
        if m.bot: return
        await self.member_message(m,False)
        if self.config(m.guild.id).get('audit'): await self.log(m.guild,'Member left',f'{m} ({m.id})')

    async def member_message(self,m,join):
        c=self.config(m.guild.id); ch=m.guild.get_channel(c.get('welcome',0))
        if not isinstance(ch,discord.TextChannel): return
        if join:
            from card import welcome_payload
            try:
                await ch.send(**await welcome_payload(m,c))
                return
            except Exception:
                LOG.exception('Ticket unavailable, using text welcome')
        template=c.get('welcome_text' if join else 'goodbye_text','Welcome {user} to **{server}**!' if join else '**{name}** left {server}.')
        text=template.replace('{user}',m.mention).replace('{name}',discord.utils.escape_markdown(m.display_name)).replace('{server}',m.guild.name).replace('{count}',str(m.guild.member_count or 0))
        try: await ch.send(embed=embed('👋 Welcome aboard!' if join else 'Until next time!',text),allowed_mentions=NO_MENTIONS)
        except discord.HTTPException: LOG.exception('Welcome message failed')

    @ticket.command(name='setup',description='Configure and publish the support panel')
    async def ticket_setup(self,i:discord.Interaction,channel:discord.TextChannel,category:discord.CategoryChannel,staff:discord.Role,logs:discord.TextChannel):
        need_admin(i)
        if not (channel.permissions_for(i.user).view_channel and channel.permissions_for(i.user).send_messages): return await reply(i,"You cannot post there.")
        if staff.is_default() or logs.permissions_for(i.guild.default_role).view_channel: return await reply(i,'Use a staff role and a private logs channel.')
        await i.response.defer(ephemeral=True)
        self.change(i.guild_id,staff=staff.id,category=category.id,logs=logs.id)
        m=await channel.send(embed=embed('🎫 Kebooz Support Centre','Need help? Choose a support button below. A private chat and voice room will be created for you.\n\nPlease open only one ticket at a time.'),view=TicketPanel(self),allowed_mentions=NO_MENTIONS)
        await reply(i,f'Ticket panel published: {m.jump_url}')

    async def open_ticket(self,i,topic):
        if not i.guild or not isinstance(i.user,discord.Member): return await reply(i,'Server only.')
        await i.response.defer(ephemeral=True)
        async with self.lock:
            g=i.guild; c=self.config(g.id); cat=g.get_channel(c.get('category',0)); staff=g.get_role(c.get('staff',0))
            if not isinstance(cat,discord.CategoryChannel) or not staff or staff.is_default() or not self.log_channel(g): return await reply(i,'Ticket setup is incomplete. Contact staff.')
            for key,d in self.store.all('ticket'):
                if d['guild']==g.id and d['owner']==i.user.id:
                    if g.get_channel(int(key)) or g.get_channel(d['vc']): return await reply(i,f'You already have an open ticket: <#{key}>.')
                    self.store.delete('ticket',key)
            n=c.get('counter',0)+1; self.change(g.id,counter=n)
            me=g.me
            if not me: return await reply(i,'Bot member unavailable.')
            perms={g.default_role:discord.PermissionOverwrite(view_channel=False,connect=False),i.user:discord.PermissionOverwrite(view_channel=True,send_messages=True,read_message_history=True,connect=True,speak=True),staff:discord.PermissionOverwrite(view_channel=True,send_messages=True,read_message_history=True,connect=True,speak=True),me:discord.PermissionOverwrite(view_channel=True,send_messages=True,read_message_history=True,manage_channels=True,manage_roles=True,connect=True)}
            chat=vc=None
            try:
                chat=await g.create_text_channel(f'ticket-{n:03d}',category=cat,overwrites=perms,topic=f'Kebooz ticket #{n} | owner {i.user.id}',reason='Support ticket opened')
                vc=await g.create_voice_channel(f'Support Room • {n:03d}',category=cat,overwrites=perms,reason='Support ticket opened')
                d=dict(guild=g.id,owner=i.user.id,staff=staff.id,vc=vc.id,number=n,topic=topic,claimed=0,locked=False,guests=[])
                self.store.put('ticket',chat.id,d)
                await chat.send(content=f'{i.user.mention} {staff.mention}',embed=embed(f'🎫 Ticket #{n:03d}',f'**Topic:** {topic}\n**Voice room:** {vc.mention}\nDescribe your issue here. Staff will assist you shortly.\nText transcripts are saved to staff logs when closed. Voice audio is not recorded.'),view=TicketControls(self),allowed_mentions=discord.AllowedMentions(users=[i.user],roles=[staff]))
            except (discord.HTTPException,sqlite3.Error):
                for ch in (vc,chat):
                    if ch:
                        try: await ch.delete(reason='Rollback incomplete ticket')
                        except discord.HTTPException: LOG.exception('Ticket rollback failed')
                if chat: self.store.delete('ticket',chat.id)
                LOG.exception('Ticket creation failed'); return await reply(i,'Could not create ticket. Ask staff to check permissions.')
        await reply(i,f'Ticket ready: {chat.mention} • {vc.mention}')
        await self.log(g,'Ticket opened',f'#{n:03d} • {i.user} ({i.user.id}) • {topic}')

    def is_staff(self,i,d):
        return admin(i) or (isinstance(i.user,discord.Member) and any(r.id==d['staff'] for r in i.user.roles))

    async def transcript(self,ch):
        lines=[]
        async for m in ch.history(limit=2000,oldest_first=False):
            lines.append(f'[{m.created_at.isoformat()}] {m.author} ({m.author.id}): {m.content}' + ''.join('\n  Attachment: '+a.url for a in m.attachments))
        data='Kebooz ticket transcript (most recent 2,000 messages; text and attachment links only)\n\n'+'\n'.join(reversed(lines))
        return discord.File(io.BytesIO(data.encode('utf-8')),filename=f'{ch.name}-transcript.txt')

    async def ticket_action(self,i,action):
        d=self.store.get('ticket',i.channel_id)
        if not d or not i.guild or d['guild']!=i.guild_id: return await reply(i,'Use this inside a ticket text channel.')
        staff=self.is_staff(i,d); owner=i.user.id==d['owner']
        if not staff and not (owner and action in ('confirm','close')): return await reply(i,'Only ticket staff can do that.')
        if action=='confirm': return await reply(i,'Close this ticket and delete both channels?',view=CloseConfirm(self))
        await i.response.defer(ephemeral=True)
        async with self.lock:
            d=self.store.get('ticket',i.channel_id)
            if not d: return await reply(i,'Ticket is already closed.')
            vc=i.guild.get_channel(d['vc']); ch=i.channel
            try:
                if action=='claim':
                    if d['claimed'] and d['claimed']!=i.user.id and not admin(i): return await reply(i,f'Already claimed by <@{d["claimed"]}>.')
                    d['claimed']=i.user.id; self.store.put('ticket',ch.id,d)
                    await ch.send(embed=embed('Ticket claimed',f'Assigned to {i.user.mention}.'),allowed_mentions=NO_MENTIONS)
                    await self.log(i.guild,'Ticket claimed',f'{ch.name} • {i.user}'); return await reply(i,'Claimed.')
                if action=='lock':
                    member=i.guild.get_member(d['owner'])
                    if not vc or not member: return await reply(i,'Voice room or ticket owner missing.')
                    locked=not d['locked']; overwrite=vc.overwrites_for(member); overwrite.connect=not locked
                    await vc.set_permissions(member,overwrite=overwrite)
                    d['locked']=locked; self.store.put('ticket',ch.id,d)
                    if locked and member.voice and member.voice.channel==vc and i.guild.me.guild_permissions.move_members: await member.move_to(None)
                    return await reply(i,'Voice access locked.' if locked else 'Voice access unlocked.')
                if action=='transcript':
                    return await reply(i,'Transcript (up to 2,000 messages):',file=await self.transcript(ch))
                if action=='close':
                    logs=self.log_channel(i.guild)
                    if not logs: return await reply(i,'Configure private logs before closing; transcript has not been saved.')
                    await logs.send(embed=embed('Ticket closed',f'#{d["number"]:03d} • Owner ID: {d["owner"]}\nClosed by {i.user}'),file=await self.transcript(ch),allowed_mentions=NO_MENTIONS)
                    if vc: await vc.delete(reason='Ticket closed')
                    await ch.delete(reason='Ticket closed'); self.store.delete('ticket',ch.id)
                    # The originating channel no longer exists; Discord may reject the follow-up.
                    try: await reply(i,'Ticket closed; transcript saved.')
                    except discord.HTTPException: LOG.info('Ticket closed; interaction channel no longer exists')
            except discord.HTTPException: LOG.exception('Ticket action failed'); await reply(i,'Action failed. Check bot permissions; retry if needed.')

    @ticket.command(name='claim',description='Claim this ticket')
    async def ticket_claim(self,i:discord.Interaction): await self.ticket_action(i,'claim')
    @ticket.command(name='close',description='Close both ticket channels')
    async def ticket_close(self,i:discord.Interaction): await self.ticket_action(i,'confirm')
    @ticket.command(name='transcript',description='Download ticket text transcript')
    async def ticket_transcript(self,i:discord.Interaction): await self.ticket_action(i,'transcript')
    @ticket.command(name='lock',description='Toggle the ticket owner’s voice access')
    async def ticket_lock(self,i:discord.Interaction): await self.ticket_action(i,'lock')

    @ticket.command(name='rename',description='Rename ticket chat and voice room')
    async def ticket_rename(self,i:discord.Interaction,name:app_commands.Range[str,1,60]):
        d=self.store.get('ticket',i.channel_id)
        if not d or not self.is_staff(i,d): return await reply(i,'Ticket staff only.')
        await i.response.defer(ephemeral=True)
        await i.channel.edit(name='ticket-'+name)
        vc=i.guild.get_channel(d['vc'])
        if vc: await vc.edit(name='Support • '+name)
        await reply(i,'Renamed.')

    async def guest(self,i,member,add):
        await i.response.defer(ephemeral=True)
        async with self.lock:
            d=self.store.get('ticket',i.channel_id)
            if not d or not self.is_staff(i,d): return await reply(i,'Ticket staff only.')
            if member.id==d['owner'] or member.bot or member.guild_permissions.administrator or any(r.id==d['staff'] for r in member.roles): return await reply(i,'Cannot modify this member’s access.')
            vc=i.guild.get_channel(d['vc'])
            for ch in (i.channel,vc):
                if ch:
                    ow=discord.PermissionOverwrite(view_channel=True,send_messages=True,read_message_history=True,connect=True,speak=True) if add else discord.PermissionOverwrite(view_channel=False,connect=False)
                    await ch.set_permissions(member,overwrite=ow)
            if add and member.id not in d['guests']: d['guests'].append(member.id)
            elif not add and member.id in d['guests']: d['guests'].remove(member.id)
            self.store.put('ticket',i.channel_id,d)
        await reply(i,'Member added.' if add else 'Member removed.')

    @ticket.command(name='add',description='Give someone access to both ticket channels')
    async def ticket_add(self,i:discord.Interaction,member:discord.Member): await self.guest(i,member,True)
    @ticket.command(name='remove',description='Remove someone from both ticket channels')
    async def ticket_remove(self,i:discord.Interaction,member:discord.Member): await self.guest(i,member,False)

    def mod_check(self,i,member,permission):
        if not i.guild or not isinstance(i.user,discord.Member) or not getattr(i.user.guild_permissions,permission): raise app_commands.CheckFailure('You lack the required moderation permission.')
        if member.id in (i.guild.owner_id,i.user.id,self.bot.user.id) or (i.user.id!=i.guild.owner_id and member.top_role>=i.user.top_role) or member.top_role>=i.guild.me.top_role: raise app_commands.CheckFailure('Cannot moderate this member because of role hierarchy.')

    @mod.command(name='kick',description='Kick a member')
    async def kick(self,i:discord.Interaction,member:discord.Member,reason:str='No reason provided'):
        self.mod_check(i,member,'kick_members'); await i.response.defer(ephemeral=True)
        await member.kick(reason=reason[:400]); await reply(i,'Member kicked.'); await self.log(i.guild,'Kick',f'{member} • by {i.user}\n{reason}')

    @mod.command(name='ban',description='Ban a member')
    async def ban(self,i:discord.Interaction,member:discord.Member,reason:str='No reason provided'):
        self.mod_check(i,member,'ban_members'); await i.response.defer(ephemeral=True)
        await member.ban(reason=reason[:400],delete_message_seconds=0); await reply(i,'Member banned.'); await self.log(i.guild,'Ban',f'{member} • by {i.user}\n{reason}')

    @mod.command(name='timeout',description='Timeout a member in minutes')
    async def timeout(self,i:discord.Interaction,member:discord.Member,minutes:app_commands.Range[int,1,40320],reason:str='No reason provided'):
        self.mod_check(i,member,'moderate_members'); await i.response.defer(ephemeral=True)
        await member.timeout(timedelta(minutes=minutes),reason=reason[:400]); await reply(i,f'Timed out for {minutes} minutes.'); await self.log(i.guild,'Timeout',f'{member} • {minutes}m • by {i.user}\n{reason}')

    @mod.command(name='untimeout',description='Remove a member’s timeout')
    async def untimeout(self,i:discord.Interaction,member:discord.Member):
        self.mod_check(i,member,'moderate_members'); await i.response.defer(ephemeral=True); await member.timeout(None); await reply(i,'Timeout removed.'); await self.log(i.guild,'Timeout removed',f'{member} • by {i.user}')

    @mod.command(name='warn',description='Record a member warning')
    async def warn(self,i:discord.Interaction,member:discord.Member,reason:app_commands.Range[str,1,500]):
        self.mod_check(i,member,'moderate_members'); key=f'{i.guild_id}:{member.id}'; warnings=self.store.get('warn',key,[]); warnings.append(dict(by=i.user.id,reason=reason,at=int(time.time()))); self.store.put('warn',key,warnings)
        await reply(i,f'Warning recorded ({len(warnings)} total).'); await self.log(i.guild,'Warning',f'{member} • by {i.user}\n{reason}')
        try: await member.send(embed=embed(f'Warning in {i.guild.name}',reason),allowed_mentions=NO_MENTIONS)
        except discord.HTTPException: pass

    @mod.command(name='warnings',description='List recent warnings for a member')
    async def warnings(self,i:discord.Interaction,member:discord.Member):
        if not i.guild or not i.user.guild_permissions.moderate_members: return await reply(i,'Moderate Members permission required.')
        records=self.store.get('warn',f'{i.guild_id}:{member.id}',[])
        await reply(i,f'{len(records)} total warning(s)',embed=embed('Recent warnings','\n'.join(f'<t:{r["at"]}:d> • {r["reason"][:250]}' for r in records[-10:]) or 'None'))

    @mod.command(name='purge',description='Delete up to 100 recent messages')
    async def purge(self,i:discord.Interaction,amount:app_commands.Range[int,1,100]):
        if not i.guild or not i.permissions.manage_messages or not isinstance(i.channel,discord.TextChannel): return await reply(i,'Manage Messages required in a text channel.')
        await i.response.defer(ephemeral=True); deleted=await i.channel.purge(limit=amount,reason=f'Purge by {i.user}'); await reply(i,f'Deleted {len(deleted)} messages.'); await self.log(i.guild,'Purge',f'{len(deleted)} messages in {i.channel.mention} • by {i.user}')

    @commands.Cog.listener()
    async def on_message_delete(self,m):
        if m.guild and not m.author.bot and self.config(m.guild.id).get('audit') and isinstance(m.channel,discord.TextChannel) and m.channel.permissions_for(m.guild.default_role).view_channel and not self.store.get('ticket',m.channel.id):
            await self.log(m.guild,'Message deleted',f'{m.author} • {m.channel.mention}\n{m.content[:1000] or "[No cached text]"}')

    @commands.Cog.listener()
    async def on_message_edit(self,before,after):
        if before.guild and not before.author.bot and before.content!=after.content and self.config(before.guild.id).get('audit') and isinstance(before.channel,discord.TextChannel) and before.channel.permissions_for(before.guild.default_role).view_channel and not self.store.get('ticket',before.channel.id):
            await self.log(before.guild,'Message edited',f'{before.author} • {before.channel.mention}\n**Before:** {before.content[:700]}\n**After:** {after.content[:700]}')

    def giveaway_embed(self,d):
        desc=f'**Prize:** {d["prize"]}\n**Hosted by:** <@{d["owner"]}>\n**Winners:** {d["count"]}\n**Ends:** <t:{d["end"]}:R>\nPress Enter / Leave to participate.'
        if d.get('ended'): desc=f'**Prize:** {d["prize"]}\n**Entries:** {len(d["entries"])}\n**Winner(s):** '+(', '.join(f'<@{x}>' for x in d.get('winners',[])) or 'No valid entries')
        return embed('🎉 Giveaway ended' if d.get('ended') else '🎉 Giveaway',desc,0xF1C40F)

    @giveaway.command(name='start',description='Start a timed giveaway')
    async def giveaway_start(self,i:discord.Interaction,channel:discord.TextChannel,prize:app_commands.Range[str,1,200],minutes:app_commands.Range[int,1,43200],winners:app_commands.Range[int,1,20]=1):
        need_admin(i)
        if not (channel.permissions_for(i.user).view_channel and channel.permissions_for(i.user).send_messages): return await reply(i,"You cannot post there.")
        await i.response.defer(ephemeral=True)
        d=dict(guild=i.guild_id,channel=channel.id,owner=i.user.id,prize=prize,end=int(time.time()+minutes*60),count=winners,entries=[],ended=False)
        async with self.lock:
            m=await channel.send(embed=self.giveaway_embed(d),view=GiveawayView(self),allowed_mentions=NO_MENTIONS); self.store.put('giveaway',m.id,d)
        await reply(i,f'Giveaway started: {m.jump_url} • ID: `{m.id}`')

    async def finish_giveaway(self,key,reroll=False):
        async with self.lock:
            d=self.store.get('giveaway',key)
            if not d or (d['ended'] and not reroll): return False
            if reroll and not d['ended']: return False
            g=self.bot.get_guild(d['guild']); ch=g.get_channel(d['channel']) if g else None
            if not ch: return False
            eligible=[]
            for uid in d['entries']:
                if g.get_member(uid): eligible.append(uid)
                elif not g.chunked:
                    try: await g.fetch_member(uid); eligible.append(uid)
                    except discord.NotFound: pass
            if reroll:
                eligible=[x for x in eligible if x not in d.get('winners',[])]
                if not eligible: return False
            if not d['ended'] or reroll:
                d['winners']=random.sample(eligible,min(len(eligible),d['count'])); d['ended']=True; d['published']=False; self.store.put('giveaway',key,d)
            await self.publish_giveaway(ch,key,d)
            return True

    async def publish_giveaway(self,ch,key,d):
        try:
            m=await ch.fetch_message(int(key)); await m.edit(embed=self.giveaway_embed(d),view=None,allowed_mentions=NO_MENTIONS)
        except discord.NotFound: pass
        d['published']=True; self.store.put('giveaway',key,d)
        if d['winners']:
            try: await ch.send('🎉 Congratulations '+', '.join(f'<@{x}>' for x in d['winners'])+'!',allowed_mentions=discord.AllowedMentions(users=True,roles=False,everyone=False))
            except discord.HTTPException: LOG.exception('Giveaway announcement failed')

    @tasks.loop(seconds=30)
    async def giveaway_timer(self):
        for key,d in self.store.all('giveaway'):
            try:
                if not d['ended'] and time.time()>=d['end']: await self.finish_giveaway(key)
                elif d['ended'] and not d.get('published'):
                    async with self.lock:
                        current=self.store.get('giveaway',key); ch=self.bot.get_channel(current['channel'])
                        if ch and not current.get('published'): await self.publish_giveaway(ch,key,current)
            except discord.HTTPException: LOG.exception('Giveaway update failed')

    @giveaway_timer.before_loop
    async def before_giveaway(self): await self.bot.wait_until_ready()

    @giveaway.command(name='end',description='End a giveaway early using its message ID')
    async def giveaway_end(self,i:discord.Interaction,message_id:str):
        need_admin(i); await i.response.defer(ephemeral=True); d=self.store.get('giveaway',message_id)
        if not d or d['guild']!=i.guild_id: return await reply(i,'Giveaway not found.')
        await reply(i,'Giveaway ended.' if await self.finish_giveaway(message_id) else 'Already ended or channel unavailable.')

    @giveaway.command(name='reroll',description='Choose new winners excluding previous winners')
    async def giveaway_reroll(self,i:discord.Interaction,message_id:str):
        need_admin(i); await i.response.defer(ephemeral=True); d=self.store.get('giveaway',message_id)
        if not d or d['guild']!=i.guild_id: return await reply(i,'Giveaway not found.')
        await reply(i,'New winner(s) selected.' if await self.finish_giveaway(message_id,True) else 'No eligible alternate winners or giveaway not ended.')

    def poll_embed(self,d):
        counts=[0]*len(d['options'])
        for v in d['votes'].values(): counts[v]+=1
        total=sum(counts)
        return embed(('📊 Poll closed' if d['closed'] else '📊 Community poll')+' • '+d['question'][:150],'\n'.join(f'**{x}** — {counts[n]} ({(counts[n]/total*100 if total else 0):.0f}%)' for n,x in enumerate(d['options']))+f'\n\nTotal votes: {total}')

    @poll.command(name='create',description='Create a poll; separate options using |')
    async def poll_create(self,i:discord.Interaction,question:app_commands.Range[str,1,150],options:app_commands.Range[str,3,500],channel:discord.TextChannel):
        need_admin(i)
        if not (channel.permissions_for(i.user).view_channel and channel.permissions_for(i.user).send_messages): return await reply(i,"You cannot post there.")
        choices=[x.strip() for x in options.split('|') if x.strip()]
        if not 2<=len(choices)<=10 or any(len(x)>80 for x in choices) or len(set(choices))!=len(choices): return await reply(i,'Use 2–10 unique options, each up to 80 characters, separated by |.')
        await i.response.defer(ephemeral=True); d=dict(owner=i.user.id,guild=i.guild_id,question=question,options=choices,votes={},closed=False)
        async with self.lock:
            m=await channel.send(embed=self.poll_embed(d),view=PollView(self,choices),allowed_mentions=NO_MENTIONS); self.store.put('poll',m.id,d)
        await reply(i,f'Poll created: {m.jump_url}')

    @commands.Cog.listener()
    async def on_message(self,m):
        if not m.guild or m.author.bot or not self.config(m.guild.id).get('xp') or self.store.get('ticket',m.channel.id): return
        if len(m.content.strip())<3: return
        key=f'{m.guild.id}:{m.author.id}'; d=self.store.get('xp',key,dict(xp=0,last=0)); now=time.time()
        if now-d['last']<60: return
        old=int((d['xp']/100)**0.5); d['xp']+=random.randint(10,20); d['last']=now; self.store.put('xp',key,d); new=int((d['xp']/100)**0.5)
        if new>old:
            try: await m.channel.send(embed=embed('✨ Level up!',f'{m.author.mention} reached **level {new}**!'),allowed_mentions=NO_MENTIONS)
            except discord.HTTPException: pass

    @level.command(name='rank',description='Check your XP and level')
    async def rank(self,i:discord.Interaction,member:discord.Member=None):
        if not i.guild: return await reply(i,'Server only.')
        member=member or i.user; xp=self.store.get('xp',f'{i.guild_id}:{member.id}',{}).get('xp',0); lvl=int((xp/100)**0.5); target=100*(lvl+1)**2
        await i.response.send_message(embed=embed(f'🏆 {member.display_name} • Rank',f'**Level:** {lvl}\n**XP:** {xp}\n**XP to next level:** {target-xp}'),allowed_mentions=NO_MENTIONS)

    @level.command(name='leaderboard',description='Show this server’s top 10 members')
    async def leaderboard(self,i:discord.Interaction):
        if not i.guild: return await reply(i,'Server only.')
        scores=[(int(k.split(':')[1]),d['xp']) for k,d in self.store.all('xp') if k.startswith(f'{i.guild_id}:')]; scores.sort(key=lambda x:x[1],reverse=True)
        await i.response.send_message(embed=embed('🏆 Server leaderboard','\n'.join(f'**{n+1}.** <@{uid}> — {xp} XP' for n,(uid,xp) in enumerate(scores[:10])) or 'No XP earned yet.'),allowed_mentions=NO_MENTIONS)

    @fun.command(name='coinflip',description='Flip a coin')
    async def coinflip(self,i:discord.Interaction): await i.response.send_message(embed=embed('🪙 Coin flip',random.choice(['Heads','Tails'])))
    @fun.command(name='dice',description='Roll a dice')
    async def dice(self,i:discord.Interaction,sides:app_commands.Range[int,2,100]=6): await i.response.send_message(embed=embed('🎲 Dice roll',f'Rolled **{random.randint(1,sides)}** / {sides}'))
    @fun.command(name='rps',description='Rock paper scissors against Kebooz')
    @app_commands.choices(choice=[app_commands.Choice(name=x.title(),value=x) for x in ('rock','paper','scissors')])
    async def rps(self,i:discord.Interaction,choice:str):
        bot=random.choice(['rock','paper','scissors']); outcome='Draw!' if bot==choice else 'You win!' if (choice,bot) in [('rock','scissors'),('paper','rock'),('scissors','paper')] else 'Kebooz wins!'
        await i.response.send_message(embed=embed('✊ Rock Paper Scissors',f'You: **{choice}**\nKebooz: **{bot}**\n{outcome}'))
    @fun.command(name='8ball',description='Ask the magic 8-ball a question')
    async def eightball(self,i:discord.Interaction,question:app_commands.Range[str,1,200]): await i.response.send_message(embed=embed('🎱 Magic 8-ball',f'**{question}**\n{random.choice(["Definitely!","Maybe later.","Not looking good.","Ask again tomorrow.","Absolutely."])}'),allowed_mentions=NO_MENTIONS)


async def setup(bot):
    """discord.ext.commands.Bot extension entry point."""
    await bot.add_cog(KeboozV2(bot))
