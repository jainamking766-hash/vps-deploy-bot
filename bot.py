import asyncio, json, os, re, secrets, shutil

import discord
from discord.ext import commands
from dotenv import load_dotenv

load_dotenv()
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
BRAND = "CryNodes"
HERE = os.path.dirname(os.path.abspath(__file__))
OSES = {
    "ubuntu2404": ("Ubuntu 24.04", "ubuntu:24.04"),
    "ubuntu2204": ("Ubuntu 22.04", "ubuntu:22.04"),
    "debian13": ("Debian 13", "debian:13"),
    "debian12": ("Debian 12", "debian:12"),
    "fedora": ("Fedora", "fedora:latest"),
    "rocky9": ("Rocky Linux 9", "rockylinux:9"),
    "alma9": ("AlmaLinux 9", "almalinux:9"),
}

intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="cn", intents=intents, help_command=None)
busy = set()


def card(title, text="", color=0x00E5FF):
    e = discord.Embed(title=f"⚡ {title}", description=text, color=color)
    e.set_footer(text=f"{BRAND} • VPS Manager")
    return e


async def run(*args, timeout=90):
    p = await asyncio.create_subprocess_exec(
        "docker", *args, cwd=HERE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(p.communicate(), timeout)
    except asyncio.TimeoutError:
        p.kill()
        raise RuntimeError("Docker timed out")
    if p.returncode:
        raise RuntimeError(err.decode(errors="replace").strip()[-600:])
    return out.decode(errors="replace").strip()


async def info(name):
    return json.loads(await run("inspect", name))[0]


async def all_vps(uid=None):
    args = ["ps", "-a", "--filter", "label=cn.owner", "--format", "{{.Names}}"]
    if uid:
        args[3:3] = ["--filter", f"label=cn.owner={uid}"]
    return (await run(*args)).split()


async def resolve(user, name=None):
    mine = await all_vps(None if user.id == ADMIN_ID and name else user.id)
    if name in mine:
        return name
    if not name and len(mine) == 1:
        return mine[0]
    raise RuntimeError("VPS not found. Use cnlist and give the VPS ID.")


async def create(name, owner, key, ram, cpu, disk):
    """Returns True if the disk limit is enforced."""
    base = ["run", "-d", "--init", "--name", name, "--hostname", "crynodes",
            "--label", f"cn.owner={owner}", "--label", f"cn.os={key}",
            "--label", f"cn.ram={ram}", "--label", f"cn.cpu={cpu}",
            "--label", f"cn.disk={disk}", "--memory", f"{ram}g",
            "--memory-swap", f"{ram}g", "--cpus", str(cpu), "--pids-limit", "512",
            "--security-opt", "no-new-privileges", "--restart", "unless-stopped"]
    try:
        await run(*base, "--storage-opt", f"size={disk}G", f"cn-{key}")
        return True
    except RuntimeError as e:
        if "storage" not in str(e).lower() and "quota" not in str(e).lower():
            raise
        try:
            await run("rm", "-f", name)
        except RuntimeError:
            pass
        await run(*base, f"cn-{key}")
        return False


async def build(key):
    await run("build", "-t", f"cn-{key}", "--build-arg", f"BASE={OSES[key][1]}", ".",
              timeout=900)


async def panel_embed(name):
    d = await info(name)
    lab, on = d["Config"]["Labels"], d["State"]["Running"]
    e = card(f"{name}", "🟢 Online" if on else "🔴 Offline", 0x2ECC71 if on else 0xE74C3C)
    e.add_field(name="OS", value=OSES[lab["cn.os"]][0])
    e.add_field(name="Plan", value=f"{lab['cn.ram']} GB RAM • {lab['cn.cpu']} CPU • {lab['cn.disk']} GB")
    e.add_field(name="Host", value="crynodes")
    if on:
        s = await run("stats", "--no-stream", "--format",
                      "{{.CPUPerc}}|{{.MemUsage}}|{{.NetIO}}|{{.PIDs}}", name)
        for title, val in zip(("CPU", "Memory", "Network", "Processes"), s.split("|")):
            e.add_field(name=title, value=val)
    return e


async def sshx(name):
    await run("exec", name, "sh", "-c", "pkill -x sshx; rm -f /tmp/sshx.log; true")
    await run("exec", "-d", name, "sh", "-c", "exec sshx --quiet >/tmp/sshx.log 2>&1")
    link = await wait_for_line(name, "/tmp/sshx.log", r"https://sshx\.io/s/[\w#,\-]+")
    return f"🌐 Web terminal (keep secret):\n{link}"


async def pinggy(name):
    pw = secrets.token_urlsafe(12)
    await run("exec", name, "sh", "-c",
              f"echo 'root:{pw}' | chpasswd && ssh-keygen -A && mkdir -p /run/sshd && "
              "(pgrep -x sshd >/dev/null || /usr/sbin/sshd -o PermitRootLogin=yes "
              "-o PasswordAuthentication=yes); pkill -x ssh; rm -f /tmp/pinggy.log; true")
    await run("exec", "-d", name, "sh", "-c",
              "SSH_ASKPASS=/bin/true SSH_ASKPASS_REQUIRE=force exec ssh -p 443 "
              "-o StrictHostKeyChecking=no -o ServerAliveInterval=30 "
              "-R0:localhost:22 tcp@free.pinggy.io >/tmp/pinggy.log 2>&1")
    url = await wait_for_line(name, "/tmp/pinggy.log", r"tcp://[\w.\-]+:\d+")
    host, port = url[6:].rsplit(":", 1)
    return f"🔑 SSH (free tunnels expire, rerun for a new one):\n```ssh root@{host} -p {port}```Password: ||{pw}||"


async def wait_for_line(name, path, pattern):
    for _ in range(20):
        await asyncio.sleep(1)
        found = re.search(pattern, await run("exec", name, "sh", "-c", f"cat {path} 2>/dev/null; true"))
        if found:
            return found.group()
    raise RuntimeError("Tunnel did not start. Check the VPS internet connection and retry.")


class OSPicker(discord.ui.View):
    def __init__(self, author, action):
        super().__init__(timeout=120)
        self.author, self.action = author, action
        menu = discord.ui.Select(placeholder="🐧 Choose your OS",
                                 options=[discord.SelectOption(label=v[0], value=k) for k, v in OSES.items()])

        async def chosen(i):
            key = menu.values[0]
            self.stop()
            await i.response.edit_message(embed=card("Installing", f"{OSES[key][0]}... first time can take a few minutes."), view=None)
            try:
                result = await self.action(key)
            except Exception as ex:
                result = card("Failed", str(ex)[:1500], 0xE74C3C)
            await i.message.edit(embed=result)

        menu.callback = chosen
        self.add_item(menu)

    async def interaction_check(self, i):
        return i.user.id == self.author.id


class Panel(discord.ui.View):
    def __init__(self, name, owner):
        super().__init__(timeout=600)
        self.name, self.owner = name, owner

    async def interaction_check(self, i):
        if i.user.id in (self.owner, ADMIN_ID):
            return True
        await i.response.send_message("Not your VPS.", ephemeral=True)
        return False

    async def on_error(self, i, error, item):
        await i.followup.send(f"❌ {error}"[:1900], ephemeral=True)

    async def power(self, i, action=None):
        await i.response.defer()
        if action:
            await run(action, self.name)
        await i.message.edit(embed=await panel_embed(self.name))

    @discord.ui.button(label="Start", emoji="▶️", style=discord.ButtonStyle.success)
    async def b_start(self, i, _): await self.power(i, "start")

    @discord.ui.button(label="Stop", emoji="⏹️", style=discord.ButtonStyle.danger)
    async def b_stop(self, i, _): await self.power(i, "stop")

    @discord.ui.button(label="Restart", emoji="🔁")
    async def b_restart(self, i, _): await self.power(i, "restart")

    @discord.ui.button(label="Refresh", emoji="🔄")
    async def b_refresh(self, i, _): await self.power(i)

    @discord.ui.button(label="SSHx", emoji="🌐", style=discord.ButtonStyle.primary, row=1)
    async def b_sshx(self, i, _):
        await i.response.defer(ephemeral=True, thinking=True)
        await i.followup.send(await sshx(self.name), ephemeral=True)

    @discord.ui.button(label="Pinggy SSH", emoji="🔑", style=discord.ButtonStyle.primary, row=1)
    async def b_pinggy(self, i, _):
        await i.response.defer(ephemeral=True, thinking=True)
        await i.followup.send(await pinggy(self.name), ephemeral=True)

    @discord.ui.button(label="Reinstall", emoji="💿", style=discord.ButtonStyle.danger, row=1)
    async def b_reinstall(self, i, _):
        await i.response.send_message("⚠️ Picking an OS **erases all data**.",
                                      view=OSPicker(i.user, lambda k: reinstall(self.name, k)), ephemeral=True)


async def reinstall(name, key):
    if name in busy:
        raise RuntimeError("This VPS is already being reinstalled.")
    busy.add(name)
    try:
        lab = (await info(name))["Config"]["Labels"]
        await build(key)  # build first, so a failed build keeps the old VPS
        await run("rm", "-f", name)
        await create(name, lab["cn.owner"], key, lab["cn.ram"], lab["cn.cpu"], lab["cn.disk"])
        return card("Reinstalled", f"`{name}` now runs **{OSES[key][0]}**.")
    finally:
        busy.discard(name)


@bot.event
async def on_ready():
    await bot.change_presence(activity=discord.Game("cnhelp | CryNodes"))
    print(f"Logged in as {bot.user}")


@bot.command()
async def help(ctx):
    e = card("CryNodes Command Center", "Prefix: `cn`")
    e.add_field(name="🖥️ My VPS", inline=False, value="`cnlist` `cnmanage [id]` `cnstats [id]`")
    e.add_field(name="⚙️ Power", inline=False, value="`cnstart [id]` `cnstop [id]` `cnrestart [id]` `cnreinstall [id]`")
    e.add_field(name="🔌 Access", inline=False, value="`cnsshx [id]` `cnssh [id]` (Pinggy)")
    e.add_field(name="📊 Info", inline=False, value="`cnping` `cnnode` `cnos`")
    e.add_field(name="👑 Admin", inline=False, value="`cndeploy <ramGB> <cpu> <diskGB> [@user]` `cndelete <id>`")
    await ctx.send(embed=e)


@bot.command()
async def deploy(ctx, ram: int, cpu: int, disk: int, member: discord.Member = None):
    if ctx.author.id != ADMIN_ID:
        return await ctx.send("👑 Admin only.")
    host_ram = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024**3
    free_disk = shutil.disk_usage("/").free / 1024**3
    if not (1 <= ram <= host_ram and 1 <= cpu <= os.cpu_count() and 1 <= disk <= free_disk):
        return await ctx.send(f"Limits: RAM 1-{int(host_ram)} GB, CPU 1-{os.cpu_count()}, disk 1-{int(free_disk)} GB")
    owner = member or ctx.author

    async def action(key):
        await build(key)
        name = f"cn-{secrets.token_hex(3)}"
        limited = await create(name, owner.id, key, ram, cpu, disk)
        note = "" if limited else "\n⚠️ Disk limit is not enforced on this server."
        return card("VPS Deployed 🚀", f"ID: `{name}`\nOwner: {owner.mention}\nOS: {OSES[key][0]}\nUse `cnmanage {name}`{note}", 0x2ECC71)

    await ctx.send(embed=card("New VPS", f"{ram} GB RAM • {cpu} CPU • {disk} GB"), view=OSPicker(ctx.author, action))


@bot.command(name="list")
async def list_cmd(ctx):
    names = await all_vps(None if ctx.author.id == ADMIN_ID else ctx.author.id)
    await ctx.send(embed=card("VPS List", "\n".join(f"`{n}`" for n in names)[:4000] or "No VPS yet."))


@bot.command(aliases=["stats"])
async def manage(ctx, name=None):
    name = await resolve(ctx.author, name)
    owner = int((await info(name))["Config"]["Labels"]["cn.owner"])
    await ctx.send(embed=await panel_embed(name), view=Panel(name, owner))


async def power_cmd(ctx, action, name):
    name = await resolve(ctx.author, name)
    await run(action, name)
    await ctx.send(embed=await panel_embed(name))


@bot.command()
async def start(ctx, name=None): await power_cmd(ctx, "start", name)


@bot.command()
async def stop(ctx, name=None): await power_cmd(ctx, "stop", name)


@bot.command()
async def restart(ctx, name=None): await power_cmd(ctx, "restart", name)


@bot.command(name="reinstall")
async def reinstall_cmd(ctx, name=None):
    name = await resolve(ctx.author, name)
    await ctx.send(f"⚠️ Picking an OS **erases all data** on `{name}`.",
                   view=OSPicker(ctx.author, lambda k: reinstall(name, k)))


async def access(ctx, maker, name):
    name = await resolve(ctx.author, name)
    await ctx.send("⏳ Opening tunnel...")
    await ctx.author.send(await maker(name))
    await ctx.send("📬 Check your DMs.")


@bot.command(name="sshx")
async def sshx_cmd(ctx, name=None): await access(ctx, sshx, name)


@bot.command(name="ssh", aliases=["pinggy"])
async def ssh_cmd(ctx, name=None): await access(ctx, pinggy, name)


@bot.command()
async def delete(ctx, name):
    if ctx.author.id != ADMIN_ID:
        return await ctx.send("👑 Admin only.")
    name = await resolve(ctx.author, name)
    await run("rm", "-f", name)
    await ctx.send(f"🗑️ Deleted `{name}`")


@bot.command()
async def ping(ctx):
    await ctx.send(f"🏓 {round(bot.latency * 1000)} ms")


@bot.command()
async def node(ctx):
    d = shutil.disk_usage("/")
    await ctx.send(embed=card("Node Status", f"CPU cores: {os.cpu_count()}\nLoad: {os.getloadavg()[0]:.2f}\n"
                   f"Disk: {d.used // 1024**3}/{d.total // 1024**3} GB\nVPS count: {len(await all_vps())}"))


@bot.command(name="os")
async def os_cmd(ctx):
    await ctx.send(embed=card("Available OS", "\n".join(f"🐧 {v[0]}" for v in OSES.values())))


@bot.event
async def on_command_error(ctx, error):
    if not isinstance(error, commands.CommandNotFound):
        await ctx.send(embed=card("Error", str(getattr(error, "original", error))[:1500], 0xE74C3C))


if __name__ == "__main__":
    bot.run(os.environ["DISCORD_TOKEN"])
