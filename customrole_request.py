import io
import re
import discord
from discord import app_commands
from discord.ext import commands
from PIL import Image, ImageDraw


# ==============================================================================
# HÀM HỖ TRỢ: CHUẨN HÓA MÃ MÀU & VẼ ẢNH MINH HỌA MÀU
# ==============================================================================

def clean_hex_color(raw: str):
    """Tự động bỏ dấu #, khoảng trắng và kiểm tra mã Hex 6 ký tự."""
    if not raw:
        return None
    cleaned = raw.strip().lstrip("#").strip()
    if re.fullmatch(r"[0-9a-fA-F]{6}", cleaned):
        return cleaned.upper()
    return None


def generate_color_preview(hex1: str = None, hex2: str = None) -> discord.File:
    """Vẽ ảnh minh họa ở góc Embed: 1 màu đơn sắc hoặc Gradient 2 màu."""
    width, height = 200, 100
    img = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(img)

    if hex1 and hex2:
        rgb1 = tuple(int(hex1[i:i+2], 16) for i in (0, 2, 4))
        rgb2 = tuple(int(hex2[i:i+2], 16) for i in (0, 2, 4))
        for x in range(width):
            r = int(rgb1[0] + (rgb2[0] - rgb1[0]) * x / width)
            g = int(rgb1[1] + (rgb2[1] - rgb1[1]) * x / width)
            b = int(rgb1[2] + (rgb2[2] - rgb1[2]) * x / width)
            draw.line([(x, 0), (x, height)], fill=(r, g, b))
    else:
        single_hex = hex1 or hex2
        rgb = tuple(int(single_hex[i:i+2], 16) for i in (0, 2, 4))
        draw.rectangle([0, 0, width, height], fill=rgb)

    buffer = io.BytesIO()
    img.save(buffer, format="PNG")
    buffer.seek(0)
    return discord.File(buffer, filename="color_preview.png")


# ==============================================================================
# VIEW CHỨA NÚT COPY NHANH (TRẢ VỀ TIN NHẮN ẨN DỄ COPY TRÊN ĐIỆN THOẠI)
# ==============================================================================

class CopyRequestView(discord.ui.View):
    def __init__(self, name_val=None, c1=None, c2=None):
        super().__init__(timeout=None)
        self.name_val = name_val
        self.c1 = c1
        self.c2 = c2

    @discord.ui.button(label="Copy nhanh", style=discord.ButtonStyle.secondary, emoji="📋")
    async def btn_copy(self, interaction: discord.Interaction, button: discord.ui.Button):
        lines = []
        if self.name_val:
            lines.append(f"`{self.name_val}`")
        if self.c1:
            lines.append(f"`#{self.c1}`")
        if self.c2:
            lines.append(f"`#{self.c2}`")

        if not lines:
            return await interaction.response.send_message(
                "⚠️ Không có thông tin chữ hoặc mã màu để copy!",
                ephemeral=True
            )

        await interaction.response.send_message("\n".join(lines), ephemeral=True)


# ==============================================================================
# COG XỬ LÝ LỆNH /kb
# ==============================================================================

class CustomRoleRequestCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="kb", description="Yêu cầu chỉnh sửa Role cá nhân hoá.")
    @app_commands.describe(
        ten="Tên role mới (bỏ qua nếu không đổi)",
        mau_1="Mã màu 1, VD: FF5733 hoặc #FF5733 (bỏ qua nếu không đổi)",
        mau_2="Mã màu 2, VD: 3498DB hoặc #3498DB (bỏ qua nếu không đổi)",
        icon="Ảnh icon cho role (bỏ qua nếu không đổi)"
    )
    async def kb_request(
        self,
        interaction: discord.Interaction,
        ten: str = None,
        mau_1: str = None,
        mau_2: str = None,
        icon: discord.Attachment = None
    ):
        name_val = ten.strip() if ten else None

        # Kiểm tra người dùng có chọn ít nhất 1 tùy chọn không
        if not name_val and not mau_1 and not mau_2 and not icon:
            return await interaction.response.send_message(
                "⚠️ Bạn chưa chọn mục nào để thay đổi! Vui lòng bấm **Thêm** ít nhất 1 tùy chọn.",
                ephemeral=True
            )

        # Kiểm tra và chuẩn hóa mã màu (tự động bỏ dấu # nếu có)
        c1 = None
        if mau_1:
            c1 = clean_hex_color(mau_1)
            if not c1:
                return await interaction.response.send_message(
                    f"❌ **Mã màu 1** (`{mau_1}`) không hợp lệ! Vui lòng nhập đúng mã Hex 6 ký tự (VD: `FF5733` hoặc `#FF5733`).",
                    ephemeral=True
                )

        c2 = None
        if mau_2:
            c2 = clean_hex_color(mau_2)
            if not c2:
                return await interaction.response.send_message(
                    f"❌ **Mã màu 2** (`{mau_2}`) không hợp lệ! Vui lòng nhập đúng mã Hex 6 ký tự (VD: `3498DB` hoặc `#3498DB`).",
                    ephemeral=True
                )

        # Kiểm tra file đính kèm có phải là ảnh không
        if icon and (not icon.content_type or not icon.content_type.startswith("image/")):
            return await interaction.response.send_message(
                "❌ File đính kèm ở mục **icon** phải là hình ảnh (PNG, JPG, GIF, WEBP...)",
                ephemeral=True
            )

        # Xây dựng nội dung Embed (chỉ thêm dòng nào có nhập dữ liệu)
        lines = []
        if name_val:
            lines.append(f"- Tên: `{name_val}`")
        if c1:
            lines.append(f"- Mã màu 1: #`{c1}`")
        if c2:
            lines.append(f"- Mã màu 2: #`{c2}`")

        # Đổi màu viền dọc của Embed theo màu người dùng nhập
        embed_color = discord.Color.blue()
        if c1:
            embed_color = discord.Color(int(c1, 16))
        elif c2:
            embed_color = discord.Color(int(c2, 16))

        embed = discord.Embed(
            title="Role cá nhân hoá",
            description="\n".join(lines) if lines else None,
            color=embed_color
        )

        # Người yêu cầu đặt ở góc dưới (Footer) kèm avatar
        avatar_url = interaction.user.display_avatar.url if interaction.user.display_avatar else None
        embed.set_footer(
            text=f"người yêu cầu: {interaction.user.display_name} ({interaction.user.name})",
            icon_url=avatar_url
        )

        # Nếu có tải ảnh icon lên thì hiển thị trong Embed
        if icon:
            embed.set_image(url=icon.url)

        # Vẽ ảnh minh họa màu ở góc (Thumbnail) nếu có thay đổi màu
        file = None
        if c1 or c2:
            file = generate_color_preview(c1, c2)
            embed.set_thumbnail(url="attachment://color_preview.png")

        # Chỉ hiện nút Copy nhanh nếu có ít nhất 1 thông tin chữ hoặc mã màu
        view = CopyRequestView(name_val, c1, c2) if (name_val or c1 or c2) else None

        # Báo riêng cho người dùng biết đã gửi thành công
        await interaction.response.send_message(
            "✅ Đã gửi yêu cầu chỉnh sửa role cá nhân hoá thành công!",
            ephemeral=True
        )

        # Gửi Embed yêu cầu công khai ra kênh chat kèm nút Copy nhanh
        if file:
            await interaction.channel.send(embed=embed, file=file, view=view)
        else:
            await interaction.channel.send(embed=embed, view=view)


async def setup(bot):
    await bot.add_cog(CustomRoleRequestCog(bot))
    
