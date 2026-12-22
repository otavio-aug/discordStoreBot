"""A persistent Discord status card and low-noise requests for human support."""
import asyncio
import logging
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from weakref import WeakValueDictionary

import discord

from utils.ticket_support_store import SupportCardStore
from utils.tickets import BRAND, NEUTRAL, WARNING, card, can_close_ticket, ticket_owner

log = logging.getLogger(__name__)
TITLE = "🎫 Acompanhamento do ticket"
FOOTER = "Central de atendimento • Status do ticket"
NO_MENTIONS = discord.AllowedMentions.none()
REASONS = {
    "payment": "Pagamento",
    "delivery": "Entrega",
    "other": "Outra dúvida",
}


class Stage(Enum):
    OPEN = ("Ticket aberto", "Escreva sua dúvida neste canal ou escolha **Preciso de ajuda**.", BRAND)
    RECORDED = ("Pedido registrado", "Seu pedido está neste ticket. Se precisar, fale com a equipe pelo canal habitual.", WARNING)
    NOTIFIED = ("Equipe avisada", "A equipe recebeu o motivo. Aguarde uma resposta neste ticket.", WARNING)
    IN_PROGRESS = ("Em atendimento", "Quando houver uma resposta, ela aparecerá neste ticket.", BRAND)
    WAITING = ("Aguardando você", "Confira a última mensagem da equipe e responda neste ticket.", NEUTRAL)


@dataclass(frozen=True)
class RequestResult:
    title: str
    description: str


def status_embed(stage, *, reason=None):
    label, step, color = stage.value
    embed = card(TITLE, "Acompanhe o atendimento sem precisar procurar avisos na conversa.", color=color, footer=FOOTER)
    embed.timestamp = datetime.now(timezone.utc)
    embed.add_field(name="Status", value=label, inline=False)
    embed.add_field(name="Próximo passo", value=step, inline=False)
    if reason in REASONS:
        embed.add_field(name="Motivo", value=REASONS[reason], inline=False)
    return embed


def _read_card(message, bot_id):
    if message.author.id != bot_id or not message.embeds:
        return None
    embed = message.embeds[0]
    if embed.title != TITLE or embed.footer.text != FOOTER:
        return None
    fields = {field.name: field.value for field in embed.fields}
    stage = next((stage for stage in Stage if stage.value[0] == fields.get("Status")), None)
    if stage is None:
        return None
    reason = next((key for key, label in REASONS.items() if label == fields.get("Motivo")), None)
    return stage, reason


def configured_staff_role_id(guild):
    raw = os.getenv("DISCORD_SUPPORT_STAFF_ROLE_ID", "").strip()
    if (raw.isascii() and raw.isdecimal() and len(raw) <= 20
            and 0 < int(raw) < (1 << 64) and int(raw) != guild.id
            and guild.get_role(int(raw)) is not None):
        return int(raw)
    return None


def is_staff(channel, actor):
    if (not isinstance(channel, discord.TextChannel)
            or not isinstance(actor, discord.Member) or actor.guild.id != channel.guild.id):
        return False
    perms = channel.permissions_for(actor)
    staff_role_id = configured_staff_role_id(channel.guild)
    return perms.manage_channels or (
        perms.view_channel and staff_role_id is not None
        and any(role.id == staff_role_id for role in actor.roles)
    )


def is_staff_destination(channel, guild):
    if not isinstance(channel, discord.TextChannel) or channel.guild.id != guild.id:
        return False
    if channel.overwrites_for(guild.default_role).view_channel is not False:
        return False
    # An explicit allow for a non-staff role or unknown member is unsafe.
    bot_id = getattr(guild.me, "id", None)
    staff_role_id = configured_staff_role_id(guild)
    for target, permissions in channel.overwrites.items():
        if permissions.view_channel is not True or target.id == bot_id:
            continue
        if isinstance(target, discord.Role):
            if not (target.id == staff_role_id or target.permissions.manage_channels
                    or target.permissions.administrator):
                return False
        elif isinstance(target, discord.Member):
            if not is_staff(channel, target):
                return False
        else:
            return False
    return True


class SupportCards:
    def __init__(self, store=None, staff_channel_id=None):
        self.store = store if store is not None else SupportCardStore()
        self.staff_channel_id = staff_channel_id
        self._locks = WeakValueDictionary()

    def _lock(self, channel_id):
        return self._locks.setdefault(channel_id, asyncio.Lock())

    async def _pin(self, message):
        if message.pinned:
            return True
        try:
            await message.pin(reason="Fixar acompanhamento do ticket")
            return True
        except discord.HTTPException as exc:
            log.warning("ticket_status pin_failed status=%s code=%s", exc.status, exc.code)
            return False

    async def _get_or_create(self, channel):
        bot_id = channel.guild.me.id
        message_id = await asyncio.to_thread(self.store.get, channel.id)
        if message_id is not None:
            try:
                existing = await channel.fetch_message(message_id)
            except discord.NotFound:
                pass
            else:
                if _read_card(existing, bot_id) is None:
                    raise ValueError("Stored message is not this bot's status card")
                return existing

        try:
            pins = await channel.pins()
        except discord.Forbidden:
            pins = []
        for existing in pins:
            if _read_card(existing, bot_id) is not None:
                await asyncio.to_thread(self.store.put, channel.id, existing.id)
                return existing

        new_message = await channel.send(
            embed=status_embed(Stage.OPEN), view=SupportCardView(self), allowed_mentions=NO_MENTIONS,
        )
        await asyncio.to_thread(self.store.put, channel.id, new_message.id)
        return new_message

    async def ensure(self, channel):
        async with self._lock(channel.id):
            message = await self._get_or_create(channel)
            return message, await self._pin(message)

    async def _edit(self, message, stage, reason=None):
        await message.edit(embed=status_embed(stage, reason=reason), allowed_mentions=NO_MENTIONS)

    async def staff_stage(self, channel, stage):
        if stage not in (Stage.IN_PROGRESS, Stage.WAITING):
            raise ValueError("Unsupported staff transition")
        async with self._lock(channel.id):
            message = await self._get_or_create(channel)
            _, reason = _read_card(message, channel.guild.me.id)
            await self._edit(message, stage, reason)
            return message, await self._pin(message)

    async def _alert_staff(self, channel, reason):
        raw = self.staff_channel_id
        if raw is None:
            raw = os.getenv("DISCORD_SUPPORT_STAFF_CHANNEL_ID", "").strip()
        if (not str(raw).isascii() or not str(raw).isdecimal()
                or len(str(raw)) > 20 or not 0 < int(raw) < (1 << 64)):
            return False
        guild = channel.guild
        staff = guild.get_channel(int(raw))
        if getattr(staff, "id", None) == channel.id or not is_staff_destination(staff, guild):
            log.warning("ticket_support staff_channel_missing_or_not_private")
            return False
        embed = card(
            "Novo pedido de ajuda", "Abra o ticket para acompanhar e responder por lá.", color=WARNING,
        )
        embed.add_field(name="Motivo", value=REASONS[reason], inline=False)
        view = discord.ui.View(timeout=None)
        view.add_item(discord.ui.Button(label="Abrir ticket", url=channel.jump_url))
        try:
            await staff.send(embed=embed, view=view, allowed_mentions=NO_MENTIONS)
        except discord.HTTPException as exc:
            log.warning("ticket_support staff_send_failed status=%s code=%s", exc.status, exc.code)
            return False
        return True

    async def request_help(self, channel, message_id, reason):
        if reason not in REASONS:
            raise ValueError("Unknown support reason")
        async with self._lock(channel.id):
            message = await self._get_or_create(channel)
            if message.id != message_id:
                return RequestResult("Cartão atualizado", "Abra o cartão atual com `/ticket-status` e tente de novo.")
            stage, _ = _read_card(message, channel.guild.me.id)
            if stage in (Stage.RECORDED, Stage.NOTIFIED, Stage.IN_PROGRESS):
                return RequestResult("Já existe um pedido neste ticket", "Use este canal para completar as informações.")
            # Record first; one open request cannot fan out to repeated notifications.
            await self._edit(message, Stage.RECORDED, reason)
            if not await self._alert_staff(channel, reason):
                return RequestResult("Pedido registrado no ticket", "Não enviei aviso à equipe. Se precisar, fale pelo canal habitual.")
            try:
                await self._edit(message, Stage.NOTIFIED, reason)
            except discord.HTTPException as exc:
                log.warning("ticket_status notified_card_edit_failed status=%s code=%s", exc.status, exc.code)
                return RequestResult("Equipe avisada", "O aviso foi enviado, mas não consegui atualizar o cartão.")
            return RequestResult("Equipe avisada", "O motivo foi encaminhado. Aguarde por aqui.")


def support_error():
    return card("Não consegui atualizar o atendimento", "Tente de novo ou escreva a sua dúvida neste ticket.", color=WARNING)


def valid_requester(interaction):
    channel = interaction.channel
    return can_close_ticket(channel, interaction.user) and ticket_owner(channel) == interaction.user.id


class ReasonSelect(discord.ui.Select):
    def __init__(self, support, owner_id, channel_id, message_id):
        self.support = support
        self.owner_id = owner_id
        self.channel_id = channel_id
        self.message_id = message_id
        super().__init__(
            placeholder="Qual é o motivo?", min_values=1, max_values=1,
            options=[discord.SelectOption(label=label, value=key) for key, label in REASONS.items()],
        )

    async def callback(self, interaction):
        if (interaction.user.id != self.owner_id
                or getattr(interaction.channel, "id", None) != self.channel_id
                or not valid_requester(interaction)):
            await interaction.response.send_message(embed=card("Pedido não autorizado", "Somente o titular pode pedir ajuda aqui."), ephemeral=True)
            return
        reason = self.values[0] if self.values else None
        if reason not in REASONS:
            await interaction.response.send_message(embed=support_error(), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            result = await self.support.request_help(interaction.channel, self.message_id, reason)
        except (discord.HTTPException, OSError, ValueError, sqlite3.Error) as exc:
            log.warning("ticket_support request_failed type=%s", type(exc).__name__)
            await interaction.followup.send(embed=support_error(), ephemeral=True)
            return
        await interaction.followup.send(embed=card(result.title, result.description), ephemeral=True)


class SupportCardView(discord.ui.View):
    def __init__(self, support=None):
        super().__init__(timeout=None)
        self.support = support if support is not None else SUPPORT

    @discord.ui.button(label="Preciso de ajuda", emoji="💬", style=discord.ButtonStyle.primary, custom_id="ticket_support:help:v1")
    async def ask_help(self, interaction, button):
        if not valid_requester(interaction) or interaction.message is None:
            await interaction.response.send_message(
                embed=card("Pedido não autorizado", "Somente o titular pode pedir ajuda aqui."), ephemeral=True
            )
            return
        choose = discord.ui.View(timeout=120)
        choose.add_item(ReasonSelect(self.support, interaction.user.id, interaction.channel.id, interaction.message.id))
        await interaction.response.send_message(
            embed=card("Como podemos ajudar?", "Escolha um motivo. Não envie senhas nem dados de pagamento."),
            view=choose, ephemeral=True,
        )


SUPPORT = SupportCards()
