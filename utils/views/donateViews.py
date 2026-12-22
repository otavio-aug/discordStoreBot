import discord
from discord.ui import Button, View, Select
import utils.utils as utils
import asyncio
import sqlite3
from utils.ticket_support import SUPPORT, configured_staff_role_id
from utils.tickets import (
    CATEGORY_NAME, WARNING, ConfirmClose, already_open_card, closing_blocker,
    card, confirmation_card, created_card, format_brl, ticket_card, ticket_owner,
    ticket_topic,
)

plans = {
    "aimcolor30d": {"title": "Aimcolor 30 dias", "value": 100},
    "aimcolor15d": {"title": "Aimcolor 7 dias", "value": 50},
    "aimcolor7d": {"title": "Aimcolor trial 1 dia", "value": 15},
}



class donateView(View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(selectPlan())

class ChannelCreationView(View):
    def __init__(self, channelUrl):
        super().__init__(timeout=None)
        self.add_item(Button(label="Abrir meu ticket", emoji="↗️", url=channelUrl, style=discord.ButtonStyle.link))

class ChannelMenuView(View):
    def __init__(self):
        super().__init__(timeout=None)
    
    
    async def reactivateButton(self, button: Button, message: discord.Message):
        await asyncio.sleep(900)

        button.disabled = False

        await message.edit(view=self)

    @discord.ui.button(label="Continuar compra", style=discord.ButtonStyle.green, custom_id="continuepurchase")
    async def continuePurchasebutton(self, interaction: discord.Interaction, button: Button):
        button.disabled = True
        await interaction.response.edit_message(view=self)

        interaction.client.loop.create_task(self.reactivateButton(button, interaction.message))

        embed = interaction.message.embeds[0]
        footerText = embed.footer.text
        plan = plans[footerText]
        if(plan):
            url = utils.createCheckoutSession(plan["title"], f"Valor: R${plan["value"]}", plan["value"], footerText, interaction.channel.id, interaction.guild.id, interaction.user.name)
            embed = discord.Embed(
                title="Quase lá! 😚",
                description=f"[Clique aqui para ser redirecionado para a plataforma que cuidará do processo de pagamento]({url})",
                color=discord.Color.blue()
            )
            embed.set_footer(text="Seus dados estão seguros, todo o processo de pagamento é processado pela plataforma Stripe.\nO produto será enviado no canal logo após a confirmação do envio ser realizada pela plataforma.")
            embed.set_image(url="https://media3.giphy.com/media/v1.Y2lkPTc5MGI3NjExZXo3YzQzcGdnNmk5ZWR3NnljZmsyZGg2bzNrdWs2cXFob2c1MGN4YyZlcD12MV9pbnRlcm5hbF9naWZfYnlfaWQmY3Q9Zw/3o7btMCltyDvSgF92E/giphy.webp")

            await interaction.channel.send(embed=embed)
        else:
            await interaction.followup.send("Error with productid.")
            

    @discord.ui.button(label="Fechar ticket", style=discord.ButtonStyle.danger, custom_id="closeticket")
    async def deleteChannelButton(self, interaction: discord.Interaction, button: Button):
        blocker = closing_blocker(interaction.channel, interaction.user)
        if blocker is not None:
            await interaction.response.send_message(embed=blocker, ephemeral=True)
            return
        await interaction.response.send_message(
            embed=confirmation_card(), view=ConfirmClose(interaction.user.id), ephemeral=True
        )

class selectPlan(Select):
    def __init__(self):
        options = []

        for plan_key, plan_data in plans.items():
            option = discord.SelectOption(
                label=plan_data["title"],
                description=format_brl(plan_data["value"]),
                value=plan_key
            )
            options.append(option)

        super().__init__(placeholder="Assinaturas disponíveis", min_values=1, max_values=1, options=options, custom_id="selectplan")

    _creating = set()

    async def callback(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message(
                embed=card("Abra o painel no servidor", "A criação de tickets não funciona por DM."),
                ephemeral=True,
            )
            return
        category = discord.utils.get(guild.categories, name=CATEGORY_NAME)
        if category is None or guild.me is None:
            await interaction.response.send_message(
                embed=card("Atendimento indisponível", "A equipe precisa configurar a categoria de tickets.", color=WARNING),
                ephemeral=True,
            )
            return

        plan_id = self.values[0] if self.values else None
        plan = plans.get(plan_id)
        if plan is None:
            await interaction.response.send_message(
                embed=card("Seleção indisponível", "Volte ao painel e faça uma nova seleção.", color=WARNING),
                ephemeral=True,
            )
            return

        member_id = interaction.user.id
        key = (guild.id, member_id)
        if key in self._creating:
            await interaction.response.send_message(
                embed=card("Estamos abrindo seu ticket", "Aguarde a confirmação antes de tentar novamente."),
                ephemeral=True,
            )
            return
        self._creating.add(key)
        try:
            await interaction.response.defer(ephemeral=True, thinking=True)
            for channel in category.text_channels:
                if ticket_owner(channel) == member_id:
                    await interaction.followup.send(
                        embed=already_open_card(), view=ChannelCreationView(channel.jump_url), ephemeral=True
                    )
                    return

            overwrites = dict(category.overwrites)
            overwrites.update({
                guild.default_role: discord.PermissionOverwrite(view_channel=False),
                interaction.user: discord.PermissionOverwrite(
                    view_channel=True, send_messages=True, read_message_history=True
                ),
                guild.me: discord.PermissionOverwrite(
                    view_channel=True, send_messages=True, read_message_history=True, manage_channels=True
                ),
            })
            # Restrict private tickets to their owner and staff explicitly allowed in the category.
            staff_role_id = configured_staff_role_id(guild)
            overwrites = {
                target: perm for target, perm in overwrites.items()
                if target in (guild.default_role, interaction.user, guild.me)
                or (isinstance(target, discord.Role) and (
                    target.permissions.manage_channels
                    or (target.id == staff_role_id and perm.view_channel is True)
                ))
            }
            try:
                channel = await guild.create_text_channel(
                    name=f"ticket-{member_id}", topic=ticket_topic(member_id),
                    category=category, overwrites=overwrites,
                )
            except discord.HTTPException:
                await interaction.followup.send(
                    embed=card("Não consegui abrir o ticket",
                               "Tente novamente ou peça à equipe para verificar as permissões do bot.",
                               color=WARNING),
                    ephemeral=True,
                )
                return

            try:
                await channel.send(
                    view=ChannelMenuView(), embed=ticket_card(plan["title"], plan["value"], plan_id),
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                result = created_card()
            except discord.HTTPException:
                result = card(
                    "O canal foi criado sem a mensagem inicial",
                    "Abra o canal para falar com a equipe. Se quiser encerrá-lo, use `/fechar-ticket`.",
                    color=WARNING,
                )
            try:
                _, pinned = await SUPPORT.ensure(channel)
                if not pinned:
                    result.add_field(
                        name="Acompanhamento",
                        value="O cartão está no ticket, mas não consegui fixá-lo. Use `/ticket-status` para encontrá-lo.",
                        inline=False,
                    )
            except (discord.HTTPException, OSError, ValueError, sqlite3.Error):
                result.add_field(
                    name="Acompanhamento",
                    value="Não consegui preparar o cartão. Tente `/ticket-status` no canal.",
                    inline=False,
                )
            await interaction.followup.send(
                embed=result, view=ChannelCreationView(channel.jump_url), ephemeral=True
            )
        finally:
            self._creating.discard(key)
