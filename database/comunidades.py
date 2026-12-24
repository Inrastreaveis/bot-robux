"""Vínculos Discord/Roblox no mesmo SQLite da loja."""
import aiosqlite
from database import database


async def preparar():
    async with aiosqlite.connect(database.DATABASE) as db:
        await db.execute("""CREATE TABLE IF NOT EXISTS membros_roblox (
            guild_id INTEGER NOT NULL, discord_id INTEGER NOT NULL, roblox_id INTEGER NOT NULL,
            nick TEXT NOT NULL, campany REAL, kage REAL, proxima REAL, estado TEXT NOT NULL,
            PRIMARY KEY(guild_id,discord_id), UNIQUE(guild_id,roblox_id))""")
        await db.execute("""CREATE INDEX IF NOT EXISTS membros_prazo ON membros_roblox(guild_id,proxima)""")
        await db.commit()


async def vinculo(guild, usuario):
    async with aiosqlite.connect(database.DATABASE) as db:
        db.row_factory = aiosqlite.Row
        return await (await db.execute("SELECT * FROM membros_roblox WHERE guild_id=? AND discord_id=?",
                                       (guild, usuario))).fetchone()


async def salvar_vinculo(guild, usuario, roblox_id, nick, campany, kage, proxima, estado):
    async with aiosqlite.connect(database.DATABASE) as db:
        await db.execute("""INSERT INTO membros_roblox VALUES(?,?,?,?,?,?,?,?)
            ON CONFLICT(guild_id,discord_id) DO UPDATE SET roblox_id=excluded.roblox_id,
            nick=excluded.nick, campany=excluded.campany, kage=excluded.kage,
            proxima=excluded.proxima, estado=excluded.estado""",
            (guild, usuario, roblox_id, nick, campany, kage, proxima, estado))
        await db.commit()


async def agendar(guild, usuario, instante, estado=None):
    async with aiosqlite.connect(database.DATABASE) as db:
        await db.execute("""UPDATE membros_roblox SET proxima=?,estado=coalesce(?,estado)
            WHERE guild_id=? AND discord_id=?""", (instante, estado, guild, usuario))
        await db.commit()


async def vencidos(guild, agora):
    async with aiosqlite.connect(database.DATABASE) as db:
        return [r[0] for r in await (await db.execute("""SELECT discord_id FROM membros_roblox
            WHERE guild_id=? AND proxima<=? ORDER BY proxima LIMIT 40""", (guild, agora))).fetchall()]
