import importlib
import json
import os
import time
import discord
from datetime import datetime
from discord.ext import tasks
import db
from config import TOKEN, LOG_CHANNEL_ID, GUILD_ID, PLOT_CHANNEL_ID, POINT_CHANNEL_ID
from command_modules.pearldebt.ledger import snapshot_pearldebt_before_reset


if db.is_postgres_enabled():
    import urllib.request

    ip = urllib.request.urlopen("https://api.ipify.org", timeout=5).read().decode("utf-8")
    print(f"Outbound IP: {ip}")
    database_startup_delay = float(os.getenv("DATABASE_STARTUP_DELAY_SECONDS", "0"))
    if database_startup_delay > 0:
        print(f"Waiting {database_startup_delay:g} seconds before connecting to PostgreSQL")
        time.sleep(database_startup_delay)
    db.apply_migrations()
    db.require_initial_backfill()
else:
    print("Using JSON file storage; PostgreSQL is disabled")

commands_module = importlib.import_module("commands")
register_commands = commands_module.register_commands
clear_all_points = commands_module.clear_all_points

intents = discord.Intents.default()
intents.guilds = True
intents.members = True
client = discord.Client(intents=intents)
tree = discord.app_commands.CommandTree(client)

last_reset_date = None


def load_last_reset_date():
    if db.is_postgres_enabled():
        return db.get_last_reset_date()
    if not os.path.exists("reset_state.json"):
        return None
    try:
        with open("reset_state.json", "r", encoding="utf-8") as file:
            return json.load(file).get("last_reset_date")
    except (OSError, json.JSONDecodeError):
        return None


def save_last_reset_date(date_str: str):
    if db.is_postgres_enabled():
        db.set_last_reset_date(date_str)
        return
    with open("reset_state.json", "w", encoding="utf-8") as file:
        json.dump({"last_reset_date": date_str}, file, indent=2)


async def send_reset_messages(goats, daily_stats):
    channels = []
    if PLOT_CHANNEL_ID:
        channels.append(PLOT_CHANNEL_ID)
    if POINT_CHANNEL_ID and POINT_CHANNEL_ID != PLOT_CHANNEL_ID:
        channels.append(POINT_CHANNEL_ID)

    for channel_id in channels:
        channel = client.get_channel(channel_id)
        if channel is None:
            try:
                channel = await client.fetch_channel(channel_id)
            except Exception as exc:
                print(f"⚠️ Failed to fetch reset message channel {channel_id}: {exc}")
                continue

        if channel_id == PLOT_CHANNEL_ID:
            embed = discord.Embed(
                title="🔄 Pearl Spawns Reset",
                description="The maps have been reset. Please wait for today's pearls to be plotted!",
                color=discord.Color.blue()
            )
            
            # Add daily stats
            if daily_stats:
                stats_text = f"**Total Points:** {daily_stats['total_points']}\n"
                stats_text += f"**Contributors:** {daily_stats['contributors']}\n"
                stats_text += f"**Villages Mapped:** {daily_stats['villages']}"
                embed.add_field(name="📊 Yesterday's Stats", value=stats_text, inline=False)
            
            # Add GOAT celebrations
            if goats:
                goat_lines = [f"🐐 <@{user_id}> — **{count}** points in **{village}**" for user_id, count, village in goats]
                embed.add_field(name="🏆 GOAT Achievements", value="\n".join(goat_lines), inline=False)
            
            embed.set_footer(text="Maps cleared • Good luck mapping today!")
            await channel.send(embed=embed)
        else:
            embed = discord.Embed(
                title="🧹 Maps Cleared",
                description="All village maps have been reset for today.",
                color=discord.Color.green()
            )
            if daily_stats:
                embed.add_field(
                    name="Yesterday's Total",
                    value=f"**{daily_stats['total_points']}** points mapped",
                    inline=False
                )
            await channel.send(embed=embed)

@client.event
async def on_ready():
    global last_reset_date
    register_commands(tree)
    guild = discord.Object(id=GUILD_ID)
    tree.copy_global_to(guild=guild)
    tree.clear_commands(guild=None)
    await tree.sync()
    await tree.sync(guild=guild)
    print(f"✅ Synced commands to guild {GUILD_ID} and cleared global commands")
    
    # Debug: Print all registered commands  
    all_commands = tree.get_commands(guild=guild)  
    print(f"📋 Registered commands: {[cmd.name for cmd in all_commands]}")
    
    print(f"✅ Logged in as {client.user}")

    if last_reset_date is None:
        last_reset_date = load_last_reset_date()
        if last_reset_date is None:
            last_reset_date = datetime.utcnow().strftime("%Y-%m-%d")
            save_last_reset_date(last_reset_date)
    if not reset_loop.is_running():
        reset_loop.start()


@tasks.loop(minutes=1)
async def reset_loop():
    global last_reset_date
    today = datetime.utcnow().strftime("%Y-%m-%d")
    if last_reset_date == today:
        return
    snapshot_pearldebt_before_reset()
    _, goats, daily_stats = clear_all_points(reset_date=today)
    if not db.is_postgres_enabled():
        save_last_reset_date(today)
    last_reset_date = today
    await send_reset_messages(goats, daily_stats)




client.run(TOKEN)