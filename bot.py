import os
import requests
from bs4 import BeautifulSoup
from datetime import datetime
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

# --- KONFIGURASI ---
TRACKER_URL = "https://garrytools.com/lunar/tracker/88690932"

CLAN_NAME = "BigTomLegacy"
CLAN_EMOJI = "🔥"
MAX_PLAYERS = 40  # jumlah maksimum pemain yang ditampilkan


# ========== BAGIAN SCRAPER ==========

def fetch_lunar_html() -> str:
    """Ambil HTML halaman Lunar Tracker."""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0 Safari/537.36"
        )
    }
    resp = requests.get(TRACKER_URL, headers=headers, timeout=20)
    resp.raise_for_status()
    return resp.text


def extract_delta(raw: str) -> Optional[int]:
    """
    Ambil nilai delta dari kolom season38_raw.
    Contoh:
      '1473 +219' -> 219
      '665 -107'  -> -107
      '734 New'   -> None
      '712'       -> None
    """
    if not raw:
        return None

    parts = raw.split()
    if len(parts) < 2:
        return None

    change = parts[1]

    # 'New' -> tidak dianggap gain/loss
    if change.lower().startswith("new"):
        return None

    # +219 atau -107
    sign = change[0]
    number_part = change[1:]

    if not number_part.isdigit():
        return None

    value = int(number_part)
    if sign == "-":
        value = -value

    return value


def parse_lunar_table(html: str):
    """
    Versi sederhana: hard-coded untuk CURRENT = Season 38.
    Kolom indeks:
      0: #
      1: NAME
      2: ATTACK
      3: RELIC CORES
      7: Season 37
      8: Season 38 (CURRENT)
    """
    soup = BeautifulSoup(html, "lxml")
    tables = soup.find_all("table")

    target_table = None
    for table in tables:
        headers = [th.get_text(strip=True).upper() for th in table.select("thead th")]
        # cari tabel yang punya kolom "#" + "NAME" + "SEASON 38"
        if "#" in headers and "NAME" in headers and any("SEASON 38" in h for h in headers):
            target_table = table
            break

    if not target_table:
        raise RuntimeError("Tidak menemukan tabel pemain. Struktur halaman mungkin berubah.")

    rows = target_table.select("tbody tr")
    players = []

    for row in rows[:MAX_PLAYERS]:
        tds = row.select("td")
        if len(tds) < 9:
            continue  # skip baris aneh

        rank = tds[0].get_text(" ", strip=True)
        name = tds[1].get_text(" ", strip=True)
        attack = tds[2].get_text(" ", strip=True)
        relic = tds[3].get_text(" ", strip=True)
        s37 = tds[7].get_text(" ", strip=True)
        s38 = tds[8].get_text(" ", strip=True)

        delta = extract_delta(s38)

        players.append(
            {
                "rank": rank,
                "name": name,
                "attack": attack,
                "relic": relic,
                "season37": s37,
                "season38_raw": s38,
                "delta": delta,  # nilai gain/loss (bisa None)
            }
        )

    return players


def format_attack(value: str) -> str:
    """
    Ubah format angka besar:
      '1.454.200' -> '1.45M'
      '965.300'   -> '965K'
    """
    if not value:
        return value

    # Hilangkan titik/koma pemisah ribuan
    cleaned = value.replace(".", "").replace(",", "").strip()

    if not cleaned.isdigit():
        return value  # fallback jika format tidak sesuai

    num = int(cleaned)

    if num >= 1_000_000:
        text = f"{num / 1_000_000:.2f}M"
    elif num >= 1_000:
        text = f"{num / 1_000:.1f}K"
    else:
        text = str(num)

    # buang nol/titik di belakang
    return text.rstrip("0").rstrip(".")


def format_current_value(raw: str) -> str:
    """
    Ubah:
      '1473 +219'  -> '1473 🟩↑219'
      '665 -107'   -> '665 🟥↓107'
      '734 New'    -> '734 🆕'
      '712'        -> '712'
    """
    parts = raw.split()
    if not parts:
        return raw

    base = parts[0]

    # Kalau hanya ada angka dasar tanpa perubahan
    if len(parts) == 1:
        return base

    change = parts[1]

    # Kasus "New"
    if change.lower().startswith("new"):
        return f"{base} 🆕"

    # Kasus ada tanda + / -
    sign = ""
    if change.startswith("+"):
        sign = "+"
    elif change.startswith("-"):
        sign = "-"

    # Ambil nilai angkanya saja (tanpa + / -)
    number = change.lstrip("+-")

    if sign == "+":
        # Hijau + panah naik (ikon kecil)
        return f"{base} 🟩↑{number}"
    elif sign == "-":
        # Merah + panah turun (ikon kecil)
        return f"{base} 🟥↓{number}"
    else:
        # Fallback kalau format aneh
        rest = " ".join(parts[1:])
        return f"{base} ({rest})"


def build_table_messages(players, mode_label: Optional[str] = None):
    """
    Hasilkan list string (tiap item = 1 pesan Discord).
    - Tabel monospaced (code block)
    - S37 tanpa progress (+xx)
    - S38 dengan format 1473 🟩↑219
    - Dipotong per 20 pemain.
    """
    now = datetime.now().strftime("%d %b %Y %H:%M")

    # --- format nilai season & attack lebih dulu ---
    for p in players:
        p["season38"] = format_current_value(p["season38_raw"])

        parts_37 = p["season37"].split()
        p["season37_clean"] = parts_37[0] if parts_37 else p["season37"]

        p["attack_fmt"] = format_attack(p["attack"])

    MAX_NAME_WIDTH = 18

    rank_h = "#"
    name_h = "NAME"
    atk_h = "ATK"
    relic_h = "RELIC"
    s37_h = "S37"
    s38_h = "S38 (CURRENT)"

    rank_w = max(len(rank_h), max(len(p["rank"]) for p in players))
    name_w = MAX_NAME_WIDTH
    atk_w = max(len(atk_h), max(len(p["attack_fmt"]) for p in players))
    relic_w = max(len(relic_h), max(len(p["relic"]) for p in players))
    s37_w = max(len(s37_h), max(len(p["season37_clean"]) for p in players))
    s38_w = max(len(s38_h), max(len(p["season38"]) for p in players))

    def fmt_name(name: str) -> str:
        if len(name) > MAX_NAME_WIDTH:
            return name[:MAX_NAME_WIDTH - 1] + "…"
        return name

    def make_table_chunk(chunk_players):
        header = (
            f"{rank_h:>{rank_w}}  "
            f"{name_h:<{name_w}}  "
            f"{atk_h:>{atk_w}}  "
            f"{relic_h:>{relic_w}}  "
            f"{s37_h:>{s37_w}}  "
            f"{s38_h:>{s38_w}}"
        )
        sep = "-" * len(header)

        lines = [header, sep]
        for p in chunk_players:
            line = (
                f"{p['rank']:>{rank_w}}  "
                f"{fmt_name(p['name']):<{name_w}}  "
                f"{p['attack_fmt']:>{atk_w}}  "
                f"{p['relic']:>{relic_w}}  "
                f"{p['season37_clean']:>{s37_w}}  "
                f"{p['season38']:>{s38_w}}"
            )
            lines.append(line)

        table_text = "\n".join(lines)
        return f"```text\n{table_text}\n```"

    messages = []
    chunk_size = 20

    for idx in range(0, len(players), chunk_size):
        chunk = players[idx:idx + chunk_size]
        table_block = make_table_chunk(chunk)

        if idx == 0:
            filter_info = ""
            if mode_label:
                filter_info = f" | Filter: {mode_label}"

            content = (
                f"**{CLAN_NAME} {CLAN_EMOJI} — Lunar Medal Tracker**\n"
                f"Showing S37 and S38 (CURRENT){filter_info}\n"
                f"{len(players)} player(s) shown\n\n"
                f"{table_block}\n\n"
                f"_Last update: {now} WIB_"
            )
        else:
            content = (
                f"**{CLAN_NAME} {CLAN_EMOJI} — Lunar Medal Tracker (cont.)**\n\n"
                f"{table_block}"
            )

        messages.append(content)

    return messages


# ========== BAGIAN DISCORD BOT ==========



DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
  # ganti di lokal kamu


intents = discord.Intents.default()
bot = commands.Bot(command_prefix="!", intents=intents)


@bot.event
async def on_ready():
    print(f"Bot logged in as {bot.user} (ID: {bot.user.id})")
    try:
        synced = await bot.tree.sync()
        print(f"Synced {len(synced)} slash command(s).")
    except Exception as e:
        print("Gagal sync commands:", e)


@bot.tree.command(name="lunar", description="Show Lunar S37 & S38 medal tracker")
@app_commands.choices(
    mode=[
        app_commands.Choice(name="All", value="all"),
        app_commands.Choice(name="Gain only", value="gain"),
        app_commands.Choice(name="Loss only", value="loss"),
    ]
)
async def lunar_command(
    interaction: discord.Interaction,
    mode: Optional[app_commands.Choice[str]] = None,
):
    # Kasih indikator "bot lagi mikir" biar tidak timeout
    await interaction.response.defer(thinking=True)

    try:
        html = fetch_lunar_html()
        players = parse_lunar_table(html)
        if not players:
            await interaction.followup.send("Tidak ada data pemain yang terbaca dari tabel.")
            return

        # Tentukan mode filter
        mode_value = mode.value if mode else "all"

        if mode_value == "gain":
            players = [p for p in players if p.get("delta") is not None and p["delta"] > 0]
            mode_label = "Gain only"
        elif mode_value == "loss":
            players = [p for p in players if p.get("delta") is not None and p["delta"] < 0]
            mode_label = "Loss only"
        else:
            mode_label = None  # All

        if not players:
            await interaction.followup.send("Tidak ada pemain yang cocok dengan filter ini.")
            return

        messages = build_table_messages(players, mode_label=mode_label)

        for content in messages:
            await interaction.followup.send(content)

    except Exception as e:
        await interaction.followup.send(f"Terjadi error saat mengambil data: `{e}`")


if __name__ == "__main__":
    if not DISCORD_TOKEN:
        print("DISCORD_TOKEN tidak ditemukan di environment.")
    else:
        bot.run(DISCORD_TOKEN)
