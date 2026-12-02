import asyncio
import logging
import re
import sqlite3

import discord
from discord import app_commands
from discord.ext import commands, tasks

from database.ranking import (
    agora_loja, compradores_do_mes, esquecer_painel, mes_anterior,
    paineis_salvos, salvar_painel,
)
from utils.permissions import is_staff

log = logging.getLogger(__name__)


async def montar_ranking(mes):
    compradores = await compradores_do_mes(mes)
    embed = discord.Embed(title=f"🏆 Top compradores • {mes}", color=discord.Color.gold())
    if compradores:
        linhas = []
        for posicao, (usuario, robux, centavos, compras) in enumerate(compradores, 1):
            reais, fracao = divmod(centavos, 100)
            dinheiro = f"{reais:,}".replace(",", ".") + f",{fracao:02d}"
            quantidade = f"{robux:,}".replace(",", ".")
            linhas.append(f"**{posicao}.** <@{usuario}>\n{quantidade} Robux • R$ {dinheiro} • {compras} compra(s)")
        embed.description = "\n\n".join(linhas)
    else:
        embed.description = "Nenhuma compra registrada neste mês."
    embed.set_footer(text="Top 10 por valor gasto • Horário de Cuiabá")
    return embed


class Ranking(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.lock = asyncio.Lock()

    async def cog_load(self):
        self.atualizar.start()

    def cog_unload(self):
        self.atualizar.cancel()

    async def publicar(self, interaction):
        await interaction.response.defer(ephemeral=True)
        canal = interaction.channel
        async with self.lock:
            paineis = dict(await paineis_salvos())
            embed = await montar_ranking(agora_loja().strftime("%m/%Y"))
            try:
                if canal.id in paineis:
                    try:
                        await canal.get_partial_message(paineis[canal.id]).edit(embed=embed)
                        return await interaction.followup.send("Painel deste canal atualizado.", ephemeral=True)
                    except discord.NotFound:
                        pass
                mensagem = await canal.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
                try:
                    await salvar_painel(canal.id, mensagem.id)
                except sqlite3.Error:
                    await mensagem.delete()
                    raise
            except discord.HTTPException:
                return await interaction.followup.send("Confira as permissões do bot para ver o canal, enviar mensagens e inserir links.", ephemeral=True)
        await interaction.followup.send("Painel de compradores publicado neste canal.", ephemeral=True)

    @tasks.loop(minutes=5)
    async def atualizar(self):
        try:
            async with self.lock:
                paineis = await paineis_salvos()
                if not paineis:
                    return
                embed = await montar_ranking(agora_loja().strftime("%m/%Y"))
                for canal_id, mensagem_id in paineis:
                    try:
                        canal = self.bot.get_partial_messageable(canal_id)
                        await canal.get_partial_message(mensagem_id).edit(embed=embed)
                    except discord.NotFound:
                        await esquecer_painel(canal_id, mensagem_id)
                    except discord.HTTPException:
                        log.exception("Falha ao atualizar painel de ranking no canal %s", canal_id)
        except sqlite3.Error:
            log.exception("Falha ao consultar o banco do ranking mensal")

    @atualizar.before_loop
    async def aguardar_discord(self):
        await self.bot.wait_until_ready()

    @app_commands.command(name="ranking", description="Mostra o top de compradores do mês atual.")
    async def ranking(self, interaction: discord.Interaction):
        if not await is_staff(interaction):
            return await interaction.response.send_message("Comando reservado à equipe.", ephemeral=True)
        await interaction.response.send_message(embed=await montar_ranking(agora_loja().strftime("%m/%Y")))

    @app_commands.command(name="ranking_passado", description="Mostra o top do mês passado ou de outro mês encerrado.")
    @app_commands.describe(mes="Mês opcional no formato MM/AAAA")
    async def passado(self, interaction: discord.Interaction, mes: str | None = None):
        hoje = agora_loja().date()
        mes = mes_anterior(hoje) if mes is None else mes.strip()
        if not re.fullmatch(r"(0[1-9]|1[0-2])/[0-9]{4}", mes):
            return await interaction.response.send_message("Informe o mês no formato MM/AAAA.", ephemeral=True)
        if (int(mes[3:]), int(mes[:2])) >= (hoje.year, hoje.month):
            return await interaction.response.send_message("Escolha um mês que já terminou.", ephemeral=True)
        await interaction.response.send_message(embed=await montar_ranking(mes))


async def setup(bot):
    await bot.add_cog(Ranking(bot))
