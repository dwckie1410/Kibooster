import asyncio
import discord
from discord import app_commands
from discord.ext import commands
import database


class StickyAdminCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.db = database.load_data()
        self._ensure_db()
        self.pending_channels = set()  # Chống spam xóa/gửi liên tục

    def _ensure_db(self):
        if not isinstance(self.db, dict):
            self.db = {}
        if "sticky_plain" not in self.db:
            self.db["sticky_plain"] = {}

    async def _delete_old_sticky(self, channel: discord.TextChannel, old_msg_id: str):
        """Xóa tin nhắn sticky cũ nếu còn tồn tại."""
        if not old_msg_id:
            return
        try:
            old_msg = await channel.fetch_message(int(old_msg_id))
            await old_msg.delete()
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            pass

    async def _get_fresh_content(self, guild: discord.Guild, data: dict) -> str:
        """
        Tự động đọc lại tin nhắn mẫu gốc để lấy link GIF/ảnh tươi mới nhất
        (tránh lỗi hết hạn chữ ký CDN Discord sau 24h).
        """
        src_ch_id = data.get("source_channel_id")
        src_msg_id = data.get("source_message_id")

        if src_ch_id and src_msg_id and guild:
            src_channel = guild.get_channel(int(src_ch_id))
            if src_channel:
                try:
                    src_msg = await src_channel.fetch_message(int(src_msg_id))
                    content_text = (src_msg.content or "").strip()
                    attachment_urls = [att.url for att in src_msg.attachments]

                    # Cập nhật lại bản dự phòng mới nhất
                    data["content"] = content_text
                    data["attachments"] = attachment_urls

                    parts = []
                    if content_text:
                        parts.append(content_text)
                    if attachment_urls:
                        parts.extend(attachment_urls)
                    return "\n".join(parts).strip()
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    pass

        # Dự phòng nếu tin nhắn mẫu gốc bị xóa hoặc không truy cập được
        parts = []
        fallback_text = (data.get("content") or "").strip()
        fallback_atts = data.get("attachments") or []
        if fallback_text:
            parts.append(fallback_text)
        if fallback_atts:
            parts.extend(fallback_atts)
        return "\n".join(parts).strip()

    async def _send_sticky(self, channel: discord.TextChannel, data: dict):
        """Xóa sticky cũ và gửi lại tin nhắn văn bản thường kèm GIF/ảnh tươi mới."""
        await self._delete_old_sticky(channel, data.get("last_message_id"))

        final_text = await self._get_fresh_content(channel.guild, data)
        if not final_text:
            return

        new_msg = await channel.send(content=final_text)
        data["last_message_id"] = str(new_msg.id)
        await asyncio.to_thread(database.save_data, self.db)

    # --- LỆNH /kbsticky (CHỈ ADMIN) ---

    @app_commands.command(
        name="kbsticky",
        description="[Admin] Quản lý Sticky Message văn bản thường (tự lấy GIF/ảnh tươi)."
    )
    @app_commands.describe(
        message_id="ID tin nhắn mẫu muốn lấy nội dung (vẫn nhập bất kỳ nếu chọn remove)",
        channel_id="ID kênh cần đặt/xóa sticky",
        action="Chọn hành động: add, remove hoặc replace"
    )
    @app_commands.choices(action=[
        app_commands.Choice(name="add", value="add"),
        app_commands.Choice(name="remove", value="remove"),
        app_commands.Choice(name="replace", value="replace"),
    ])
    @app_commands.default_permissions(administrator=True)
    async def kbsticky(
        self,
        interaction: discord.Interaction,
        message_id: str,
        channel_id: str,
        action: app_commands.Choice[str]
    ):
        if not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message(
                "❌ Bạn cần quyền **Administrator** để dùng lệnh này!",
                ephemeral=True
            )

        await interaction.response.defer(ephemeral=True)
        self._ensure_db()

        if not channel_id.strip().isdigit():
            return await interaction.followup.send(
                "❌ **ID kênh** không hợp lệ! Vui lòng chỉ nhập số.",
                ephemeral=True
            )

        target_channel = interaction.guild.get_channel(int(channel_id.strip()))
        if not target_channel or not isinstance(target_channel, discord.TextChannel):
            return await interaction.followup.send(
                f"❌ Không tìm thấy kênh văn bản có ID `{channel_id}` trong server này!",
                ephemeral=True
            )

        ch_key = str(target_channel.id)
        act = action.value

        # --- TRƯỜNG HỢP 1: REMOVE ---
        if act == "remove":
            if ch_key not in self.db["sticky_plain"]:
                return await interaction.followup.send(
                    f"⚠️ Kênh {target_channel.mention} hiện không có sticky msg nào!",
                    ephemeral=True
                )

            old_id = self.db["sticky_plain"][ch_key].get("last_message_id")
            await self._delete_old_sticky(target_channel, old_id)
            del self.db["sticky_plain"][ch_key]
            await asyncio.to_thread(database.save_data, self.db)

            return await interaction.followup.send(
                f"🧹 Đã xóa sticky msg khỏi kênh {target_channel.mention}!",
                ephemeral=True
            )

        # --- TRƯỜNG HỢP 2 & 3: ADD / REPLACE ---
        if not message_id.strip().isdigit():
            return await interaction.followup.send(
                "❌ **ID tin nhắn** không hợp lệ! Vui lòng chỉ nhập số.",
                ephemeral=True
            )

        # Tìm tin nhắn mẫu ở kênh hiện tại hoặc kênh đích và tự lưu lại source_channel_id
        source_msg = None
        source_channel_id = None
        for ch in {interaction.channel, target_channel}:
            if ch:
                try:
                    source_msg = await ch.fetch_message(int(message_id.strip()))
                    source_channel_id = str(ch.id)
                    break
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    continue

        if not source_msg:
            return await interaction.followup.send(
                f"❌ Không tìm thấy tin nhắn ID `{message_id}` (hãy đảm bảo tin nhắn nằm ở kênh bạn đang gõ lệnh hoặc ở {target_channel.mention}).",
                ephemeral=True
            )

        content_text = (source_msg.content or "").strip()
        attachment_urls = [att.url for att in source_msg.attachments]

        if not content_text and not attachment_urls:
            return await interaction.followup.send(
                "❌ Tin nhắn mẫu này không có nội dung văn bản hay GIF/ảnh đính kèm!",
                ephemeral=True
            )

        new_data = {
            "guild_id": str(interaction.guild.id),
            "source_channel_id": source_channel_id,
            "source_message_id": str(source_msg.id),
            "content": content_text,
            "attachments": attachment_urls,
            "last_message_id": None
        }

        if act == "add":
            if ch_key in self.db["sticky_plain"]:
                return await interaction.followup.send(
                    f"⚠️ Kênh {target_channel.mention} đã có sticky msg rồi! Hãy dùng **`replace`** để thay thế hoặc **`remove`** để xóa trước.",
                    ephemeral=True
                )

            self.db["sticky_plain"][ch_key] = new_data
            await self._send_sticky(target_channel, self.db["sticky_plain"][ch_key])
            return await interaction.followup.send(
                f"✅ Đã **thêm** sticky msg ngay vào kênh {target_channel.mention}!\n"
                f"📌 *Lưu ý: Giữ nguyên tin nhắn mẫu gốc để bot luôn lấy được link GIF/ảnh mới nhất.*",
                ephemeral=True
            )

        elif act == "replace":
            if ch_key in self.db["sticky_plain"]:
                old_id = self.db["sticky_plain"][ch_key].get("last_message_id")
                await self._delete_old_sticky(target_channel, old_id)

            self.db["sticky_plain"][ch_key] = new_data
            await self._send_sticky(target_channel, self.db["sticky_plain"][ch_key])
            return await interaction.followup.send(
                f"🔄 Đã **thay thế** sticky msg mới cho kênh {target_channel.mention}!\n"
                f"📌 *Lưu ý: Giữ nguyên tin nhắn mẫu gốc để bot luôn lấy được link GIF/ảnh mới nhất.*",
                ephemeral=True
            )

    # --- SỰ KIỆN TỰ ĐỘNG ĐẨY STICKY XUỐNG DƯỚI CÙNG ---

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild:
            return

        ch_key = str(message.channel.id)
        if ch_key not in self.db.get("sticky_plain", {}):
            return

        if ch_key in self.pending_channels:
            return

        self.pending_channels.add(ch_key)
        try:
            await asyncio.sleep(3)
            data = self.db.get("sticky_plain", {}).get(ch_key)
            if data:
                await self._send_sticky(message.channel, data)
        finally:
            self.pending_channels.discard(ch_key)


async def setup(bot):
    await bot.add_cog(StickyAdminCog(bot))
    
