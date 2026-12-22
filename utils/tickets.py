"""Ticket authorization and presentation, independent of purchases and messages."""
import logging
import re
from enum import Enum, auto

import discord

CATEGORY_NAME = "🛒| Carrinho"
TOPIC_RE = re.compile(r"discord-store:ticket:v1;owner=([1-9][0-9]{0,19})")
LEGACY_NAME = re.compile(r"📝[a-z0-9_-]{0,90}", re.IGNORECASE)
BRAND = 0x5865F2
NEUTRAL = 0x4E5D78
WARNING = 0xE9A23B
log = logging.getLogger(__name__)

class CloseOutcome(Enum):
    CLOSED = auto()
    ALREADY_CLOSED = auto()
    NO_PERMISSION = auto()
    RETRY = auto()


def ticket_topic(owner_id):
    return f"discord-store:ticket:v1;owner={owner_id}"


def ticket_owner(channel):
    if not isinstance(channel, discord.TextChannel):
        return None
    topic = channel.topic or ""
    match = TOPIC_RE.fullmatch(topic)
    if match:
        # Do not treat a marked public channel as a private ticket.
        if channel.overwrites_for(channel.guild.default_role).view_channel is False:
            return int(match[1])
        return None
    # Fail closed for malformed markers. Old tickets use a distinctive name,
    # a private category and one explicit member (not role) overwrite.
    if (topic.startswith("discord-store:") or channel.category is None
            or channel.category.name != CATEGORY_NAME
            or not LEGACY_NAME.fullmatch(channel.name)
            or channel.overwrites_for(channel.guild.default_role).view_channel is not False):
        return None
    owners = [
        target.id for target, permission in channel.overwrites.items()
        if (isinstance(target, discord.Member)
            or (isinstance(target, discord.Object) and target.type is discord.Member))
        and target.id != getattr(channel.guild.me, "id", None)
        and permission.view_channel is True and permission.send_messages is True
    ]
    return owners[0] if len(owners) == 1 else None


def can_close_ticket(channel, member):
    owner_id = ticket_owner(channel)
    if owner_id is None or not isinstance(member, discord.Member):
        return False
    return member.guild.id == channel.guild.id and (
        member.id == owner_id or channel.permissions_for(member).manage_channels
    )


def card(title, description, *, color=BRAND, footer="Central de atendimento"):
    embed = discord.Embed(title=title, description=description, color=color)
    embed.set_footer(text=footer)
    return embed


def format_brl(amount):
    formatted = f"{amount:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return f"R$ {formatted}"


def ticket_card(title, amount, plan_id):
    embed = card(
        "🛒 Seu ticket está aberto",
        "Este canal é privado. Confira o resumo abaixo e use os botões para continuar ou encerrar.",
        footer=plan_id,  # Legacy checkout reads the plan from the footer.
    )
    embed.add_field(name="Item selecionado", value=title, inline=True)
    embed.add_field(name="Valor", value=format_brl(amount), inline=True)
    embed.add_field(name="Precisa de ajuda?", value="Escreva a sua dúvida aqui antes de fechar.", inline=False)
    return embed


def already_open_card():
    return card("Você já tem um ticket", "Use o botão abaixo para voltar ao seu atendimento.")


def created_card():
    return card("✅ Ticket criado", "Seu atendimento está pronto. Use o botão abaixo para abrir o canal.")


def confirmation_card():
    return card(
        "Encerrar este ticket?",
        "Isso exclui o canal. Se houver pagamento ou atendimento pendente, fale com a equipe antes de fechar.",
        color=WARNING,
    )


def unavailable_card():
    return card(
        "Não é possível fechar por aqui",
        "Use este comando em um ticket. Apenas o titular ou a equipe com permissão pode encerrá-lo.",
        color=NEUTRAL,
    )


def closing_blocker(channel, actor):
    if not can_close_ticket(channel, actor):
        return unavailable_card()
    bot_member = channel.guild.me
    if bot_member is None or not channel.permissions_for(bot_member).manage_channels:
        log.warning("ticket_close permission_check=bot_missing_manage_channels")
        return close_result(CloseOutcome.NO_PERMISSION)
    return None


async def delete_ticket(channel, actor):
    try:
        await channel.delete(reason=f"Ticket encerrado por {actor.id}")
    except discord.NotFound:
        return CloseOutcome.ALREADY_CLOSED
    except discord.Forbidden as exc:
        log.warning("ticket_close delete=forbidden status=%s code=%s", exc.status, exc.code)
        return CloseOutcome.NO_PERMISSION
    except discord.HTTPException as exc:
        log.warning("ticket_close delete=http_error status=%s code=%s", exc.status, exc.code)
        return CloseOutcome.RETRY
    return CloseOutcome.CLOSED


def close_result(outcome):
    return {
        CloseOutcome.CLOSED: None,
        CloseOutcome.ALREADY_CLOSED: card("Ticket já encerrado", "O canal não está mais disponível.", color=NEUTRAL),
        CloseOutcome.NO_PERMISSION: card(
            "Não consegui encerrar o ticket",
            "A equipe precisa permitir **Gerenciar canais** para o bot neste ticket. O canal continua aberto.",
            color=WARNING,
        ),
        CloseOutcome.RETRY: card(
            "Não consegui encerrar agora", "Tente de novo em alguns instantes.", color=WARNING
        ),
    }[outcome]


class ConfirmClose(discord.ui.View):
    def __init__(self, requester_id):
        super().__init__(timeout=60)
        self.requester_id = requester_id
        self.used = False

    async def interaction_check(self, interaction):
        if interaction.user.id == self.requester_id:
            return True
        await interaction.response.send_message(
            embed=unavailable_card(), ephemeral=True, allowed_mentions=discord.AllowedMentions.none()
        )
        return False

    @discord.ui.button(label="Fechar definitivamente", emoji="🔒", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction, button):
        if self.used:
            await interaction.response.defer()
            return
        blocker = closing_blocker(interaction.channel, interaction.user)
        if blocker is not None:
            await interaction.response.edit_message(embed=blocker, view=None)
            self.stop()
            return
        self.used = True
        # Never delete if Discord did not accept the interaction response.
        try:
            await interaction.response.edit_message(
                embed=card("Encerrando ticket…", "O canal será fechado agora.", color=NEUTRAL),
                view=None,
            )
        except discord.HTTPException as exc:
            self.used = False
            log.warning("ticket_close acknowledge=http_error status=%s code=%s", exc.status, exc.code)
            return
        self.stop()
        outcome = await delete_ticket(interaction.channel, interaction.user)
        result = close_result(outcome)
        if result is not None:
            await interaction.followup.send(embed=result, ephemeral=True)

    @discord.ui.button(label="Manter aberto", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction, button):
        if self.used:
            await interaction.response.defer()
            return
        self.used = True
        self.stop()
        await interaction.response.edit_message(
            embed=card("Ticket mantido aberto", "Você pode continuar neste canal.", color=NEUTRAL),
            view=None,
        )
