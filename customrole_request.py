import asyncio
import io
import re
import discord
from discord import app_commands
from discord.ext import commands
from PIL import Image, ImageDraw
import database

MAX_ICON_BYTES = 256 * 1024  # Giới hạn 256 KB của Discord Role Icon


# ==============================================================================
# HÀM HỖ TRỢ: MÃ MÀU, ẢNH PREVIEW, NÉN ICON & CẬP NHẬT ROLE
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


def compress_role_icon(raw_bytes: bytes) -> bytes:
    """Tự động nén ảnh Role Icon xuống dưới 256 KB bằng Pillow."""
    if len(raw_bytes) <= MAX_ICON_BYTES:
        return raw_bytes

    img = Image.open(io.BytesIO(raw_bytes)).convert("RGBA")
    for size in (256, 128, 96, 64):
        resized = img.copy()
        resized.thumbnail((size, size), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        resized.save(buf, format="PNG", optimize=True)
        data = buf.getvalue()
        if len(data) <= MAX_ICON_BYTES:
            return data

    buf = io.BytesIO()
    img.thumbnail((64, 64), Image.Resampling.LANCZOS)
    img.save(buf, format="WEBP", quality=80)
    return buf.getvalue()


async def patch_role_full(
    role: discord.Role,
    name: str = None,
    hex1: str = None,
    hex2: str = None,
    icon_bytes: bytes = None,
    reason: str = "Duyệt Role cá nhân hoá"
):
    """Cập nhật đồng thời Tên, Màu (đơn/gradient) và Icon bằng discord.py 2.7.1."""
    kwargs = {"reason": reason}

    if name:
        kwargs["name"] = name

    if hex1 and hex2:
        kwargs["colour"] = discord.Colour(int(hex1.lstrip("#"), 16))
        kwargs["secondary_colour"] = discord.Colour(int(hex2.lstrip("#"), 16))
    elif hex1 or hex2:
        kwargs["colour"] = discord.Colour(int((hex1 or hex2).lstrip("#"), 16))

    if icon_bytes:
        kwargs["display_icon"] = icon_bytes

    if len(kwargs) <= 1:  # Chỉ có 'reason'
        return

    await role.edit(**kwargs)


async def move_role_above_boundary(guild: discord.Guild, target_role: discord.Role, boundary_id) -> str:
    """
    Xếp target_role ngay phía trên role biên giới bằng dữ liệu tươi từ Discord API
    (guild.fetch_roles + guild.edit_role_positions) và trả về dòng trạng thái rõ ràng.
    """
    if not boundary_id or not str(boundary_id).isdigit():
        return "⚠️ Server chưa đặt role biên giới (`/kbbarrier`) nên chưa xếp vị trí."

    try:
        fresh_roles = await guild.fetch_roles()
    except discord.HTTPException as e:
        return f"⚠️ Không tải được danh sách role để xếp vị trí: `{e}`"

    role_map = {r.id: r for r in fresh_roles}
    boundary_role = role_map.get(int(boundary_id))
    fresh_target = role_map.get(target_role.id, target_role)

    if not boundary_role:
        return f"⚠️ Không tìm thấy role biên giới (ID `{boundary_id}`). Hãy đặt lại bằng `/kbbarrier`."

    bot_member = guild.me
    bot_role_ids = {r.id for r in bot_member.roles}
    bot_top_pos = max((role_map[rid].position for rid in bot_role_ids if rid in role_map), default=0)

    desired_pos = boundary_role.position + 1
    max_pos = bot_top_pos - 1

    if max_pos <= boundary_role.position:
        return (
            f"⚠️ Không thể xếp trên {boundary_role.mention} (pos `{boundary_role.position}`) vì "
            f"role cao nhất của Bot đang ở pos `{bot_top_pos}`. Hãy kéo role Bot lên cao hơn ít nhất 2 bậc!"
        )

    safe_pos = min(desired_pos, max_pos)
    try:
        await guild.edit_role_positions(
            positions={fresh_target: safe_pos},
            reason="Xếp trên role biên giới"
        )
    except discord.Forbidden:
        return f"⚠️ Bot thiếu quyền **Manage Roles** hoặc không đủ thứ bậc để xếp lên trên {boundary_role.mention}."
    except discord.HTTPException as e:
        print(f"[POSITION ERROR] {e}")
        return f"⚠️ Lỗi khi xếp vị trí role: `{e}`"

    # Kiểm tra lại vị trí thực tế sau khi xếp (trường hợp Discord bị trùng position)
    try:
        verify_roles = await guild.fetch_roles()
        verify_map = {r.id: r for r in verify_roles}
        v_target = verify_map.get(target_role.id)
        v_boundary = verify_map.get(boundary_role.id)
        if v_target and v_boundary:
            if v_target.position > v_boundary.position:
                return f"📍 Đã xếp {target_role.mention} (pos `{v_target.position}`) lên trên {boundary_role.mention} (pos `{v_boundary.position}`)."
            retry_pos = min(v_boundary.position + 1, max_pos)
            if retry_pos > v_boundary.position:
                await guild.edit_role_positions(
                    positions={v_target: retry_pos},
                    reason="Xếp lại trên role biên giới"
                )
                return f"📍 Đã xếp lại {target_role.mention} lên trên {boundary_role.mention} (pos `{retry_pos}`)."
            return (
                f"⚠️ Đã gửi yêu cầu nhưng {target_role.mention} (pos `{v_target.position}`) vẫn chưa cao hơn "
                f"{boundary_role.mention} (pos `{v_boundary.position}`)."
            )
    except discord.HTTPException:
        pass

    return f"📍 Đã yêu cầu xếp {target_role.mention} lên pos `{safe_pos}` (trên {boundary_role.mention})."


def parse_request_embed(message: discord.Message):
    """Đọc lại tên, mã màu và URL icon trực tiếp từ Embed yêu cầu (hoạt động cả sau khi bot restart)."""
    name_val, c1, c2, icon_url = None, None, None, None
    if not message or not message.embeds:
        return name_val, c1, c2, icon_url

    embed = message.embeds[0]
    desc = embed.description or ""

    m_name = re.search(r"^- Tên:\s*`(.+)`$", desc, re.MULTILINE)
    if m_name:
        name_val = m_name.group(1).strip()

    m_c1 = re.search(r"^- Mã màu 1:\s*#`([0-9A-Fa-f]{6})`$", desc, re.MULTILINE)
    if m_c1:
        c1 = m_c1.group(1).upper()

    m_c2 = re.search(r"^- Mã màu 2:\s*#`([0-9A-Fa-f]{6})`$", desc, re.MULTILINE)
    if m_c2:
        c2 = m_c2.group(1).upper()

    if embed.image and embed.image.url:
        icon_url = embed.image.url

    return name_val, c1, c2, icon_url


def _download_bytes(url: str) -> bytes:
    """Tải dữ liệu ảnh icon từ URL đính kèm trên Discord."""
    import requests
    res = requests.get(url, timeout=15)
    res.raise_for_status()
    return res.content


# ==============================================================================
# NÚT "DUYỆT" (ADMIN/MOD) VÀ "COPY NHANH" BỀN VỮNG QUA RESTART (DYNAMIC ITEM)
# ==============================================================================

class KbApproveButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"kb_approve:(?P<uid>\d+)"
):
    def __init__(self, requester_id: int):
        super().__init__(
            discord.ui.Button(
                label="Duyệt",
                style=discord.ButtonStyle.success,
                emoji="✅",
                custom_id=f"kb_approve:{requester_id}"
            )
        )
        self.requester_id = requester_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str]):
        return cls(int(match["uid"]))

    async def callback(self, interaction: discord.Interaction):
        perms = interaction.user.guild_permissions
        if not (perms.manage_roles or perms.administrator):
            return await interaction.response.send_message(
                "❌ Chỉ **Admin/Mod** (quyền Manage Roles) mới có thể duyệt yêu cầu này!",
                ephemeral=True
            )

        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        guild_id = str(guild.id)

        name_val, c1, c2, icon_url = parse_request_embed(interaction.message)
        if not (name_val or c1 or c2 or icon_url):
            return await interaction.followup.send(
                "❌ Không đọc được nội dung yêu cầu từ tin nhắn này!",
                ephemeral=True
            )

        db = await asyncio.to_thread(database.load_data)
        guild_links = db.get("links", {}).get(guild_id, {})

        target_member = guild.get_member(self.requester_id)
        if not target_member:
            try:
                target_member = await guild.fetch_member(self.requester_id)
            except discord.NotFound:
                return await interaction.followup.send(
                    "❌ Không tìm thấy thành viên này trong server (có thể đã rời server)!",
                    ephemeral=True
                )

        compressed_icon = None
        if icon_url:
            try:
                raw_bytes = await asyncio.to_thread(_download_bytes, icon_url)
                compressed_icon = await asyncio.to_thread(compress_role_icon, raw_bytes)
            except Exception as e:
                err_text = str(e)[:1500]
                return await interaction.followup.send(
                    f"❌ Lỗi khi tải/nén ảnh icon:\n```{err_text}```",
                    ephemeral=True
                )

        existing_role = None
        for child_id_str, info in guild_links.items():
            owner_id = info.get("user_id") if isinstance(info, dict) else str(info)
            if str(owner_id) == str(self.requester_id) and str(child_id_str).isdigit():
                r = guild.get_role(int(child_id_str))
                if r:
                    existing_role = r
                    break

        created_new = False
        action_note = ""

        try:
            if existing_role:
                await patch_role_full(
                    existing_role,
                    name=name_val,
                    hex1=c1,
                    hex2=c2,
                    icon_bytes=compressed_icon,
                    reason=f"Duyệt yêu cầu /kb bởi {interaction.user}"
                )
                target_role = existing_role
                action_note = f"Đã cập nhật trực tiếp Role {target_role.mention}."
            else:
                new_name = name_val or f"Role của {target_member.display_name}"
                target_role = await guild.create_role(
                    name=new_name,
                    reason=f"Tạo Role cá nhân hoá cho {target_member} (duyệt bởi {interaction.user})"
                )
                created_new = True

                # 1. Áp dụng màu (đơn/gradient) và icon
                try:
                    await patch_role_full(
                        target_role,
                        name=name_val,
                        hex1=c1,
                        hex2=c2,
                        icon_bytes=compressed_icon,
                        reason=f"Áp dụng cấu hình Role cá nhân hoá bởi {interaction.user}"
                    )
                except Exception as e:
                    try:
                        await target_role.delete(reason="Hoàn tác do lỗi cập nhật màu/icon")
                    except Exception:
                        pass
                    err_text = str(e)[:1500]
                    return await interaction.followup.send(
                        f"❌ Lỗi khi đổi màu/icon (đã tự xóa role vừa tạo):\n```{err_text}```",
                        ephemeral=True
                    )

                # 2. Xếp vị trí ngay phía trên Role biên giới (dùng dữ liệu tươi + báo rõ kết quả)
                boundary_id = db.get("boundary_roles", {}).get(guild_id)
                pos_note = await move_role_above_boundary(guild, target_role, boundary_id)

                # 3. Lưu liên kết mới vào database (atomic, không ghi đè Cog khác)
                def _mutate(d):
                    d.setdefault("links", {}).setdefault(guild_id, {})[str(target_role.id)] = {
                        "user_id": str(self.requester_id)
                    }

                ok, fresh_db = await asyncio.to_thread(database.update_data, _mutate)
                if not ok:
                    try:
                        await target_role.delete(reason="Hoàn tác do không lưu được Database")
                    except Exception:
                        pass
                    return await interaction.followup.send(
                        "❌ Không lưu được liên kết vào Database trên Gist (đã tự xóa role vừa tạo)!",
                        ephemeral=True
                    )

                # 4. Cấp ngay cho user nếu họ đang có Role Booster
                booster_id = fresh_db.get("booster_roles", {}).get(guild_id)
                if booster_id and any(str(r.id) == str(booster_id) for r in target_member.roles):
                    await target_member.add_roles(target_role, reason="Cấp Role Custom mới duyệt")
                    action_note = f"Đã tạo mới, liên kết & cấp {target_role.mention} cho {target_member.mention}.\n{pos_note}"
                else:
                    action_note = f"Đã tạo mới & liên kết {target_role.mention} (sẽ tự cấp khi {target_member.mention} có Role Booster).\n{pos_note}"

        except discord.Forbidden:
            return await interaction.followup.send(
                "❌ Bot thiếu quyền **Manage Roles**, hoặc vị trí Role của Bot thấp hơn role cần chỉnh/role biên giới!",
                ephemeral=True
            )
        except discord.HTTPException as e:
            err_text = str(e)[:1500]
            return await interaction.followup.send(
                f"❌ Discord API từ chối:\n```{err_text}```",
                ephemeral=True
            )

        try:
            view = discord.ui.View.from_message(interaction.message)
            for child in view.children:
                if isinstance(child, discord.ui.Button) and child.custom_id == self.item.custom_id:
                    child.disabled = True
                    child.label = f"Đã duyệt ({interaction.user.display_name})"
            await interaction.message.edit(view=view)
        except Exception:
            pass

        status_title = "✨ Đã tạo & duyệt" if created_new else "✅ Đã duyệt cập nhật"
        await interaction.followup.send(f"{status_title}: {action_note}", ephemeral=True)


class KbCopyButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"kb_copy:(?P<uid>\d+)"
):
    def __init__(self, requester_id: int):
        super().__init__(
            discord.ui.Button(
                label="Copy nhanh",
                style=discord.ButtonStyle.secondary,
                emoji="📋",
                custom_id=f"kb_copy:{requester_id}"
            )
        )
        self.requester_id = requester_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str]):
        return cls(int(match["uid"]))

    async def callback(self, interaction: discord.Interaction):
        name_val, c1, c2, _ = parse_request_embed(interaction.message)
        lines = []
        if name_val:
            lines.append(f"`{name_val}`")
        if c1:
            lines.append(f"`#{c1}`")
        if c2:
            lines.append(f"`#{c2}`")

        if not lines:
            return await interaction.response.send_message(
                "⚠️ Không có thông tin chữ hoặc mã màu để copy!",
                ephemeral=True
            )
        await interaction.response.send_message("\n".join(lines), ephemeral=True)


class RoleRequestView(discord.ui.View):
    def __init__(self, requester_id: int, has_copy_info: bool = True):
        super().__init__(timeout=None)
        self.add_item(KbApproveButton(requester_id))
        if has_copy_info:
            self.add_item(KbCopyButton(requester_id))


# ==============================================================================
# COG XỬ LÝ LỆNH /kb, /kbbarrier VÀ /kbedit
# ==============================================================================

class CustomRoleRequestCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(
        name="kbbarrier",
        description="[Admin] Thiết lập role biên giới (mốc xếp Role Custom mới tạo lên trên)."
    )
    @app_commands.describe(role="Role dùng làm mốc biên giới")
    @app_commands.default_permissions(manage_roles=True)
    async def set_boundary_role(self, interaction: discord.Interaction, role: discord.Role):
        if not (interaction.user.guild_permissions.manage_roles or interaction.user.guild_permissions.administrator):
            return await interaction.response.send_message(
                "❌ Bạn cần quyền **Manage Roles** để dùng lệnh này!",
                ephemeral=True
            )

        await interaction.response.defer(ephemeral=True)
        guild_id = str(interaction.guild.id)

        def _mutate(d):
            d.setdefault("boundary_roles", {})[guild_id] = str(role.id)

        success, _ = await asyncio.to_thread(database.update_data, _mutate)
        if success:
            await interaction.followup.send(
                f"✅ Đã đặt role biên giới là {role.mention}! Các Role Custom mới tạo khi bấm **Duyệt** hoặc dùng `/kbedit` sẽ được xếp ngay phía trên role này.",
                ephemeral=True
            )
        else:
            await interaction.followup.send("❌ Lỗi khi lưu dữ liệu vào Database!", ephemeral=True)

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

        if not name_val and not mau_1 and not mau_2 and not icon:
            return await interaction.response.send_message(
                "⚠️ Bạn chưa chọn mục nào để thay đổi! Vui lòng bấm **Thêm** ít nhất 1 tùy chọn.",
                ephemeral=True
            )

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

        if icon and (not icon.content_type or not icon.content_type.startswith("image/")):
            return await interaction.response.send_message(
                "❌ File đính kèm ở mục **icon** phải là hình ảnh (PNG, JPG, GIF, WEBP...)",
                ephemeral=True
            )

        await interaction.response.defer(ephemeral=True)

        lines = []
        if name_val:
            lines.append(f"- Tên: `{name_val}`")
        if c1:
            lines.append(f"- Mã màu 1: #`{c1}`")
        if c2:
            lines.append(f"- Mã màu 2: #`{c2}`")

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

        avatar_url = interaction.user.display_avatar.url if interaction.user.display_avatar else None
        embed.set_footer(
            text=f"người yêu cầu: {interaction.user.display_name} ({interaction.user.name})",
            icon_url=avatar_url
        )

        files = []
        if icon:
            icon_bytes = await icon.read()
            ext = icon.filename.rsplit(".", 1)[-1].lower() if "." in icon.filename else "png"
            if ext not in ("png", "jpg", "jpeg", "gif", "webp"):
                ext = "png"
            icon_filename = f"role_icon.{ext}"
            files.append(discord.File(io.BytesIO(icon_bytes), filename=icon_filename))
            embed.set_image(url=f"attachment://{icon_filename}")

        if c1 or c2:
            preview_file = generate_color_preview(c1, c2)
            files.append(preview_file)
            embed.set_thumbnail(url="attachment://color_preview.png")

        view = RoleRequestView(
            requester_id=interaction.user.id,
            has_copy_info=bool(name_val or c1 or c2)
        )

        if files:
            await interaction.channel.send(embed=embed, files=files, view=view)
        else:
            await interaction.channel.send(embed=embed, view=view)

        await interaction.followup.send(
            "✅ Đã gửi yêu cầu chỉnh sửa role cá nhân hoá thành công!",
            ephemeral=True
        )

    @app_commands.command(
        name="kbedit",
        description="[Admin] Chỉnh sửa hoặc tạo Role cá nhân hoá thủ công cho thành viên."
    )
    @app_commands.describe(
        user="Thành viên cần tạo/chỉnh role",
        ten="Tên role mới (bỏ qua nếu không đổi)",
        mau_1="Mã màu 1, VD: FF5733 hoặc #FF5733 (bỏ qua nếu không đổi)",
        mau_2="Mã màu 2, VD: 3498DB hoặc #3498DB (bỏ qua nếu không đổi)",
        icon="Ảnh icon cho role (bỏ qua nếu không đổi)"
    )
    @app_commands.default_permissions(manage_roles=True)
    async def kb_edit(
        self,
        interaction: discord.Interaction,
        user: discord.Member,
        ten: str = None,
        mau_1: str = None,
        mau_2: str = None,
        icon: discord.Attachment = None
    ):
        perms = interaction.user.guild_permissions
        if not (perms.manage_roles or perms.administrator):
            return await interaction.response.send_message(
                "❌ Chỉ **Admin/Mod** (quyền Manage Roles) mới có thể dùng lệnh này!",
                ephemeral=True
            )

        name_val = ten.strip() if ten else None
        if not name_val and not mau_1 and not mau_2 and not icon:
            return await interaction.response.send_message(
                "⚠️ Bạn chưa nhập thông tin nào để chỉnh sửa (`ten`, `mau_1`, `mau_2`, hoặc `icon`).",
                ephemeral=True
            )

        c1 = None
        if mau_1:
            c1 = clean_hex_color(mau_1)
            if not c1:
                return await interaction.response.send_message(
                    f"❌ **Mã màu 1** (`{mau_1}`) không hợp lệ! Nhập đúng mã Hex 6 ký tự.",
                    ephemeral=True
                )

        c2 = None
        if mau_2:
            c2 = clean_hex_color(mau_2)
            if not c2:
                return await interaction.response.send_message(
                    f"❌ **Mã màu 2** (`{mau_2}`) không hợp lệ! Nhập đúng mã Hex 6 ký tự.",
                    ephemeral=True
                )

        compressed_icon = None
        if icon:
            if not icon.content_type or not icon.content_type.startswith("image/"):
                return await interaction.response.send_message(
                    "❌ File đính kèm ở mục **icon** phải là hình ảnh (PNG, JPG, GIF, WEBP...)",
                    ephemeral=True
                )
            await interaction.response.defer(ephemeral=True)
            try:
                raw_bytes = await icon.read()
                compressed_icon = await asyncio.to_thread(compress_role_icon, raw_bytes)
            except Exception as e:
                err_text = str(e)[:1500]
                return await interaction.followup.send(
                    f"❌ Lỗi khi xử lý/nén ảnh icon:\n```{err_text}```",
                    ephemeral=True
                )
        else:
            await interaction.response.defer(ephemeral=True)

        guild = interaction.guild
        guild_id = str(guild.id)

        db = await asyncio.to_thread(database.load_data)
        guild_links = db.get("links", {}).get(guild_id, {})

        existing_role = None
        for child_id_str, info in guild_links.items():
            owner_id = info.get("user_id") if isinstance(info, dict) else str(info)
            if str(owner_id) == str(user.id) and str(child_id_str).isdigit():
                r = guild.get_role(int(child_id_str))
                if r:
                    existing_role = r
                    break

        try:
            if existing_role:
                await patch_role_full(
                    existing_role,
                    name=name_val,
                    hex1=c1,
                    hex2=c2,
                    icon_bytes=compressed_icon,
                    reason=f"Lệnh /kbedit bởi {interaction.user}"
                )
                return await interaction.followup.send(
                    f"✅ Đã cập nhật Role {existing_role.mention} của {user.mention}!",
                    ephemeral=True
                )
            else:
                new_name = name_val or f"Role của {user.display_name}"
                target_role = await guild.create_role(
                    name=new_name,
                    reason=f"Tạo Role bằng /kbedit cho {user} (bởi {interaction.user})"
                )

                try:
                    await patch_role_full(
                        target_role,
                        name=name_val,
                        hex1=c1,
                        hex2=c2,
                        icon_bytes=compressed_icon,
                        reason=f"Cấu hình Role bằng /kbedit bởi {interaction.user}"
                    )
                except Exception as e:
                    try:
                        await target_role.delete(reason="Hoàn tác do lỗi cập nhật màu/icon")
                    except Exception:
                        pass
                    err_text = str(e)[:1500]
                    return await interaction.followup.send(
                        f"❌ Lỗi khi đổi màu/icon (đã tự xóa role vừa tạo):\n```{err_text}```",
                        ephemeral=True
                    )

                boundary_id = db.get("boundary_roles", {}).get(guild_id)
                pos_note = await move_role_above_boundary(guild, target_role, boundary_id)

                def _mutate(d):
                    d.setdefault("links", {}).setdefault(guild_id, {})[str(target_role.id)] = {
                        "user_id": str(user.id)
                    }

                ok, fresh_db = await asyncio.to_thread(database.update_data, _mutate)
                if not ok:
                    try:
                        await target_role.delete(reason="Hoàn tác do không lưu được Database")
                    except Exception:
                        pass
                    return await interaction.followup.send(
                        "❌ Không lưu được liên kết vào Database trên Gist (đã tự xóa role vừa tạo)!",
                        ephemeral=True
                    )

                booster_id = fresh_db.get("booster_roles", {}).get(guild_id)
                if booster_id and any(str(r.id) == str(booster_id) for r in user.roles):
                    await user.add_roles(target_role, reason="Cấp Role Custom qua /kbedit")
                    return await interaction.followup.send(
                        f"✨ Đã tạo mới, liên kết & cấp {target_role.mention} cho {user.mention}!\n{pos_note}",
                        ephemeral=True
                    )
                return await interaction.followup.send(
                    f"✨ Đã tạo mới & liên kết {target_role.mention} cho {user.mention} (sẽ tự cấp khi họ có Role Booster).\n{pos_note}",
                    ephemeral=True
                )

        except discord.Forbidden:
            return await interaction.followup.send(
                "❌ Bot thiếu quyền **Manage Roles**, hoặc vị trí Role của Bot thấp hơn role cần chỉnh!",
                ephemeral=True
            )
        except discord.HTTPException as e:
            err_text = str(e)[:1500]
            return await interaction.followup.send(
                f"❌ Discord API từ chối:\n```{err_text}```",
                ephemeral=True
            )


async def setup(bot):
    bot.add_dynamic_items(KbApproveButton, KbCopyButton)
    await bot.add_cog(CustomRoleRequestCog(bot))
