import os
import asyncio
import discord
from discord.ext import commands
from flask import Flask
from threading import Thread

# --- WEBSERVER CHO RENDER & UPTIME ROBOT ---
app = Flask('')

@app.route('/')
def home():
    return "Bot đang hoạt động 24/7!"

def run_web():
    port = int(os.environ.get("PORT", 8080))
    app.run(host='0.0.0.0', port=port)

def keep_alive():
    t = Thread(target=run_web)
    t.daemon = True
    t.start()

# --- CẤU HÌNH BOT DISCORD ---
intents = discord.Intents.default()
intents.members = True          # BẮT BUỘC: Để theo dõi biến động Role của Member
intents.message_content = True  # BẮT BUỘC: Để nhận diện prefix command "kb."

bot = commands.Bot(command_prefix=["kb.", "KB.", "kB.", "Kb."], intents=intents)

@bot.event
async def setup_hook():
    await bot.load_extension("role_views")
    await bot.load_extension("customrole")
    await bot.load_extension("customrole_request")
    await bot.load_extension("sticky")
    try:
        synced = await bot.tree.sync()
        print(f"✅ Đã đồng bộ {len(synced)} Slash Command(s) thành công!")
    except Exception as e:
        print(f"⚠️ Lỗi khi đồng bộ Slash Command: {e}")

@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: discord.app_commands.AppCommandError):
    print(f"[SLASH ERROR] {interaction.command}: {type(error).__name__}: {error}")
    msg = f"❌ Đã xảy ra lỗi khi chạy lệnh: `{type(error).__name__}: {str(error)[:300]}`"
    try:
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)
    except Exception:
        pass

@bot.event
async def on_ready():
    print("------------------------------------------")
    print(f"Bot đã online với tên: {bot.user}")
    print(f"Hỗ trợ cả Prefix (kb.) và Slash Commands (/)")
    print("------------------------------------------")

async def main():
    keep_alive()
    async with bot:
        token = os.getenv("BOT_TOKEN")
        if not token:
            print("LỖI: Chưa cài đặt biến BOT_TOKEN!")
            return
            
        await bot.start(token)

if __name__ == "__main__":
    asyncio.run(main())
    
