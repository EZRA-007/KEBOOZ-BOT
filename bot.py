import asyncio
import logging
import os
import re
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands
from kebooz_v2 import KeboozV2
from kebooz_youtube import KeboozYouTube
from dotenv import load_dotenv

log = logging.getLogger("kebooz")
MESSAGE_LINK = re.compile(
    r"https://(?:(?:canary|ptb)\.)?discord\.com/channels/([0-9]{1,20})/([0-9]{1,20})/([0-9]{1,20})/?"
)
NO_PINGS = discord.AllowedMentions.none()


async def private(interaction: discord.Interaction, content: str) -> None:
    if interaction.response.is_done():
        await interaction.followup.send(content, ephemeral=True)
    else:
        await interaction.response.send_message(content, ephemeral=True)


class PostCommands(app_commands.Group):
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.permissions.manage_messages:
            return True
        await private(interaction, "You need Manage Messages to use this command.")
        return False


posts = PostCommands(
    name="post",
    description="Send and manage Kebooz Bot messages",
    guild_only=True,
    default_permissions=discord.Permissions(manage_messages=True),
)


async def check_channel(
    interaction: discord.Interaction, channel: discord.TextChannel
) -> bool:
    member = interaction.user
    if isinstance(member, discord.Member):
        permissions = channel.permissions_for(member)
        if permissions.view_channel and permissions.manage_messages:
            return True
    await private(interaction, "You need View Channel and Manage Messages in that channel.")
    return False


async def find_post(interaction: discord.Interaction, link: str) -> discord.Message | None:
    match = MESSAGE_LINK.fullmatch(link.strip())
    if match is None:
        await private(interaction, "Paste a Discord message link using Copy Message Link.")
        return None

    guild_id, channel_id, message_id = map(int, match.groups())
    guild = interaction.guild
    if guild is None or guild.id != guild_id:
        await private(interaction, "Use a message link from this server.")
        return None

    channel = guild.get_channel(channel_id)
    if not isinstance(channel, discord.TextChannel):
        await private(interaction, "Use a message from a text or announcement channel.")
        return None
    if not await check_channel(interaction, channel):
        return None

    message = await channel.fetch_message(message_id)
    if message.author != interaction.client.user or message.webhook_id is not None:
        await private(interaction, "Select a message sent by Kebooz Bot.")
        return None
    return message


def discord_error(error: discord.HTTPException) -> str:
    if isinstance(error, discord.NotFound):
        return "That message or channel is no longer available."
    if isinstance(error, discord.Forbidden):
        return "Check that Kebooz Bot can view the channel, read message history, and send messages."
    log.warning("Discord request failed: %s", error)
    return "Discord couldn't complete the action. Try again in a moment."


class PostForm(discord.ui.Modal):
    body = discord.ui.TextInput(
        label="Message",
        style=discord.TextStyle.paragraph,
        max_length=2000,
        required=True,
    )

    def __init__(
        self, channel: discord.TextChannel, message: discord.Message | None = None
    ) -> None:
        super().__init__(title="Edit message" if message else "Write a message")
        self.channel = channel
        self.message = message
        if message:
            self.body.default = message.content

    async def on_submit(self, interaction: discord.Interaction) -> None:
        content = self.body.value
        if not content.strip():
            await private(interaction, "Enter some text before submitting.")
            return
        if not await check_channel(interaction, self.channel):
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            if self.message:
                message = await self.message.edit(content=content, allowed_mentions=NO_PINGS)
                action = "Updated"
            else:
                message = await self.channel.send(content, allowed_mentions=NO_PINGS)
                action = "Posted"
        except discord.HTTPException as error:
            await private(interaction, discord_error(error))
            return
        await private(interaction, f"{action} in {self.channel.mention}. [Open message]({message.jump_url})")


@posts.command(name="send", description="Write and send a message to a channel")
async def send(interaction: discord.Interaction, channel: discord.TextChannel) -> None:
    if await check_channel(interaction, channel):
        await interaction.response.send_modal(PostForm(channel))


@posts.command(name="edit", description="Edit a Kebooz Bot message using its link")
@app_commands.rename(link="message-link")
async def edit(interaction: discord.Interaction, link: str) -> None:
    try:
        async with asyncio.timeout(2):
            message = await find_post(interaction, link)
    except TimeoutError:
        await private(interaction, "Discord took too long to load that message. Try again.")
        return
    if message is not None:
        await interaction.response.send_modal(PostForm(message.channel, message))


@posts.command(name="delete", description="Delete a Kebooz Bot message using its link")
@app_commands.rename(link="message-link")
@app_commands.describe(confirm="Select True to confirm deletion")
async def delete(interaction: discord.Interaction, link: str, confirm: bool) -> None:
    if not confirm:
        await private(interaction, "Select True for confirm to delete the message.")
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    message = await find_post(interaction, link)
    if message is not None:
        await message.delete()
        await private(interaction, "Message deleted.")


@posts.error
async def post_error(interaction: discord.Interaction, error: app_commands.AppCommandError) -> None:
    original = getattr(error, "original", error)
    if isinstance(original, discord.HTTPException):
        await private(interaction, discord_error(original))
        return
    log.error("Post command failed", exc_info=original)
    await private(interaction, "Something went wrong. Check the bot console.")


class KeboozBot(commands.Bot):
    def __init__(self, guild_id: int) -> None:
        intents = discord.Intents.default()
        intents.members = True
        intents.message_content = True
        super().__init__(command_prefix=commands.when_mentioned, help_command=None,
                         intents=intents, allowed_mentions=NO_PINGS)
        self.server = discord.Object(id=guild_id)
        self.tree.add_command(posts, guild=self.server)

    async def setup_hook(self) -> None:
        await self.add_cog(KeboozV2(self), guild=self.server)
        await self.add_cog(KeboozYouTube(self), guild=self.server)
        synced = await self.tree.sync(guild=self.server)
        log.info("Synced %s command group(s) to server %s", len(synced), self.server.id)

    async def on_ready(self) -> None:
        log.info("Connected as %s", self.user)


def main() -> None:
    load_dotenv(Path(__file__).with_name(".env"))
    token = os.environ.get("DISCORD_TOKEN", "").strip()
    guild_id = os.environ.get("DISCORD_GUILD_ID", "").strip()
    if not token or not re.fullmatch(r"[0-9]{17,20}", guild_id):
        raise SystemExit("Set DISCORD_TOKEN and DISCORD_GUILD_ID in .env before starting.")
    KeboozBot(int(guild_id)).run(token)


if __name__ == "__main__":
    main()
