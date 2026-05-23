# Marathon News Bot

A Discord bot that aggregates news and intel about the game Marathon (Bungie) from RSS feeds. Filters content by relevance, deduplicates with SQLite, and routes posts to separate news and intel channels.

## What it does

- Polls configured RSS feeds every 10 minutes
- Filters for Marathon-relevant content using keyword matching
- Routes to `#news` (announcements, updates, patches) or `#intel` (leaks, datamines, rumors)
- Filters out noise (help posts, self-promotion, questions)
- Deduplicates via SHA-256 hashing — keeps the last 3,000 seen entries
- Caps at 5 posts per run to avoid spam

## Commands

| Command | Description |
|---|---|
| `/feeds` | List all configured RSS feeds |
| `/feed_add <url> <tag>` | Add a new feed |
| `/feed_enable <id>` | Enable a feed |
| `/feed_disable <id>` | Disable a feed |
| `/feed_remove <id>` | Remove a feed |
| `/news_run` | Manually trigger an immediate feed check |

## Setup

```bash
pip install -r requirements.txt
```

Set environment variables:

| Variable | Description |
|---|---|
| `DISCORD_TOKEN` | Your bot token |
| `NEWS_CHANNEL_ID` | Channel for official news posts |
| `INTEL_CHANNEL_ID` | Channel for leaks and rumors |

## Run

```bash
python bot.py
```

Or with Docker:

```bash
docker build -t marathon-news .
docker run --env-file .env marathon-news
```

Deployed on [Fly.io](https://fly.io).

## Stack

- Python
- discord.py
- feedparser
- SQLite
- Docker / Fly.io
