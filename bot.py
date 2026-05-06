import os
import re
import hashlib
import asyncio
from datetime import datetime, timezone
from typing import Optional, Dict, Any, List

import aiosqlite
import feedparser
import discord
from discord import app_commands
from discord.ext import commands
from bs4 import BeautifulSoup

# =========================
# ENV CONFIG
# =========================
TOKEN = os.getenv("DISCORD_TOKEN")

NEWS_CHANNEL_ID = int(os.getenv("NEWS_CHANNEL_ID", "0"))          # required
INTEL_CHANNEL_ID = int(os.getenv("INTEL_CHANNEL_ID", "0"))        # optional
LOG_CHANNEL_ID = int(os.getenv("NEWS_LOG_CHANNEL_ID", "0"))       # optional

POLL_MINUTES = int(os.getenv("NEWS_POLL_MINUTES", "10"))
MAX_POSTS_PER_RUN = int(os.getenv("NEWS_MAX_POSTS_PER_RUN", "5"))
DB_PATH = os.getenv("NEWS_DB_PATH", "news.db")

ACCENT_NEWS = 0xC0FF03
ACCENT_INTEL = 0xFF4D4D

USER_AGENT = "MARATHON-CIS-NewsBot/1.0"

# =========================
# FILTERS (tune here)
# =========================
# Must contain "marathon" to pass
REQUIRE_KEYWORD = "marathon"

# What counts as official news-like
NEWS_MARKERS = [
    "bungie.net", "bungie",
    "announce", "announcement",
    "trailer", "vidoc", "developer", "dev",
    "blog", "update", "patch", "hotfix",
    "release notes"
]

# What counts as intel/leaks-like
INTEL_MARKERS = [
    "leak", "insider", "rumor", "rumour",
    "datamine", "datamined", "unconfirmed",
    "утеч", "инсайд", "слив", "датамайн", "слух"
]

# Typical user chatter we don't want
USER_NOISE = [
    "i ", "i'm", "my ", "me ",
    "anyone else", "help", "question", "why ", "what ", "how ",
    "does anyone", "can someone", "is it normal",
    "rate my", "looking for", "lfg",
    "made a video", "my video", "my build", "my setup",
    "my collection", "xbox", "fridge", "pc build",
    "controller", "steam deck",
    "ideas/script", "i still wanted", "intrigue me",
]

# =========================
# DISCORD BOT
# =========================
intents = discord.Intents.default()
intents.guilds = True

bot = commands.Bot(command_prefix="!", intents=intents)

# =========================
# HELPERS
# =========================
def strip_html(text: str) -> str:
    if not text:
        return ""
    soup = BeautifulSoup(text, "html.parser")
    return soup.get_text(" ", strip=True)

def compact(text: str, limit: int = 420) -> str:
    t = re.sub(r"\s+", " ", strip_html(text)).strip()
    if len(t) <= limit:
        return t
    return t[:limit - 1].rstrip() + "…"

def hash_key(*parts: str) -> str:
    h = hashlib.sha256()
    for p in parts:
        if p:
            h.update(p.encode("utf-8", errors="ignore"))
            h.update(b"\0")
    return h.hexdigest()

def pick_id(entry: Dict[str, Any]) -> str:
    return str(
        entry.get("id")
        or entry.get("guid")
        or entry.get("link")
        or hash_key(entry.get("title", ""), entry.get("summary", ""), entry.get("published", ""))
    )

def pick_url(entry: Dict[str, Any]) -> Optional[str]:
    u = entry.get("link")
    if isinstance(u, str) and u.startswith(("http://", "https://")):
        return u
    return None

def looks_like_news(t: str) -> bool:
    return any(m in t for m in NEWS_MARKERS)

def looks_like_intel(t: str) -> bool:
    return any(m in t for m in INTEL_MARKERS)

def is_noise(t: str) -> bool:
    return any(p in t for p in USER_NOISE)

async def log_msg(guild: discord.Guild, text: str):
    if LOG_CHANNEL_ID == 0:
        return
    ch = guild.get_channel(LOG_CHANNEL_ID)
    if isinstance(ch, discord.TextChannel):
        await ch.send(text)

# =========================
# DB
# =========================
async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS feeds (
                url TEXT PRIMARY KEY,
                enabled INTEGER NOT NULL DEFAULT 1,
                tag TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS posts (
                key TEXT PRIMARY KEY,
                created_at INTEGER NOT NULL
            )
        """)
        await db.commit()

async def db_seen(key: str) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT 1 FROM posts WHERE key=? LIMIT 1", (key,))
        row = await cur.fetchone()
    return row is not None

async def db_mark(key: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO posts(key, created_at) VALUES(?, ?)",
            (key, int(datetime.now(timezone.utc).timestamp()))
        )
        # keep last 3000 entries
        await db.execute("""
            DELETE FROM posts
            WHERE key IN (SELECT key FROM posts ORDER BY created_at DESC LIMIT -1 OFFSET 3000)
        """)
        await db.commit()

async def db_list_feeds() -> List[Dict[str, Any]]:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT url, enabled, tag FROM feeds ORDER BY url")
        rows = await cur.fetchall()
    return [{"url": r[0], "enabled": bool(r[1]), "tag": r[2]} for r in rows]

async def db_add_feed(url: str, tag: Optional[str]):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("INSERT OR IGNORE INTO feeds(url, enabled, tag) VALUES(?, 1, ?)", (url, tag))
        await db.commit()

async def db_enable_feed(url: str, enabled: bool):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE feeds SET enabled=? WHERE url=?", (1 if enabled else 0, url))
        await db.commit()

async def db_remove_feed(url: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM feeds WHERE url=?", (url,))
        await db.commit()

# =========================
# EMBEDS
# =========================
def build_embed(title: str, url: Optional[str], summary: str, source: str, intel: bool) -> discord.Embed:
    color = ACCENT_INTEL if intel else ACCENT_NEWS
    e = discord.Embed(
        title=title[:256],
        url=url if url else None,
        description=compact(summary, 420) if summary else None,
        color=color
    )
    e.timestamp = datetime.now(timezone.utc)
    e.set_footer(text=f"SYS // {'INTEL' if intel else 'NEWS'} // {source}")
    return e

async def send_embed(channel_id: int, embed: discord.Embed):
    ch = bot.get_channel(channel_id)
    if isinstance(ch, discord.TextChannel):
        await ch.send(embed=embed)

# =========================
# CORE: fetch + filter + post
# =========================
async def run_once():
    if NEWS_CHANNEL_ID == 0:
        return

    feeds = [f for f in await db_list_feeds() if f["enabled"]]
    posted = 0

    for f in feeds:
        if posted >= MAX_POSTS_PER_RUN:
            break

        feed_url = f["url"]
        tag = f["tag"] or ""

        # feedparser timeout helps avoid hanging on bad feeds
        try:
            parsed = feedparser.parse(feed_url, timeout=15)
        except Exception:
            continue

        source = parsed.feed.get("title", "Source")
        if tag:
            source = f"{source} • {tag}"

        entries = list(getattr(parsed, "entries", []))[:30]
        if not entries:
            continue
        entries.reverse()  # old -> new

        for entry in entries:
            if posted >= MAX_POSTS_PER_RUN:
                break

            raw_title = (entry.get("title") or "").strip()
            title = re.sub(r"\s+", " ", raw_title).strip()

            url = pick_url(entry)
            summary = entry.get("summary") or entry.get("description") or ""

            if not title or title.lower() in ("title", "update"):
                title = "Marathon update"

            blob = f"{title}\n{strip_html(summary)}\n{url or ''}"
            t = blob.lower()

            # 0) hard require keyword "marathon"
            if REQUIRE_KEYWORD not in t:
                continue

            # 1) drop user chatter
            if is_noise(t):
                continue

            # 2) classify
            intel_like = looks_like_intel(t)
            news_like = looks_like_news(t)

            # if neither official-news-like nor intel-like -> drop
            if not news_like and not intel_like:
                continue

            intel = bool(intel_like)

            # 3) dedup
            eid = pick_id(entry)
            key = hash_key(feed_url, eid)
            if await db_seen(key):
                continue

            target = INTEL_CHANNEL_ID if (intel and INTEL_CHANNEL_ID) else NEWS_CHANNEL_ID
            embed = build_embed(title, url, summary, source, intel)

            try:
                await send_embed(target, embed)
                await db_mark(key)
                posted += 1
                await asyncio.sleep(2)  # rate-limit friendly
            except Exception:
                # don't crash loop
                continue

# =========================
# LOOP + HEARTBEAT
# =========================
async def loop_task():
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            await run_once()
        except Exception as e:
            print(f"[NEWS ERROR] {e}", flush=True)
        await asyncio.sleep(max(60, POLL_MINUTES * 60))

async def heartbeat():
    while True:
        print("[HEARTBEAT] alive", flush=True)
        await asyncio.sleep(300)

@bot.event
async def on_ready():
    print(f"READY: {bot.user}", flush=True)
    await init_db()
    bot.loop.create_task(loop_task())
    bot.loop.create_task(heartbeat())
    try:
        await bot.tree.sync()
    except Exception as e:
        print(f"Sync error: {e}", flush=True)

# =========================
# SLASH COMMANDS
# =========================
@app_commands.checks.has_permissions(manage_guild=True)
@bot.tree.command(name="feeds", description="Показать RSS фиды")
async def feeds(interaction: discord.Interaction):
    items = await db_list_feeds()
    if not items:
        await interaction.response.send_message("Фидов нет.", ephemeral=True)
        return
    lines = []
    for f in items:
        status = "ON" if f["enabled"] else "OFF"
        tag = f["tag"] or "-"
        lines.append(f"{status} | {tag} | {f['url']}")
    await interaction.response.send_message(f"```{chr(10).join(lines)[:1900]}```", ephemeral=True)

@app_commands.checks.has_permissions(manage_guild=True)
@bot.tree.command(name="feed_add", description="Добавить RSS фид")
async def feed_add(interaction: discord.Interaction, url: str, tag: str = ""):
    await db_add_feed(url=url.strip(), tag=(tag.strip() or None))
    await interaction.response.send_message("Добавлено.", ephemeral=True)

@app_commands.checks.has_permissions(manage_guild=True)
@bot.tree.command(name="feed_disable", description="Выключить RSS фид")
async def feed_disable(interaction: discord.Interaction, url: str):
    await db_enable_feed(url=url.strip(), enabled=False)
    await interaction.response.send_message("Выключено.", ephemeral=True)

@app_commands.checks.has_permissions(manage_guild=True)
@bot.tree.command(name="feed_enable", description="Включить RSS фид")
async def feed_enable(interaction: discord.Interaction, url: str):
    await db_enable_feed(url=url.strip(), enabled=True)
    await interaction.response.send_message("Включено.", ephemeral=True)

@app_commands.checks.has_permissions(manage_guild=True)
@bot.tree.command(name="feed_remove", description="Удалить RSS фид")
async def feed_remove(interaction: discord.Interaction, url: str):
    await db_remove_feed(url=url.strip())
    await interaction.response.send_message("Удалено.", ephemeral=True)

@app_commands.checks.has_permissions(manage_guild=True)
@bot.tree.command(name="news_run", description="Принудительный прогон новостей сейчас")
async def news_run(interaction: discord.Interaction):
    await interaction.response.send_message("Запускаю прогон…", ephemeral=True)
    await run_once()
    await interaction.followup.send("Готово.", ephemeral=True)

# =========================
# START
# =========================
if not TOKEN:
    raise RuntimeError("DISCORD_TOKEN не задан")
bot.run(TOKEN)
