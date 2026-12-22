import sqlite3
from typing import Literal

import discord
from discord.ext import commands

from utils.ticket_support import SUPPORT, Stage, is_staff, support_error
from utils.tickets import card, can_close_ticket, ticket_owner

from utils.tickets import ConfirmClose, closing_blocker, confirmation_card


class Tickets(commands.Cog):
    @commands.hybrid_command(
        name="fechar-ticket",
        description="Encerra o ticket deste canal, mesmo sem mensagens.",
    )
    @commands.guild_only()
    async def close_ticket(self, ctx):
        # Slash invocation works even when the channel has no messages.
        blocker = closing_blocker(ctx.channel, ctx.author)
        if blocker is not None:
            await ctx.send(embed=blocker, ephemeral=True)
            return
        await ctx.send(
            embed=confirmation_card(), view=ConfirmClose(ctx.author.id), ephemeral=True
        )


    @commands.hybrid_command(
        name="ticket-status",
        description="Abre o cartão do ticket. A equipe também pode mudar o status.",
    )
    @commands.guild_only()
    async def ticket_status(
        self, ctx, estado: Literal["mostrar", "em-atendimento", "aguardando-cliente"] = "mostrar",
    ):
        if ticket_owner(ctx.channel) is None or not (
            can_close_ticket(ctx.channel, ctx.author) or is_staff(ctx.channel, ctx.author)
        ):
            await ctx.send(embed=unavailable_card(), ephemeral=True)
            return
        change = {"em-atendimento": Stage.IN_PROGRESS, "aguardando-cliente": Stage.WAITING}.get(estado)
        if change is not None and not is_staff(ctx.channel, ctx.author):
            await ctx.send(
                embed=card("Apenas a equipe altera essa etapa", "Use `/ticket-status` para ver o acompanhamento."),
                ephemeral=True,
            )
            return
        await ctx.defer(ephemeral=True)
        try:
            if change is None:
                message, pinned = await SUPPORT.ensure(ctx.channel)
            else:
                message, pinned = await SUPPORT.staff_stage(ctx.channel, change)
        except (discord.HTTPException, OSError, ValueError, sqlite3.Error):
            await ctx.send(embed=support_error(), ephemeral=True)
            return

        view = discord.ui.View(timeout=None)
        view.add_item(discord.ui.Button(label="Abrir acompanhamento", url=message.jump_url))
        description = "O cartão está fixado neste canal." if pinned else (
            "O cartão está disponível, mas o bot não conseguiu fixá-lo. Use o botão abaixo para abrir."
        )
        await ctx.send(
            embed=card("Acompanhamento do ticket" if change is None else "Status atualizado", description),
            view=view, ephemeral=True,
        )


async def setup(bot):
    await bot.add_cog(Tickets())
