import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord
from discord.ext import commands

from cogs.tickets import Tickets
from test_tickets import click, member, ticket
from utils.ticket_support import (
    FOOTER, ReasonSelect, Stage, SupportCardView, SupportCards,
    is_staff_destination, status_embed,
)
from utils.ticket_support_store import SupportCardStore


class SupportFixtures(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.db = Path(self.root) / "support.sqlite3"
        self.channel, self.owner = ticket()
        self.channel.id = 1000
        self.channel.jump_url = "https://discord.com/channels/1234/1000"
        self.channel.guild.get_channel = Mock()
        self.channel.pins = AsyncMock(return_value=[])
        self.channel.history.side_effect = AssertionError("No conversation history is needed")
        self.staff = Mock(spec=discord.TextChannel)
        self.staff.id = 2000
        self.staff.guild = self.channel.guild
        self.staff.overwrites = {}
        self.staff.overwrites_for.return_value = discord.PermissionOverwrite(view_channel=False)
        self.staff.send = AsyncMock()
        self.channel.guild.get_channel.return_value = self.staff
        self.current = None

        async def create(**kwargs):
            message = Mock(spec=discord.Message)
            message.id = 5001
            message.author = self.channel.guild.me
            message.jump_url = self.channel.jump_url + "/5001"
            message.embeds = [kwargs["embed"]]
            message.pinned = False

            async def pin(**kwargs):
                message.pinned = True

            async def edit(**kwargs):
                message.embeds = [kwargs["embed"]]
                return message

            message.pin = AsyncMock(side_effect=pin)
            message.edit = AsyncMock(side_effect=edit)
            self.current = message
            self.channel.fetch_message.return_value = message
            return message

        self.channel.send = AsyncMock(side_effect=create)
        self.channel.fetch_message = AsyncMock()
        self.service = SupportCards(SupportCardStore(self.db), staff_channel_id=self.staff.id)

    async def test_create_pins_a_single_card_and_recovers_after_restart(self):
        ((first, pinned), (second, _)) = await asyncio.gather(
            self.service.ensure(self.channel), self.service.ensure(self.channel),
        )
        self.assertTrue(pinned)
        self.assertIs(first, second)
        self.channel.send.assert_awaited_once()
        first.pin.assert_awaited_once()
        self.channel.pins.return_value = [first]
        no_db = SupportCards(SupportCardStore(Path(self.root) / "after-restart.sqlite3"))
        self.assertIs((await no_db.ensure(self.channel))[0], first)
        same_db = SupportCards(SupportCardStore(self.db))
        self.assertIs((await same_db.ensure(self.channel))[0], first)
        self.channel.send.assert_awaited_once()
        self.channel.history.assert_not_called()

    async def test_no_pin_permission_keeps_card_usable_without_duplicates(self):
        first, _ = await self.service.ensure(self.channel)
        first.pinned = False
        first.pin.side_effect = discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "no pin")
        with self.assertLogs("utils.ticket_support", level="WARNING"):
            result, pinned = await self.service.ensure(self.channel)
        self.assertFalse(pinned)
        self.assertIs(first, result)
        self.channel.send.assert_awaited_once()

    async def test_existing_help_button_and_reason_notifies_staff_once(self):
        message, _ = await self.service.ensure(self.channel)
        press = click(self.channel, self.owner)
        press.message = message
        button = SupportCardView(self.service).children[0]
        await button.callback(press)
        reply = press.response.send_message.call_args.kwargs
        self.assertTrue(reply["ephemeral"])
        reason_select = reply["view"].children[0]
        choose = click(self.channel, self.owner)
        with patch.object(ReasonSelect, "values", ["delivery"]):
            await reason_select.callback(choose)
        choose.response.defer.assert_awaited_once()
        self.assertEqual(choose.followup.send.call_args.kwargs["embed"].title, "Equipe avisada")
        self.assertEqual(message.embeds[0].fields[0].value, Stage.NOTIFIED.value[0])
        self.assertEqual(message.embeds[0].fields[2].value, "Entrega")
        another = await self.service.request_help(self.channel, message.id, "payment")
        self.assertIn("Já existe", another.title)
        self.staff.send.assert_awaited_once()
        payload = self.staff.send.call_args.kwargs
        self.assertEqual(payload["embed"].fields[0].value, "Entrega")
        self.assertEqual(payload["view"].children[0].url, self.channel.jump_url)
        self.assertEqual(payload["allowed_mentions"].to_dict(), {"parse": []})

    async def test_user_outside_ticket_and_stale_card_cannot_notify(self):
        message, _ = await self.service.ensure(self.channel)
        another = member(self.channel.guild, 8888)
        press = click(self.channel, another)
        press.message = message
        await SupportCardView(self.service).children[0].callback(press)
        self.assertNotIn("view", press.response.send_message.call_args.kwargs)
        self.assertIn("atualizado", (await self.service.request_help(self.channel, 5002, "other")).title)
        self.staff.send.assert_not_awaited()

    async def test_public_or_inappropriately_shared_destination_is_never_notified(self):
        message, _ = await self.service.ensure(self.channel)
        self.staff.overwrites_for.return_value = discord.PermissionOverwrite(view_channel=True)
        with self.assertLogs("utils.ticket_support", level="WARNING"):
            result = await self.service.request_help(self.channel, message.id, "payment")
        self.assertIn("Não enviei", result.description)
        self.staff.send.assert_not_awaited()
        self.assertEqual(message.embeds[0].fields[0].value, Stage.RECORDED.value[0])
        self.staff.overwrites_for.return_value = discord.PermissionOverwrite(view_channel=False)
        role = Mock(spec=discord.Role)
        role.id = 7000
        role.permissions = discord.Permissions.none()
        self.staff.guild.get_role = Mock(return_value=role)
        self.staff.overwrites = {role: discord.PermissionOverwrite(view_channel=True)}
        with patch.dict(os.environ, {"DISCORD_SUPPORT_STAFF_ROLE_ID": ""}):
            self.assertFalse(is_staff_destination(self.staff, self.channel.guild))
        with patch.dict(os.environ, {"DISCORD_SUPPORT_STAFF_ROLE_ID": "7000"}):
            self.assertTrue(is_staff_destination(self.staff, self.channel.guild))

    async def test_concurrent_help_requests_and_staff_status_update_same_card(self):
        message, _ = await self.service.ensure(self.channel)
        await asyncio.gather(
            self.service.request_help(self.channel, message.id, "other"),
            self.service.request_help(self.channel, message.id, "delivery"),
        )
        self.staff.send.assert_awaited_once()
        staff_user = member(self.channel.guild, 8222)
        self.channel.permissions_for.return_value = discord.Permissions(manage_channels=True)
        ctx = SimpleNamespace(channel=self.channel, author=staff_user, defer=AsyncMock(), send=AsyncMock())
        with patch("cogs.tickets.SUPPORT", self.service):
            await Tickets.ticket_status.callback(Tickets(), ctx, "aguardando-cliente")
        self.assertEqual(message.embeds[0].fields[0].value, Stage.WAITING.value[0])
        self.assertEqual(ctx.send.call_args.kwargs["view"].children[0].url, message.jump_url)
        self.channel.send.assert_awaited_once()

    async def test_owner_cannot_change_staff_stage(self):
        ctx = SimpleNamespace(channel=self.channel, author=self.owner, defer=AsyncMock(), send=AsyncMock())
        await Tickets.ticket_status.callback(Tickets(), ctx, "em-atendimento")
        ctx.defer.assert_not_awaited()
        self.assertIn("Apenas a equipe", ctx.send.call_args.kwargs["embed"].title)

    async def test_public_commands_and_bot_persistent_view(self):
        async with commands.Bot(command_prefix="/", intents=discord.Intents.none()) as client:
            from utils.utils import registerViews
            await client.add_cog(Tickets())
            self.assertIsNotNone(client.tree.get_command("ticket-status"))
            await registerViews(client)
            self.assertTrue(any(
                child.custom_id == "ticket_support:help:v1"
                for view in client.persistent_views for child in view.children
                if hasattr(child, "custom_id")
            ))

    async def test_card_timestamps_and_never_claims_payment_is_confirmed(self):
        embed = status_embed(Stage.RECORDED, reason="payment")
        self.assertEqual(embed.footer.text, FOOTER)
        self.assertIsNotNone(embed.timestamp)
        self.assertNotIn("confirmado", str(embed.to_dict()).lower())
