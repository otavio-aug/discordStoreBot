from discord.ext import commands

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


async def setup(bot):
    await bot.add_cog(Tickets())
