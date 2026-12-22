import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord
from discord.ext import commands

from cogs.tickets import Tickets
from utils.tickets import (
    CATEGORY_NAME, CloseOutcome, ConfirmClose, can_close_ticket, delete_ticket,
    format_brl, ticket_card, ticket_owner, ticket_topic,
)
from utils.views.donateViews import ChannelMenuView, selectPlan


def member(guild, member_id):
    user = Mock(spec=discord.Member)
    user.id = member_id
    user.guild = guild
    return user


def ticket(*, legacy=False, name=None, category_name=CATEGORY_NAME, owner_id=4242):
    guild = SimpleNamespace(id=1234, me=None, default_role=object())
    guild.me = member(guild, 9898)
    owner = member(guild, owner_id)
    channel = Mock(spec=discord.TextChannel)
    channel.guild = guild
    channel.category = SimpleNamespace(name=category_name)
    channel.name = name or ("📝pessoa" if legacy else f"ticket-{owner_id}")
    channel.topic = None if legacy else ticket_topic(owner_id)
    channel.overwrites = {owner: discord.PermissionOverwrite(view_channel=True, send_messages=True)}
    channel.overwrites_for.return_value = discord.PermissionOverwrite(view_channel=False)
    channel.permissions_for.return_value = discord.Permissions.none()
    channel.history.side_effect = AssertionError("Ticket closure must not read message history")
    channel.delete = AsyncMock()
    return channel, owner


def click(channel, user):
    return SimpleNamespace(
        channel=channel, user=user,
        response=SimpleNamespace(defer=AsyncMock(), edit_message=AsyncMock(), send_message=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()),
    )


class TicketPermissions(unittest.TestCase):
    def test_marked_empty_ticket_owner_and_staff(self):
        channel, owner = ticket()
        self.assertTrue(can_close_ticket(channel, owner))
        outsider = member(channel.guild, 8787)
        self.assertFalse(can_close_ticket(channel, outsider))
        channel.permissions_for.return_value = discord.Permissions(manage_channels=True)
        self.assertTrue(can_close_ticket(channel, outsider))
        self.assertFalse(can_close_ticket(channel, member(SimpleNamespace(id=8765), owner.id)))

    def test_legacy_empty_ticket_owner(self):
        channel, owner = ticket(legacy=True)
        self.assertTrue(can_close_ticket(channel, owner))
        channel.history.assert_not_called()

    def test_legacy_ignores_role_and_bot_overwrites(self):
        channel, owner = ticket(legacy=True)
        other = Mock(spec=discord.Role)
        other.id = 90
        channel.overwrites[other] = discord.PermissionOverwrite(view_channel=True, send_messages=True)
        channel.overwrites[member(channel.guild, channel.guild.me.id)] = discord.PermissionOverwrite(
            view_channel=True, send_messages=True
        )
        self.assertEqual(ticket_owner(channel), owner.id)

    def test_ambiguous_legacy_is_not_a_ticket(self):
        channel, owner = ticket(legacy=True)
        helper = member(channel.guild, 4243)
        channel.overwrites[helper] = discord.PermissionOverwrite(view_channel=True, send_messages=True)
        self.assertFalse(can_close_ticket(channel, owner))

    def test_unrelated_public_or_malformed_channel_never_closes(self):
        for args in (dict(legacy=True, name="geral"), dict(legacy=True, category_name="Atendimento")):
            channel, owner = ticket(**args)
            channel.permissions_for.return_value = discord.Permissions(manage_channels=True)
            self.assertFalse(can_close_ticket(channel, owner))
        channel, owner = ticket(legacy=True)
        channel.overwrites_for.return_value = discord.PermissionOverwrite(view_channel=True)
        self.assertFalse(can_close_ticket(channel, owner))
        channel, owner = ticket(legacy=True)
        channel.topic = "discord-store:ticket:v1;owner=???"
        self.assertFalse(can_close_ticket(channel, owner))

    def test_money_and_embed(self):
        self.assertEqual(format_brl(1250), "R$ 1.250,00")
        payload = ticket_card("Item de exemplo", 1250, "demo").to_dict()
        self.assertEqual(payload["fields"][1]["value"], "R$ 1.250,00")
        self.assertEqual(payload["footer"]["text"], "demo")
        self.assertNotIn("image", payload)


class TicketCallbacks(unittest.IsolatedAsyncioTestCase):
    async def test_hybrid_command_and_confirm_close_with_no_message(self):
        channel, owner = ticket(legacy=True)
        ctx = SimpleNamespace(channel=channel, author=owner, send=AsyncMock(), message=None)
        await Tickets.close_ticket.callback(Tickets(), ctx)
        self.assertTrue(ctx.send.call_args.kwargs["ephemeral"])
        view = ctx.send.call_args.kwargs["view"]
        self.assertIsInstance(view, ConfirmClose)
        interaction = click(channel, owner)
        events = []
        async def verify_response_first(**kwargs):
            self.assertFalse(channel.delete.called)
            events.append("ack")
        async def verify_delete_after_response(**kwargs):
            self.assertEqual(events, ["ack"])
            events.append("delete")
        interaction.response.edit_message.side_effect = verify_response_first
        channel.delete.side_effect = verify_delete_after_response
        await view.children[0].callback(interaction)
        self.assertEqual(events, ["ack", "delete"])
        channel.history.assert_not_called()
        self.assertTrue(interaction.response.edit_message.call_args.kwargs["view"] is None)

    async def test_existing_button_asks_confirmation(self):
        channel, owner = ticket()
        interaction = click(channel, owner)
        view = ChannelMenuView()
        button = next(child for child in view.children if child.custom_id == "closeticket")
        await button.callback(interaction)
        channel.delete.assert_not_awaited()
        self.assertIsInstance(interaction.response.send_message.call_args.kwargs["view"], ConfirmClose)

    async def test_cancel_and_wrong_requester_do_not_delete(self):
        channel, owner = ticket()
        view = ConfirmClose(owner.id)
        self.assertFalse(await view.interaction_check(click(channel, member(channel.guild, 65))))
        await view.children[1].callback(click(channel, owner))
        await view.children[0].callback(click(channel, owner))
        channel.delete.assert_not_awaited()

    async def test_concurrent_confirm_clicks_are_at_most_once(self):
        import asyncio
        channel, owner = ticket()
        view = ConfirmClose(owner.id)
        await asyncio.gather(
            view.children[0].callback(click(channel, owner)),
            view.children[0].callback(click(channel, owner)),
        )
        channel.delete.assert_awaited_once()

    async def test_delete_failure_gets_private_help_and_already_closed_is_handled(self):
        channel, owner = ticket()
        response = SimpleNamespace(status=403, reason="Forbidden")
        channel.delete.side_effect = discord.Forbidden(response, "missing permission")
        interaction = click(channel, owner)
        view = ConfirmClose(owner.id)
        await view.children[0].callback(interaction)
        self.assertTrue(interaction.followup.send.call_args.kwargs["ephemeral"])
        channel.delete.side_effect = discord.NotFound(SimpleNamespace(status=404, reason="Not Found"), "gone")
        self.assertIs(await delete_ticket(channel, owner), CloseOutcome.ALREADY_CLOSED)

    async def test_ticket_opening_relinks_existing_channel_without_creating_another(self):
        channel, owner = ticket()
        guild = channel.guild
        guild.categories = [SimpleNamespace(name=CATEGORY_NAME, text_channels=[channel])]
        channel.jump_url = "https://discord.com/channels/1234/1250"
        guild.create_text_channel = AsyncMock()
        interaction = click(channel, owner)
        interaction.guild = guild
        with patch.object(selectPlan, "values", ["aimcolor30d"]):
            await selectPlan().callback(interaction)
        guild.create_text_channel.assert_not_called()
        result = interaction.followup.send.call_args.kwargs
        self.assertEqual(result["view"].children[0].url, channel.jump_url)
        self.assertTrue(result["ephemeral"])

    async def test_slash_command_is_registered_when_cog_loads(self):
        async with commands.Bot(command_prefix="/", intents=discord.Intents.none()) as client:
            await client.add_cog(Tickets())
            self.assertEqual(client.tree.get_command("fechar-ticket").name, "fechar-ticket")

    async def test_created_channel_can_be_closed_when_initial_message_fails(self):
        channel, owner = ticket()
        guild = channel.guild
        guild.categories = [SimpleNamespace(name=CATEGORY_NAME, text_channels=[], overwrites={})]
        channel.jump_url = "https://discord.com/channels/1234/1250"
        channel.send = AsyncMock(side_effect=discord.Forbidden(
            SimpleNamespace(status=403, reason="Forbidden"), "missing send"
        ))
        guild.create_text_channel = AsyncMock(return_value=channel)
        interaction = click(channel, owner)
        interaction.guild = guild
        with patch.object(selectPlan, "values", ["aimcolor30d"]):
            await selectPlan().callback(interaction)
        self.assertEqual(guild.create_text_channel.call_args.kwargs["topic"], ticket_topic(owner.id))
        result = interaction.followup.send.call_args.kwargs
        self.assertIn("/fechar-ticket", result["embed"].description)
        self.assertEqual(result["view"].children[0].url, channel.jump_url)
        self.assertTrue(can_close_ticket(channel, owner))


if __name__ == "__main__":
    unittest.main()
