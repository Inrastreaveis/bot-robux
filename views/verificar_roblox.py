import asyncio
import os
import secrets
from datetime import datetime, timedelta, timezone

import aiohttp
import discord

COMUNIDADES = {"857720455": "Campany", "1049350210": "KageNexus"}


async def nome_atual(session, group_id):
    try:
        async with session.get(f"https://apis.roblox.com/cloud/v2/groups/{group_id}", headers={"x-api-key": ROBLOX_API_KEY}) as response:
            if response.status == 200:
                nome = (await response.json()).get("displayName")
                if nome:
                    return nome
    except (aiohttp.ClientError, TimeoutError, ValueError):
        pass
    return f"{COMUNIDADES[group_id]} (nome atual indisponível)"


ROBLOX_API_KEY = os.getenv("ROBLOX_API_KEY", "").strip()


async def buscar_id_roblox(username: str):
    """Converte o nome de usuário Roblox em userId."""
    url = "https://users.roblox.com/v1/usernames/users"
    payload = {"usernames": [username], "excludeBannedUsers": False}
    timeout = aiohttp.ClientTimeout(total=15)

    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(url, json=payload) as response:
            if response.status != 200:
                raise RuntimeError(
                    f"Não consegui consultar o usuário Roblox (HTTP {response.status})."
                )
            data = await response.json()

    usuarios = data.get("data", [])
    if not usuarios:
        return None, None
    return int(usuarios[0]["id"]), usuarios[0].get("name", username)


async def consultar_entrada_grupo(session, group_id: str, user_id: int):
    """Consulta a associação e a data de entrada, quando a API fornece createTime."""
    url = f"https://apis.roblox.com/cloud/v2/groups/{group_id}/memberships"
    params = {
        "filter": f"user == 'users/{user_id}'",
        "maxPageSize": "10",
    }

    async with session.get(
        url,
        params=params,
        headers={"x-api-key": ROBLOX_API_KEY},
    ) as response:
        if response.status == 401:
            raise RuntimeError("Chave Roblox inválida ou não autorizada (HTTP 401).")
        if response.status == 403:
            raise RuntimeError(
                "A Roblox negou o acesso (HTTP 403). Confira as permissões de leitura das duas comunidades."
            )
        if response.status == 429:
            raise RuntimeError("Limite de consultas Roblox atingido. Tente novamente em alguns instantes.")
        if response.status != 200:
            body = (await response.text())[:250]
            raise RuntimeError(f"Erro na API Roblox (HTTP {response.status}): {body}")
        data = await response.json()

    memberships = data.get("groupMemberships", [])
    if not memberships:
        return {"membro": False, "createTime": None}
    return {
        "membro": True,
        "createTime": memberships[0].get("createTime"),
    }


def calcular_dias(create_time: str):
    entrada = datetime.fromisoformat(create_time.replace("Z", "+00:00"))
    if entrada.tzinfo is None:
        entrada = entrada.replace(tzinfo=timezone.utc)
    agora = datetime.now(timezone.utc)
    return max(0, (agora - entrada).days), entrada


class ConfirmarConta(discord.ui.View):
    def __init__(self, discord_id, roblox_id, cargo):
        super().__init__(timeout=600)
        self.discord_id = discord_id
        self.roblox_id = roblox_id
        self.cargo = cargo
        self.codigo = "RBX-" + secrets.token_hex(8)

    @discord.ui.button(label="Confirmar minha conta", style=discord.ButtonStyle.primary)
    async def confirmar(self, interaction, button):
        await interaction.response.defer(ephemeral=True)
        if interaction.user.id != self.discord_id:
            return await interaction.followup.send("Abra sua própria verificação.", ephemeral=True)
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
                async with session.get(f"https://users.roblox.com/v1/users/{self.roblox_id}") as resposta:
                    resposta.raise_for_status()
                    perfil = await resposta.json()
        except (aiohttp.ClientError, TimeoutError, ValueError):
            return await interaction.followup.send("Falha ao ler o perfil. Tente novamente.", ephemeral=True)
        if self.codigo not in (perfil.get("description") or ""):
            return await interaction.followup.send("Código ainda não encontrado na descrição. Salve o perfil e tente novamente.", ephemeral=True)
        try:
            await interaction.user.add_roles(self.cargo, reason="Conta Roblox confirmada com mais de 15 dias na comunidade")
        except discord.HTTPException:
            return await interaction.followup.send("Falha ao atribuir o cargo. Peça à equipe para conferir as permissões e a hierarquia do bot.", ephemeral=True)
        self.stop()
        await interaction.edit_original_response(content="Cargo atribuído! Você já pode tirar o código do perfil.", view=None)


class VerificarRobloxModal(discord.ui.Modal, title="Verificar tempo nas comunidades"):
    username = discord.ui.TextInput(
        label="Seu nome de usuário do Roblox",
        placeholder="Digite seu usuário (não o nome de exibição)",
        min_length=3,
        max_length=20,
        required=True,
    )

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)

        if not ROBLOX_API_KEY:
            return await interaction.followup.send(
                "⚠️ O administrador precisa configurar `ROBLOX_API_KEY` no arquivo `.env` "
                "com uma chave Open Cloud autorizada a ler as duas comunidades.",
                ephemeral=True,
            )

        try:
            user_id, nome_real = await buscar_id_roblox(str(self.username).strip())
            if user_id is None:
                return await interaction.followup.send(
                    "❌ Não encontrei esse nome de usuário no Roblox. Confira a escrita.",
                    ephemeral=True,
                )

            timeout = aiohttp.ClientTimeout(total=20)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                resultados = await asyncio.gather(
                    *[
                        consultar_entrada_grupo(session, group_id, user_id)
                        for group_id in COMUNIDADES
                    ], return_exceptions=True
                )

                nomes = await asyncio.gather(*(nome_atual(session, gid) for gid in COMUNIDADES))

            embed = discord.Embed(
                title="🔎 Resultado da verificação Roblox",
                description=(
                    f"**Conta:** [{discord.utils.escape_markdown(nome_real)}]"
                    f"(https://www.roblox.com/users/{user_id}/profile)\n"
                    f"**ID Roblox:** `{user_id}`"
                ),
                color=discord.Color.blurple(),
            )

            elegivel = False
            for nome_comunidade, resultado in zip(nomes, resultados):
                if isinstance(resultado, Exception):
                    valor = str(resultado) if isinstance(resultado, RuntimeError) else "Consulta indisponível. Tente novamente."
                elif not resultado["membro"]:
                    valor = "❌ Não participa desta comunidade"
                elif not resultado["createTime"]:
                    valor = "⚠️ Participa, mas a data de entrada não está disponível na API"
                else:
                    dias, entrada = calcular_dias(resultado["createTime"])
                    elegivel |= datetime.now(timezone.utc) - entrada > timedelta(days=15)
                    valor = (
                        f"**{dias} dias**\n"
                        f"Entrada: {discord.utils.format_dt(entrada, style='d')}"
                    )
                embed.add_field(name=nome_comunidade, value=valor, inline=False)

            embed.set_footer(text="Resultado visível somente para você.")
            view = None
            if elegivel and interaction.guild:
                cargo_id = os.getenv("CARGO_MAIS_15_DIAS_ID", "").strip()
                cargo = interaction.guild.get_role(int(cargo_id)) if cargo_id.isdecimal() else None
                if cargo is None:
                    aviso = "Você já atingiu o prazo. A equipe precisa configurar CARGO_MAIS_15_DIAS_ID."
                elif cargo in interaction.user.roles:
                    aviso = f"Você já tem o cargo {cargo.mention}."
                else:
                    view = ConfirmarConta(interaction.user.id, user_id, cargo)
                    aviso = (f"Para receber {cargo.mention}, coloque `{view.codigo}` na descrição "
                             "do seu perfil Roblox e clique em **Confirmar minha conta** em até 10 minutos.")
                embed.add_field(name="Cargo de mais de 15 dias", value=aviso, inline=False)
            await interaction.followup.send(embed=embed, ephemeral=True, view=view or discord.utils.MISSING)

        except RuntimeError as erro:
            await interaction.followup.send(f"❌ {erro}", ephemeral=True)
        except (aiohttp.ClientError, TimeoutError):
            await interaction.followup.send(
                "❌ Não consegui conectar aos serviços do Roblox. Tente novamente mais tarde.",
                ephemeral=True,
            )
        except Exception:
            await interaction.followup.send(
                "❌ Ocorreu um erro inesperado durante a verificação.",
                ephemeral=True,
            )
