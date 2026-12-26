import asyncio
import discord
from discord import app_commands
from discord.ext import commands, tasks
import database


class CustomRole(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        database.load_data(use_cache=True)
        self.auto_check_loop.start()

    def cog_unload(self):
        self.auto_check_loop.cancel()

    # --- ⚠️ TỰ ĐỘNG XỬ LÝ & BÁO LỖI LỆNH ---

    @commands.Cog.listener()
    async def on_command_error(self, ctx, error):
        """Bắt lỗi khi sử dụng lệnh để phản hồi Embed thay vì im lặng."""
        send_kwargs = {"ephemeral": True} if ctx.interaction is not None else {}
        if isinstance(error, commands.MissingPermissions):
            embed = discord.Embed(
                title="❌ Thiếu Quyền Hạn",
                description="Bạn cần có quyền **Manage Roles** để thực hiện lệnh này!",
                color=discord.Color.red()
            )
            await ctx.send(embed=embed, **send_kwargs)
        elif isinstance(error, commands.BadArgument):
            embed = discord.Embed(
                title="❌ Tham Số Không Hợp Lệ",
                description="Vui lòng kiểm tra lại ID/Mention của Role hoặc User!",
                color=discord.Color.red()
            )
            await ctx.send(embed=embed, **send_kwargs)
        elif isinstance(error, commands.MissingRequiredArgument):
            embed = discord.Embed(
                title="❌ Thiếu Tham Số",
                description=f"Vui lòng nhập đầy đủ các tham số cho lệnh `{ctx.command.name}`!",
                color=discord.Color.red()
            )
            await ctx.send(embed=embed, **send_kwargs)

    # --- 🔄 VÒNG LẶP KIỂM TRA & ĐỒNG BỘ TỰ ĐỘNG (NGẦM) ---

    @tasks.loop(minutes=1)
    async def auto_check_loop(self):
        """Vòng lặp ngầm chạy 1 phút/lần để quét và đồng bộ Role Custom toàn hệ thống."""
        db = await asyncio.to_thread(database.load_data)
        links_db = db.get("links", {})
        booster_db = db.get("booster_roles", {})

        if not links_db:
            return

        for guild_id_str, links in links_db.items():
            guild = self.bot.get_guild(int(guild_id_str))
            if not guild:
                continue

            booster_role_id = booster_db.get(guild_id_str)
            if not booster_role_id:
                continue

            booster_role_id = str(booster_role_id)

            for child_id_str, info in links.items():
                owner_user_id = info.get("user_id") if isinstance(info, dict) else str(info)
                if not owner_user_id:
                    continue

                child_role = guild.get_role(int(child_id_str)) if str(child_id_str).isdigit() else None
                if not child_role:
                    continue

                owner_member = guild.get_member(int(owner_user_id)) if str(owner_user_id).isdigit() else None
                if not owner_member and str(owner_user_id).isdigit():
                    try:
                        owner_member = await guild.fetch_member(int(owner_user_id))
                    except discord.NotFound:
                        owner_member = None

                if owner_member:
                    owner_role_ids = {str(r.id) for r in owner_member.roles}

                    if booster_role_id in owner_role_ids and child_id_str not in owner_role_ids:
                        try:
                            await owner_member.add_roles(child_role, reason="Auto-Loop: Phát hiện có Role Booster")
                        except Exception as e:
                            print(f"[AUTO-LOOP ERROR ADD] {e}")

                    elif booster_role_id not in owner_role_ids and child_id_str in owner_role_ids:
                        try:
                            await owner_member.remove_roles(child_role, reason="Auto-Loop: Mất Role Booster")
                        except Exception as e:
                            print(f"[AUTO-LOOP ERROR REMOVE] {e}")

                for member in child_role.members:
                    if str(member.id) != owner_user_id:
                        try:
                            await member.remove_roles(child_role, reason="Auto-Loop: Gỡ role bị cấp sai người")
                        except Exception as e:
                            print(f"[AUTO-LOOP ERROR REVOKE] {e}")

    @auto_check_loop.before_loop
    async def before_check_loop(self):
        await self.bot.wait_until_ready()

    # --- 1. LỆNH LIÊN KẾT ROLE CUSTOM (EPHEMERAL) ---

    @commands.hybrid_command(name="kblink", description="Liên kết Role Custom cho một User.")
    @app_commands.describe(child_role="Role Custom cần cấp", member="Thành viên sở hữu role")
    @commands.has_permissions(manage_roles=True)
    async def link_roles(self, ctx, child_role: discord.Role, member: discord.Member):
        await ctx.defer(ephemeral=True)
        db = await asyncio.to_thread(database.load_data)
        guild_id = str(ctx.guild.id)
        booster_role_id = db.get("booster_roles", {}).get(guild_id)

        if not booster_role_id:
            embed = discord.Embed(
                title="⚠️ Chưa Thiết Lập Role Booster",
                description="Server chưa thiết lập Role Booster chung!\nVui lòng dùng lệnh `/kbbooster` hoặc `kb.kbbooster` trước.",
                color=discord.Color.gold()
            )
            return await ctx.send(embed=embed, ephemeral=True)

        existing_link = db.get("links", {}).get(guild_id, {}).get(str(child_role.id))
        if existing_link:
            existing_user_id = existing_link.get("user_id") if isinstance(existing_link, dict) else str(existing_link)
            existing_member = ctx.guild.get_member(int(existing_user_id)) if existing_user_id.isdigit() else None
            existing_owner_text = existing_member.mention if existing_member else f"ID User: `{existing_user_id}`"

            embed = discord.Embed(
                title="❌ Role Đã Được Liên Kết Trước Đó",
                description=(
                    f"Role {child_role.mention} hiện tại đã được gán cho {existing_owner_text}!\n\n"
                    f"💡 *Nếu muốn chuyển role này cho {member.mention}, hãy gõ lệnh hủy liên kết cũ trước:*\n"
                    f"`/kbunlink {child_role.name}` hoặc `kb.kbunlink {child_role.mention}`"
                ),
                color=discord.Color.red()
            )
            return await ctx.send(embed=embed, ephemeral=True)

        def _mutate(d):
            d.setdefault("links", {}).setdefault(guild_id, {})[str(child_role.id)] = {
                "user_id": str(member.id)
            }

        try:
            success, _ = await asyncio.to_thread(database.update_data, _mutate)
        except Exception as e:
            print(f"[SAVE ERROR] {e}")
            success = False

        if success:
            booster_role = ctx.guild.get_role(int(booster_role_id)) if str(booster_role_id).isdigit() else None
            booster_text = booster_role.mention if booster_role else f"ID `{booster_role_id}`"

            user_role_ids = {str(r.id) for r in member.roles}

            if str(booster_role_id) in user_role_ids:
                try:
                    await member.add_roles(child_role, reason="Cấp Role Custom khi thực hiện lệnh kblink")
                    status_text = "✅ **Đã thêm role trực tiếp cho người dùng thành công!**"
                except discord.Forbidden:
                    status_text = "⚠️ *Lưu liên kết thành công nhưng Bot thiếu quyền hoặc vị trí Role của Bot thấp hơn Role Custom.*"
                except Exception as e:
                    status_text = f"❌ *Lưu thành công nhưng gặp lỗi khi add role: {e}*"
            else:
                status_text = "⏳ *Đã lưu liên kết. Người dùng chưa có Role Booster nên sẽ tự động nhận role khi Boost server.*"

            embed = discord.Embed(
                title="✅ Liên Kết Role Custom Thành Công",
                color=discord.Color.green()
            )
            embed.add_field(name="🎭 Role Custom", value=f"{child_role.mention} (ID: `{child_role.id}`)", inline=False)
            embed.add_field(name="👤 Chủ Sở Hữu", value=f"{member.mention} (ID: `{member.id}`)", inline=False)
            embed.add_field(name="⚡ Yêu Cầu", value=f"Có Role Booster ({booster_text})", inline=False)
            embed.add_field(name="📌 Trạng Thái Cấp Role", value=status_text, inline=False)

            await ctx.send(embed=embed, ephemeral=True)
        else:
            embed = discord.Embed(
                title="❌ Lỗi Hệ Thống",
                description="Đã xảy ra lỗi khi lưu vào Database!",
                color=discord.Color.red()
            )
            await ctx.send(embed=embed, ephemeral=True)

    # --- 2. LỆNH HỦY LIÊN KẾT, GỠ & XÓA ROLE (EPHEMERAL) ---

    @commands.hybrid_command(name="kbunlink", description="Hủy liên kết, gỡ khỏi người dùng và xóa Role Custom.")
    @app_commands.describe(child_role="Role Custom cần hủy liên kết và xóa")
    @commands.has_permissions(manage_roles=True)
    async def unlink_roles(self, ctx, child_role: discord.Role):
        await ctx.defer(ephemeral=True)
        db = await asyncio.to_thread(database.load_data)
        guild_id = str(ctx.guild.id)
        if guild_id in db.get("links", {}) and str(child_role.id) in db["links"][guild_id]:
            role_id = child_role.id
            role_name = child_role.name
            booster_role_id = str(db.get("booster_roles", {}).get(guild_id, ""))
            boundary_role_id = str(db.get("boundary_roles", {}).get(guild_id, ""))

            members_with_role = list(child_role.members)
            removed_count = 0

            for member in members_with_role:
                try:
                    await member.remove_roles(child_role, reason="Hủy liên kết bằng lệnh kbunlink")
                    removed_count += 1
                except Exception as e:
                    print(f"[UNLINK ERROR REMOVE] {e}")

            def _mutate(d):
                d.setdefault("links", {}).get(guild_id, {}).pop(str(role_id), None)

            try:
                ok, _ = await asyncio.to_thread(database.update_data, _mutate)
            except Exception as e:
                print(f"[SAVE ERROR] {e}")
                ok = False

            if not ok:
                embed = discord.Embed(
                    title="❌ Lỗi Hệ Thống",
                    description="Đã gỡ role trên Discord nhưng không cập nhật được Database trên Gist! (Chưa xóa role để tránh mất dữ liệu.)",
                    color=discord.Color.red()
                )
                return await ctx.send(embed=embed, ephemeral=True)

            # Xóa role khỏi server sau khi đã gỡ và cập nhật DB thành công
            delete_status = ""
            if child_role.is_default() or child_role.managed or str(role_id) in {booster_role_id, boundary_role_id}:
                delete_status = f"\n🛡️ *Bỏ qua bước xóa vì **{role_name}** là role hệ thống/Booster/biên giới.*"
            else:
                try:
                    await child_role.delete(reason=f"Xóa Role Custom bằng lệnh kbunlink (bởi {ctx.author})")
                    delete_status = f"\n🗑️ **Đã xóa vĩnh viễn role `{role_name}` (ID: `{role_id}`) khỏi server.**"
                except discord.Forbidden:
                    delete_status = f"\n⚠️ *Đã hủy liên kết nhưng Bot thiếu quyền hoặc role Bot thấp hơn **{role_name}** nên chưa xóa được.*"
                except discord.HTTPException as e:
                    print(f"[UNLINK ERROR DELETE] {e}")
                    delete_status = f"\n⚠️ *Đã hủy liên kết nhưng gặp lỗi khi xóa role **{role_name}**: `{e}`*"

            description_text = f"Đã gỡ bỏ cài đặt liên kết cho role **`{role_name}`**."
            if members_with_role:
                description_text += f"\n🧹 **Đã gỡ role trực tiếp khỏi {removed_count}/{len(members_with_role)} người dùng đang giữ role này.**"
            else:
                description_text += "\nℹ️ *Không có người dùng nào đang giữ role này.*"
            description_text += delete_status

            embed = discord.Embed(
                title="✅ Hủy Liên Kết & Xóa Role Thành Công",
                description=description_text,
                color=discord.Color.green()
            )
            await ctx.send(embed=embed, ephemeral=True)
        else:
            embed = discord.Embed(
                title="❌ Lỗi Thực Thi",
                description=f"Role {child_role.mention} chưa từng được thiết lập liên kết nào.",
                color=discord.Color.red()
            )
            await ctx.send(embed=embed, ephemeral=True)

    # --- 3. LỆNH KHÔI PHỤC ROLE THỦ CÔNG (EPHEMERAL) ---

    @commands.hybrid_command(name="kbrestore", description="Khôi phục thủ công lập tức mà không cần đợi vòng lặp ngầm.")
    @app_commands.describe(member="Thành viên cần khôi phục (để trống nếu muốn quét toàn server)")
    @commands.has_permissions(manage_roles=True)
    async def restore_roles(self, ctx, member: discord.Member = None):
        await ctx.defer(ephemeral=True)
        db = await asyncio.to_thread(database.load_data)
        guild_id = str(ctx.guild.id)
        guild_links = db.get("links", {}).get(guild_id, {})
        booster_role_id = db.get("booster_roles", {}).get(guild_id)

        if not booster_role_id or not guild_links:
            embed = discord.Embed(
                title="⚠️ Chưa Có Dữ Liệu",
                description="Server chưa thiết lập Role Booster hoặc chưa có liên kết nào.",
                color=discord.Color.gold()
            )
            return await ctx.send(embed=embed, ephemeral=True)

        target_members = [member] if member else ctx.guild.members
        restored_count = 0

        for target in target_members:
            user_id = str(target.id)
            user_role_ids = {str(r.id) for r in target.roles}
            to_add = []

            if str(booster_role_id) in user_role_ids:
                for child_id_str, info in guild_links.items():
                    owner_user_id = info.get("user_id") if isinstance(info, dict) else str(info)

                    if owner_user_id == user_id and child_id_str not in user_role_ids:
                        role_obj = ctx.guild.get_role(int(child_id_str)) if str(child_id_str).isdigit() else None
                        if role_obj:
                            to_add.append(role_obj)

            if to_add:
                try:
                    await target.add_roles(*to_add, reason="Khôi phục role bằng kbrestore")
                    restored_count += len(to_add)
                except discord.Forbidden:
                    pass

        embed = discord.Embed(
            title="✅ Khôi Phục Thành Công",
            description=f"Đã cấp bổ sung **{restored_count}** role.",
            color=discord.Color.green()
        )
        await ctx.send(embed=embed, ephemeral=True)

    # --- 4. LỆNH DỌN DẸP DATABASE SERVER (EPHEMERAL) ---

    @commands.hybrid_command(name="kbclear", description="Xóa toàn bộ dữ liệu cài đặt Role của server này.")
    @commands.has_permissions(administrator=True)
    async def clear_all_data(self, ctx):
        await ctx.defer(ephemeral=True)
        guild_id = str(ctx.guild.id)

        def _mutate(d):
            d.setdefault("booster_roles", {}).pop(guild_id, None)
            d.setdefault("links", {}).pop(guild_id, None)
            d.setdefault("boundary_roles", {}).pop(guild_id, None)

        try:
            success, _ = await asyncio.to_thread(database.update_data, _mutate)
        except Exception as e:
            print(f"[SAVE ERROR] {e}")
            success = False

        if success:
            embed = discord.Embed(
                title="🧹 Dọn Dẹp Dữ Liệu",
                description="Đã xóa sạch dữ liệu cài đặt Role (Booster, Liên kết, Role biên giới) của server này trên Database!",
                color=discord.Color.green()
            )
        else:
            embed = discord.Embed(
                title="❌ Lỗi Hệ Thống",
                description="Đã xảy ra lỗi khi cập nhật Database!",
                color=discord.Color.red()
            )
        await ctx.send(embed=embed, ephemeral=True)

    # --- 5. SỰ KIỆN LẮNG NGHE ĐỔI ROLE REAL-TIME ---

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        before_role_ids = {str(r.id) for r in before.roles}
        after_role_ids = {str(r.id) for r in after.roles}

        if before_role_ids == after_role_ids:
            return

        db = database.get_cached_data()
        guild_id = str(after.guild.id)
        guild_links = db.get("links", {}).get(guild_id, {})
        booster_role_id = db.get("booster_roles", {}).get(guild_id)

        if not guild_links or not booster_role_id:
            return

        booster_role_id = str(booster_role_id)
        roles_to_remove = []
        roles_to_add = []
        user_id = str(after.id)

        for child_id_str, info in guild_links.items():
            owner_user_id = info.get("user_id") if isinstance(info, dict) else str(info)

            if not owner_user_id:
                continue

            if user_id == owner_user_id:
                if booster_role_id in after_role_ids and child_id_str not in after_role_ids:
                    role_obj = after.guild.get_role(int(child_id_str)) if str(child_id_str).isdigit() else None
                    if role_obj:
                        roles_to_add.append(role_obj)

                elif booster_role_id not in after_role_ids and child_id_str in after_role_ids:
                    role_obj = after.guild.get_role(int(child_id_str)) if str(child_id_str).isdigit() else None
                    if role_obj:
                        roles_to_remove.append(role_obj)
            else:
                if child_id_str in after_role_ids:
                    role_obj = after.guild.get_role(int(child_id_str)) if str(child_id_str).isdigit() else None
                    if role_obj:
                        roles_to_remove.append(role_obj)

        if roles_to_add:
            try:
                await after.add_roles(*roles_to_add, reason="Liên kết ngầm: Có Role Booster")
            except Exception as e:
                print(f"[LỖI ADD] {e}")

        if roles_to_remove:
            try:
                await after.remove_roles(*roles_to_remove, reason="Liên kết ngầm: Mất Role Booster hoặc sai chủ sở hữu")
            except Exception as e:
                print(f"[LỖI REMOVE] {e}")


async def setup(bot):
    await bot.add_cog(CustomRole(bot))
