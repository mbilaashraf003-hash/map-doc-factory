import asyncio
import html as html_lib
import json
import re
import shutil
import subprocess
import sys
import wave
from datetime import datetime
from pathlib import Path

import edge_tts
import numpy as np

FACTORY_DIR = Path(__file__).resolve().parent
QUEUE_PATH = FACTORY_DIR / "topics_queue.json"
VOICE = "en-US-AndrewMultilingualNeural"
SR = 48000

GLOBE_KEY_ALIASES = {
    "United States": "United States of America",
    "USA": "United States of America",
    "UAE": "United Arab Emirates",
    "UK": "United Kingdom",
}

ROULETTE_NAMES = [
    "JAPAN", "BRAZIL", "INDIA", "NORWAY", "EGYPT", "GERMANY",
    "MEXICO", "QATAR", "KENYA", "CANADA", "ITALY", "AUSTRALIA",
    "THAILAND", "SWEDEN", "CHILE", "FRANCE", "MOROCCO", "PERU",
]

# Crisp inline vector icons (100% OS-independent, zero emoji font issues on Linux!)
VECTOR_ICONS = {
    "mosquito": (
        '<ellipse cx="225" cy="215" rx="68" ry="26" transform="rotate(-22 225 215)" fill="#e2e8f0" stroke="#16181c" stroke-width="6"/>'
        '<ellipse cx="375" cy="215" rx="68" ry="26" transform="rotate(22 375 215)" fill="#e2e8f0" stroke="#16181c" stroke-width="6"/>'
        '<path d="M268 250 L185 275 L165 315 M268 280 L195 320 L180 360 M332 250 L415 275 L435 315 M332 280 L405 320 L420 360" fill="none" stroke="#16181c" stroke-width="7" stroke-linecap="round"/>'
        '<ellipse cx="300" cy="295" rx="34" ry="54" fill="#374151" stroke="#16181c" stroke-width="7"/>'
        '<circle cx="300" cy="222" r="28" fill="#1f2937" stroke="#16181c" stroke-width="7"/>'
        '<line x1="300" y1="194" x2="300" y2="128" stroke="#16181c" stroke-width="7" stroke-linecap="round"/>'
        '<circle cx="290" cy="218" r="7" fill="#fff"/><circle cx="310" cy="218" r="7" fill="#fff"/>'
    ),
    "gum": (
        '<rect x="200" y="185" width="200" height="145" rx="22" fill="#ec4899" stroke="#16181c" stroke-width="8"/>'
        '<rect x="220" y="210" width="160" height="48" rx="10" fill="#fce7f3" stroke="#16181c" stroke-width="5"/>'
        '<text x="300" y="246" text-anchor="middle" font-size="30" font-weight="900" fill="#be185d">GUM</text>'
        '<circle cx="355" cy="300" r="28" fill="#f472b6" stroke="#16181c" stroke-width="6"/>'
    ),
    "car": (
        '<path d="M185 280 L215 205 L385 205 L415 280 Z" fill="#e63946" stroke="#16181c" stroke-width="8" stroke-linejoin="round"/>'
        '<rect x="165" y="265" width="270" height="65" rx="18" fill="#ef4444" stroke="#16181c" stroke-width="8"/>'
        '<circle cx="220" cy="335" r="32" fill="#374151" stroke="#16181c" stroke-width="7"/><circle cx="220" cy="335" r="12" fill="#f4efe6"/>'
        '<circle cx="380" cy="335" r="32" fill="#374151" stroke="#16181c" stroke-width="7"/><circle cx="380" cy="335" r="12" fill="#f4efe6"/>'
    ),
    "billboard": (
        '<rect x="175" y="175" width="250" height="150" rx="14" fill="#38bdf8" stroke="#16181c" stroke-width="8"/>'
        '<text x="300" y="245" text-anchor="middle" font-size="38" font-weight="900" fill="#fff" stroke="#16181c" stroke-width="3">SALE</text>'
        '<text x="300" y="290" text-anchor="middle" font-size="34" font-weight="900" fill="#f7c948" stroke="#16181c" stroke-width="2">AD 50%</text>'
    ),
    "phone_hand": (
        '<rect x="235" y="155" width="130" height="210" rx="22" fill="#1f2937" stroke="#16181c" stroke-width="8"/>'
        '<rect x="250" y="180" width="100" height="155" rx="10" fill="#38bdf8" stroke="#16181c" stroke-width="5"/>'
        '<circle cx="300" cy="350" r="8" fill="#f4efe6"/>'
    ),
    "plastic": (
        '<path d="M235 190 L365 190 L380 355 L220 355 Z" fill="#93c5fd" stroke="#16181c" stroke-width="8" stroke-linejoin="round"/>'
        '<path d="M250 190 C250 145 275 145 275 190 M325 190 C325 145 350 145 350 190" fill="none" stroke="#16181c" stroke-width="8"/>'
    ),
    "money": (
        '<rect x="168" y="190" width="264" height="140" rx="16" fill="#2a9d8f" stroke="#16181c" stroke-width="8"/>'
        '<rect x="190" y="210" width="220" height="100" rx="8" fill="#34d399" stroke="#16181c" stroke-width="5"/>'
        '<circle cx="300" cy="260" r="34" fill="#f7c948" stroke="#16181c" stroke-width="6"/>'
        '<text x="300" y="274" text-anchor="middle" font-size="40" font-weight="900" fill="#16181c">$</text>'
    ),
    "clock": (
        '<circle cx="300" cy="260" r="108" fill="#f4efe6" stroke="#16181c" stroke-width="9"/>'
        '<circle cx="300" cy="260" r="86" fill="#fff" stroke="#16181c" stroke-width="5"/>'
        '<line x1="300" y1="260" x2="300" y2="195" stroke="#16181c" stroke-width="9" stroke-linecap="round"/>'
        '<line x1="300" y1="260" x2="352" y2="282" stroke="#e63946" stroke-width="8" stroke-linecap="round"/>'
        '<circle cx="300" cy="260" r="10" fill="#16181c"/>'
    ),
    "passport": (
        '<rect x="215" y="150" width="170" height="220" rx="16" fill="#1d4ed8" stroke="#16181c" stroke-width="8"/>'
        '<circle cx="300" cy="245" r="42" fill="none" stroke="#f7c948" stroke-width="6"/>'
        '<ellipse cx="300" cy="245" rx="20" ry="42" fill="none" stroke="#f7c948" stroke-width="5"/>'
        '<line x1="258" y1="245" x2="342" y2="245" stroke="#f7c948" stroke-width="5"/>'
        '<rect x="245" y="315" width="110" height="18" rx="6" fill="#f7c948"/>'
    ),
    "book": (
        '<path d="M175 185 Q240 165 300 190 Q360 165 425 185 L425 340 Q360 320 300 345 Q240 320 175 340 Z" fill="#f4efe6" stroke="#16181c" stroke-width="8" stroke-linejoin="round"/>'
        '<line x1="300" y1="190" x2="300" y2="345" stroke="#16181c" stroke-width="7"/>'
        '<line x1="205" y1="225" x2="270" y2="225" stroke="#3a5a99" stroke-width="6" stroke-linecap="round"/>'
        '<line x1="205" y1="255" x2="270" y2="255" stroke="#3a5a99" stroke-width="6" stroke-linecap="round"/>'
        '<line x1="330" y1="225" x2="395" y2="225" stroke="#e63946" stroke-width="6" stroke-linecap="round"/>'
    ),
    "coffee": (
        '<rect x="215" y="215" width="150" height="130" rx="18" fill="#f4efe6" stroke="#16181c" stroke-width="8"/>'
        '<path d="M365 240 C405 240 405 308 365 308" fill="none" stroke="#16181c" stroke-width="9" stroke-linecap="round"/>'
        '<path d="M252 170 Q268 145 255 125 M295 170 Q312 145 298 125 M338 170 Q355 145 342 125" fill="none" stroke="#f7c948" stroke-width="7" stroke-linecap="round"/>'
    ),
    "train": (
        '<rect x="200" y="160" width="200" height="175" rx="34" fill="#e2e8f0" stroke="#16181c" stroke-width="8"/>'
        '<rect x="225" y="190" width="150" height="65" rx="14" fill="#38bdf8" stroke="#16181c" stroke-width="6"/>'
        '<circle cx="242" cy="296" r="14" fill="#f7c948" stroke="#16181c" stroke-width="5"/>'
        '<circle cx="358" cy="296" r="14" fill="#f7c948" stroke="#16181c" stroke-width="5"/>'
        '<line x1="210" y1="365" x2="390" y2="365" stroke="#16181c" stroke-width="9" stroke-linecap="round"/>'
    ),
    "crown": (
        '<path d="M180 320 L165 190 L245 245 L300 165 L355 245 L435 190 L420 320 Z" fill="#f7c948" stroke="#16181c" stroke-width="8" stroke-linejoin="round"/>'
        '<circle cx="165" cy="180" r="14" fill="#e63946" stroke="#16181c" stroke-width="5"/>'
        '<circle cx="300" cy="155" r="16" fill="#38bdf8" stroke="#16181c" stroke-width="5"/>'
        '<circle cx="435" cy="180" r="14" fill="#e63946" stroke="#16181c" stroke-width="5"/>'
    ),
    "food": (
        '<circle cx="300" cy="265" r="105" fill="#f4efe6" stroke="#16181c" stroke-width="8"/>'
        '<circle cx="300" cy="265" r="76" fill="#fde68a" stroke="#16181c" stroke-width="5"/>'
        '<circle cx="280" cy="255" r="20" fill="#e63946" stroke="#16181c" stroke-width="4"/>'
        '<circle cx="322" cy="280" r="18" fill="#2a9d8f" stroke="#16181c" stroke-width="4"/>'
    ),
    "sun": (
        '<circle cx="300" cy="260" r="78" fill="#f7c948" stroke="#16181c" stroke-width="8"/>'
        '<g stroke="#f7c948" stroke-width="12" stroke-linecap="round">'
        '<line x1="300" y1="138" x2="300" y2="162"/><line x1="300" y1="358" x2="300" y2="382"/>'
        '<line x1="178" y1="260" x2="202" y2="260"/><line x1="398" y1="260" x2="422" y2="260"/>'
        '<line x1="214" y1="174" x2="232" y2="192"/><line x1="368" y1="328" x2="386" y2="346"/>'
        '<line x1="386" y1="174" x2="368" y2="192"/><line x1="232" y1="328" x2="214" y2="346"/>'
        '</g>'
    ),
    "cricket": (
        '<rect x="276" y="135" width="48" height="190" rx="14" transform="rotate(-24 300 230)" fill="#f7c948" stroke="#16181c" stroke-width="8"/>'
        '<rect x="288" y="295" width="24" height="72" rx="8" transform="rotate(-24 300 230)" fill="#5c4033" stroke="#16181c" stroke-width="6"/>'
        '<circle cx="378" cy="215" r="38" fill="#e63946" stroke="#16181c" stroke-width="7"/>'
        '<path d="M354 196 Q378 215 398 236" fill="none" stroke="#f4efe6" stroke-width="4" stroke-dasharray="5,5"/>'
    ),
}

MINI_BADGES = {
    "moon": '<svg viewBox="0 0 120 120" width="110" height="110"><path d="M72 20 A40 40 0 1 0 100 76 A32 32 0 1 1 72 20 Z" fill="#f7c948" stroke="#16181c" stroke-width="5"/></svg>',
    "sun": '<svg viewBox="0 0 120 120" width="115" height="115"><circle cx="60" cy="60" r="32" fill="#f7c948" stroke="#16181c" stroke-width="5"/><g stroke="#f7c948" stroke-width="6" stroke-linecap="round"><line x1="60" y1="10" x2="60" y2="20"/><line x1="60" y1="100" x2="60" y2="110"/><line x1="10" y1="60" x2="20" y2="60"/><line x1="100" y1="60" x2="110" y2="60"/></g></svg>',
    "money": '<svg viewBox="0 0 120 120" width="110" height="110"><rect x="14" y="30" width="92" height="60" rx="10" fill="#2a9d8f" stroke="#16181c" stroke-width="5"/><circle cx="60" cy="60" r="18" fill="#f7c948" stroke="#16181c" stroke-width="4"/><text x="60" y="68" text-anchor="middle" font-size="24" font-weight="900" fill="#16181c">$</text></svg>',
    "warning": '<svg viewBox="0 0 120 120" width="110" height="110"><polygon points="60,14 108,98 12,98" fill="#f7c948" stroke="#16181c" stroke-width="6" stroke-linejoin="round"/><text x="60" y="84" text-anchor="middle" font-size="44" font-weight="900" fill="#16181c">!</text></svg>',
    "trophy": '<svg viewBox="0 0 120 120" width="110" height="110"><path d="M35 24 L85 24 L80 62 Q60 80 40 62 Z" fill="#f7c948" stroke="#16181c" stroke-width="5"/><rect x="52" y="72" width="16" height="18" fill="#f7c948" stroke="#16181c" stroke-width="4"/><rect x="38" y="90" width="44" height="12" rx="4" fill="#f7c948" stroke="#16181c" stroke-width="5"/></svg>',
}


def esc(s: str) -> str:
    return html_lib.escape(str(s), quote=True)


def infer_split_icon(label: str, default: str) -> str:
    low = label.lower()
    if any(k in low for k in ("night", "dark", "winter", "cold", "freeze", "snow", "polar")):
        return "moon"
    if any(k in low for k in ("summer", "heat", "chilli", "sun", "45°", "desert", "hot", "warm")):
        return "sun"
    if any(k in low for k in ("$", "tax", "cost", "rich", "salary", "pay", "free", "bill", "wage")):
        return "money"
    if any(k in low for k in ("rank", "best", "#1", "top", "fast", "win", "safe", "paradise", "culture")):
        return "trophy"
    if any(k in low for k in ("ban", "warn", "fine", "wild", "risk", "storm", "hard", "flood", "monsoon", "chaos", "traffic")):
        return "warning"
    return default


def infer_mood(sc: dict) -> str:
    txt = (sc.get("header", "") + " " + sc.get("big_num", "") + " " + sc.get("text", "")).lower()
    if sc.get("snow") or any(k in txt for k in ("snow", "cold", "minus", "freeze", "winter", "dark", "-40", "-5")):
        return "cold"
    if any(k in txt for k in ("$", "million", "rich", "billion", "salary", "tax", "free", "0$", "$0")):
        return "rich"
    if any(k in txt for k in ("ban", "shock", "crazy", "never", "100%", "fine", "zero", "0", "impossible", "wait")):
        return "shocked"
    return "happy"


def infer_life_stage(age_str: str) -> int:
    if not age_str:
        return 0
    m = re.search(r"(\d+)", age_str)
    if not m:
        return 1
    age = int(m.group(1))
    if age <= 2:
        return 0
    if age <= 11:
        return 1
    if age <= 17:
        return 2
    return 3


def render_life_bar(age_str: str) -> str:
    if not age_str:
        return ""
    stage = infer_life_stage(age_str)
    labels = ["BABY", "KID", "TEEN", "ADULT"]
    pills = []
    for i, lbl in enumerate(labels):
        active = i == stage
        done = i < stage
        bg = "#f7c948" if active else ("#2a9d8f" if done else "rgba(244,239,230,0.65)")
        fg = "#16181c" if (active or not done) else "#ffffff"
        pills.append(
            f'<div style="background:{bg};color:{fg};border:4px solid #16181c;border-radius:999px;'
            f'padding:4px 16px;font-size:20px;font-weight:800;">{lbl}</div>'
        )
    return (
        '<div style="position:absolute;top:92px;left:0;right:0;display:flex;justify-content:center;gap:12px;z-index:36;">'
        + "".join(pills)
        + "</div>"
    )


def render_clouds_svg(is_night: bool = False) -> str:
    col = "rgba(255,255,255,0.16)" if is_night else "rgba(244,239,230,0.46)"
    return (
        f'<g opacity="0.9">'
        f'<g fill="{col}">'
        f'<ellipse cx="190" cy="430" rx="115" ry="42"/><circle cx="150" cy="405" r="46"/><circle cx="220" cy="400" r="52"/>'
        f'<ellipse cx="870" cy="520" rx="125" ry="44"/><circle cx="825" cy="495" r="48"/><circle cx="905" cy="492" r="54"/>'
        f'</g></g>'
    )


def render_scene_backdrop(biome: str) -> str:
    clouds = render_clouds_svg()
    if biome == "forest":
        trees = "".join(
            f'<g transform="translate({x}, 980)">'
            f'<polygon points="90,0 180,260 0,260" fill="#2f5d38" stroke="#16181c" stroke-width="6" stroke-linejoin="round"/>'
            f'<polygon points="90,110 190,390 -10,390" fill="#2a5432" stroke="#16181c" stroke-width="6" stroke-linejoin="round"/>'
            f'<rect x="74" y="390" width="32" height="90" fill="#5c4033" stroke="#16181c" stroke-width="5"/>'
            f'</g>'
            for x in (-30, 180, 390, 610, 820)
        )
        return f'<svg viewBox="0 0 1080 1920" width="1080" height="1920" style="position:absolute;inset:0;">{clouds}{trees}</svg>'
    if biome == "alps":
        return (
            '<svg viewBox="0 0 1080 1920" width="1080" height="1920" style="position:absolute;inset:0;">'
            f'{clouds}'
            '<polygon points="-40,1220 260,720 560,1220" fill="#64748b" stroke="#16181c" stroke-width="7"/>'
            '<polygon points="162,884 260,720 358,884 310,910 260,880 210,910" fill="#f4efe6" stroke="#16181c" stroke-width="6"/>'
            '<polygon points="420,1220 770,660 1120,1220" fill="#475569" stroke="#16181c" stroke-width="7"/>'
            '<polygon points="650,852 770,660 890,852 830,882 770,848 710,882" fill="#f4efe6" stroke="#16181c" stroke-width="6"/>'
            '</svg>'
        )
    if biome == "city":
        blds = "".join(
            f'<rect x="{x}" y="{y}" width="{w}" height="{1180-y}" fill="{col}" stroke="#16181c" stroke-width="6"/>'
            f'<rect x="{x+24}" y="{y+36}" width="32" height="36" rx="4" fill="#f7c948" stroke="#16181c" stroke-width="3"/>'
            f'<rect x="{x+w-56}" y="{y+36}" width="32" height="36" rx="4" fill="#f7c948" stroke="#16181c" stroke-width="3"/>'
            for x, y, w, col in [
                (20, 820, 170, "#475569"), (210, 720, 190, "#64748b"),
                (430, 640, 210, "#334155"), (670, 760, 180, "#475569"), (870, 690, 190, "#64748b"),
            ]
        )
        return f'<svg viewBox="0 0 1080 1920" width="1080" height="1920" style="position:absolute;inset:0;">{clouds}{blds}</svg>'
    if biome == "desert":
        return (
            '<svg viewBox="0 0 1080 1920" width="1080" height="1920" style="position:absolute;inset:0;">'
            f'{clouds}'
            '<circle cx="880" cy="430" r="68" fill="#f7c948" stroke="#16181c" stroke-width="7"/>'
            '<path d="M-40 1240 Q280 960 620 1200 T1140 1120 L1140 1920 L-40 1920 Z" fill="#e9c46a" stroke="#16181c" stroke-width="7"/>'
            '<path d="M220 1280 Q620 1020 1140 1280 L1140 1920 L-40 1920 Z" fill="#d9a441" stroke="#16181c" stroke-width="7"/>'
            '</svg>'
        )
    return (
        '<svg viewBox="0 0 1080 1920" width="1080" height="1920" style="position:absolute;inset:0;">'
        f'{clouds}'
        '<ellipse cx="280" cy="1220" rx="460" ry="180" fill="#3a6b4c" stroke="#16181c" stroke-width="6"/>'
        '<ellipse cx="830" cy="1240" rx="440" ry="190" fill="#477838" stroke="#16181c" stroke-width="6"/>'
        '</svg>'
    )


def render_character_svg(ch: dict, x: int = 380, y: int = 1100, w: int = 320, h: int = 380, elem_id: str = "t-char", mood: str = "happy") -> str:
    shirt = esc(ch.get("shirt", "#f4c430"))
    hair = esc(ch.get("hair", "#3a5a99"))
    skin = esc(ch.get("skin", "#fde2c8"))
    if mood == "shocked":
        eyes = '<circle cx="110" cy="96" r="10" fill="#fff" stroke="#16181c" stroke-width="4"/><circle cx="110" cy="96" r="4" fill="#16181c"/><circle cx="150" cy="96" r="10" fill="#fff" stroke="#16181c" stroke-width="4"/><circle cx="150" cy="96" r="4" fill="#16181c"/>'
        mouth = '<ellipse cx="130" cy="125" rx="11" ry="13" fill="#e63946" stroke="#16181c" stroke-width="5"/>'
        prop = '<path d="M188 62 Q198 80 188 86 Q178 80 188 62 Z" fill="#38bdf8" stroke="#16181c" stroke-width="3.5"/>'
    elif mood == "rich":
        eyes = '<rect x="92" y="88" width="32" height="20" rx="5" fill="#16181c"/><rect x="136" y="88" width="32" height="20" rx="5" fill="#16181c"/><line x1="124" y1="96" x2="136" y2="96" stroke="#16181c" stroke-width="5"/>'
        mouth = '<path d="M114 118 Q130 135 146 118" fill="none" stroke="#16181c" stroke-width="5.5" stroke-linecap="round"/>'
        prop = '<polygon points="205,70 212,86 228,88 216,100 218,116 205,108 192,116 194,100 182,88 198,86" fill="#f7c948" stroke="#16181c" stroke-width="3.5"/>'
    elif mood == "cold":
        eyes = '<circle cx="110" cy="100" r="5.5" fill="#16181c"/><circle cx="150" cy="100" r="5.5" fill="#16181c"/>'
        mouth = '<path d="M114 122 Q122 117 130 122 Q138 127 146 122" fill="none" stroke="#16181c" stroke-width="5" stroke-linecap="round"/>'
        prop = '<rect x="82" y="138" width="96" height="26" rx="12" fill="#e63946" stroke="#16181c" stroke-width="6"/><rect x="140" y="156" width="24" height="58" rx="8" fill="#e63946" stroke="#16181c" stroke-width="5"/>'
    else:
        eyes = '<circle cx="110" cy="100" r="5.5" fill="#16181c"/><circle cx="150" cy="100" r="5.5" fill="#16181c"/>'
        mouth = '<path d="M116 118 Q130 132 144 118" fill="none" stroke="#16181c" stroke-width="5" stroke-linecap="round"/>'
        prop = ""

    return f"""<div id="{esc(elem_id)}" style="position:absolute;left:{x}px;top:{y}px;width:{w}px;height:{h}px;z-index:24;">
      <svg viewBox="0 0 260 320" width="{w}" height="{h}">
        <g id="{esc(elem_id)}-bob">
          <path d="M70 300 L95 145 L165 145 L190 300 Z" fill="{shirt}" stroke="#16181c" stroke-width="7" stroke-linejoin="round"/>
          <circle cx="130" cy="95" r="56" fill="{skin}" stroke="#16181c" stroke-width="7"/>
          <path d="M72 86 C75 40 185 40 188 86 L194 94 L66 94 Z" fill="{hair}" stroke="#16181c" stroke-width="6"/>
          {eyes}
          <ellipse cx="95" cy="112" rx="9" ry="5" fill="#f4978e"/><ellipse cx="165" cy="112" rx="9" ry="5" fill="#f4978e"/>
          {mouth}
          {prop}
        </g>
      </svg>
    </div>"""


def build_scene_dom(sc: dict, ep: dict, idx: int) -> tuple:
    """Build crisp 2D flat-cartoon HTML + GSAP animation lines for any scene template."""
    kind = sc["kind"]
    st, en = sc["start"], sc["end"]
    dur = en - st
    sid = f"s{idx}"
    ch = ep.get("character", {})
    skin = esc(ch.get("skin", "#fde2c8"))
    hair = esc(ch.get("hair", "#d97742"))
    shirt = esc(ch.get("shirt", "#f7c948"))
    age_str = sc.get("age", "")
    life_bar = render_life_bar(age_str)
    age_html = f'<div class="age-stamp">{esc(age_str)}</div>' if age_str else ""

    anim = [f'    tl.set("#{sid}", {{ opacity: 1 }}, {0 if idx == 0 else round(st, 2)});']
    if not sc.get("is_last"):
        anim.append(f'    tl.set("#{sid}", {{ opacity: 0 }}, {round(en, 2)});')

    stars_svg = "".join(
        f'<circle cx="{(k * 137) % 1080}" cy="{(k * 223) % 1350}" r="{2 + (k % 3)}" fill="#fff" opacity="{0.25 + (k % 5) * 0.12:.2f}"/>'
        for k in range(44)
    )

    if kind == "globe":
        dom = f"""    <div id="{sid}" class="scene" style="background: radial-gradient(circle at 50% 54%, #1e3b63 0%, #142a48 100%);">
      <svg viewBox="0 0 1080 1920" width="1080" height="1920" style="position:absolute;inset:0;">{stars_svg}</svg>
      <div id="{sid}-title" style="position:absolute;top:295px;left:50px;right:50px;text-align:center;font-size:76px;font-weight:700;line-height:1.08;-webkit-text-stroke:5px #16181c;paint-order:stroke fill;text-shadow:0 7px 0 #16181c;">
        <span style="color:#f4efe6;">Where will you be born</span><br/><span style="color:#f7c948;">this time?</span>
      </div>
      <div id="globe-wrap" style="position:absolute;left:130px;top:540px;width:820px;height:820px;">
        <canvas id="globe-canvas" width="820" height="820"></canvas>
        <div id="g-pin" style="position:absolute;left:368px;top:0px;width:84px;height:290px;">
          <svg viewBox="0 0 84 290" width="84" height="290">
            <polygon points="32,76 52,76 42,272" fill="#e55336" stroke="#16181c" stroke-width="5.5" stroke-linejoin="round"/>
            <circle cx="42" cy="48" r="36" fill="#f4efe6" stroke="#16181c" stroke-width="6.5"/>
            <circle cx="42" cy="48" r="10.5" fill="#16181c"/>
          </svg>
        </div>
      </div>
      <div id="roulette-wrap" style="position:absolute;top:1405px;left:0;right:0;display:flex;justify-content:center;z-index:30;">
        <div id="roulette-pill" style="background:#f4efe6;color:#16181c;border:6px solid #16181c;border-radius:20px;padding:12px 38px;font-size:44px;font-weight:800;letter-spacing:2px;box-shadow:0 8px 0 #16181c;">SPINNING...</div>
      </div>
    </div>"""
        anim.append(f'    tl.fromTo("#{sid}-title", {{ y: -8, opacity: 1 }}, {{ y: 0, opacity: 1, duration: 0.30, ease: "power2.out" }}, 0.02);')
        anim.append(f'    tl.fromTo("#globe-wrap", {{ scale: 0.94, opacity: 1 }}, {{ scale: 1.04, opacity: 1, duration: {round(max(1.8, dur - 0.15), 2)}, ease: "power2.out" }}, 0.02);')
        anim.append(f'    tl.fromTo("#g-pin", {{ y: -26 }}, {{ y: 0, duration: 0.34, ease: "bounce.out" }}, {round(st + 2.02, 2)});')
        anim.append(f'    tl.fromTo("#roulette-wrap", {{ scale: 0.92, opacity: 1 }}, {{ scale: 1, opacity: 1, duration: 0.25, ease: "back.out(1.6)" }}, 0.04);')
        return dom, anim

    if kind == "ticket":
        bd = render_scene_backdrop(ep.get("biome", "forest"))
        char_svg = render_character_svg(ch, 380, 1105, 320, 380, f"{sid}-char", mood="happy")
        dom = f"""    <div id="{sid}" class="scene meadow-bg">
      {bd}{char_svg}
      <div id="{sid}-card" class="ticket-card">
        <div class="tk-kicker">BIRTH LOTTERY RESULT</div>
        <div class="tk-place">{esc(ep["country_label"])} · {esc(ep["region_label"])}</div>
        <div class="tk-gender">Born a {esc(ep.get("gender", "girl"))}</div>
        <div class="tk-odds">{esc(ep["odds"])}</div>
        <div class="tk-desc">chance of landing in {esc(ep["country_label"])}</div>
        <div class="tk-est">~{esc(ep["annual_births"])} of 132M global births/yr</div>
      </div>
    </div>"""
        anim.append(f'    tl.fromTo("#{sid}-char", {{ y: 80, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.38, ease: "back.out(1.5)" }}, {round(st + 0.05, 2)});')
        anim.append(f'    tl.fromTo("#{sid}-char-bob", {{ y: 0 }}, {{ y: -7, duration: 0.85, repeat: -1, yoyo: true, ease: "sine.inOut" }}, {round(st + 0.45, 2)});')
        anim.append(f'    tl.fromTo("#{sid}-card", {{ scale: 0.70, y: 44, rotation: -3, opacity: 0 }}, {{ scale: 1, y: 0, rotation: 0, opacity: 1, duration: 0.44, ease: "back.out(1.7)" }}, {round(st + 0.22, 2)});')
        return dom, anim

    if kind == "parents":
        warm_climate = ep.get("biome") in ("desert", "coastal", "city") or ep.get("climate") == "warm" or abs(float(ep.get("lat", 50))) < 38
        dad_hat = "" if warm_climate else '<path d="M568 230 C570 140 750 140 752 230 Z" fill="#2c3e50" stroke="#16181c" stroke-width="7"/><rect x="562" y="218" width="196" height="32" rx="14" fill="#f4efe6" stroke="#16181c" stroke-width="7"/><circle cx="660" cy="140" r="22" fill="#f4efe6" stroke="#16181c" stroke-width="7"/>'
        dad_hair = '<path d="M568 228 C572 145 748 145 752 228 C735 198 585 198 568 228 Z" fill="#2c3e50" stroke="#16181c" stroke-width="7"/>' if warm_climate else dad_hat
        dom = f"""    <div id="{sid}" class="scene wall-bg">
      {render_life_bar("age 0")}
      <svg viewBox="0 0 1080 1920" width="1080" height="1920" style="position:absolute;inset:0;">
        <rect x="370" y="210" width="340" height="260" rx="8" fill="#8ea3b8" stroke="#16181c" stroke-width="8"/>
        <line x1="540" y1="210" x2="540" y2="470" stroke="#16181c" stroke-width="6"/>
        <line x1="370" y1="340" x2="710" y2="340" stroke="#16181c" stroke-width="6"/>
      </svg>
      <div id="{sid}-badge" class="pill-row" style="top:540px;">
        <div class="sub-pill-tag" style="font-size:52px;padding:10px 42px;">{esc(ep["baby_name"])}</div>
      </div>
      <div id="{sid}-fam" style="position:absolute;left:90px;top:670px;width:900px;height:760px;">
        <svg viewBox="0 0 900 760" width="900" height="760">
          <g id="{sid}-fam-bob">
            <path d="M110 720 L165 360 L335 360 L390 720 Z" fill="#4f7cac" stroke="#16181c" stroke-width="8" stroke-linejoin="round"/>
            <path d="M165 385 L85 260 L125 235 L205 365 Z" fill="#4f7cac" stroke="#16181c" stroke-width="8"/>
            <circle cx="250" cy="275" r="88" fill="{skin}" stroke="#16181c" stroke-width="8"/>
            <path d="M160 270 C162 170 338 170 340 270 C340 310 315 245 250 245 C185 245 160 310 160 270 Z" fill="{hair}" stroke="#16181c" stroke-width="7"/>
            <circle cx="222" cy="276" r="7" fill="#16181c"/><circle cx="278" cy="276" r="7" fill="#16181c"/>
            <ellipse cx="204" cy="296" rx="13" ry="7" fill="#f4978e"/><ellipse cx="296" cy="296" rx="13" ry="7" fill="#f4978e"/>
            <path d="M234 306 Q250 322 266 306" fill="none" stroke="#16181c" stroke-width="6" stroke-linecap="round"/>
            <ellipse cx="345" cy="465" rx="76" ry="52" transform="rotate(-12 345 465)" fill="{shirt}" stroke="#16181c" stroke-width="7"/>
            <circle cx="315" cy="445" r="34" fill="{skin}" stroke="#16181c" stroke-width="6"/>
            <circle cx="305" cy="444" r="4" fill="#16181c"/><circle cx="325" cy="444" r="4" fill="#16181c"/>
            <path d="M510 720 L565 340 L755 340 L810 720 Z" fill="#3a6b4c" stroke="#16181c" stroke-width="8" stroke-linejoin="round"/>
            <path d="M755 375 L845 220 L805 198 L720 350 Z" fill="#3a6b4c" stroke="#16181c" stroke-width="8"/>
            <circle cx="660" cy="245" r="90" fill="{skin}" stroke="#16181c" stroke-width="8"/>
            {dad_hair}
            <circle cx="630" cy="260" r="7" fill="#16181c"/><circle cx="690" cy="260" r="7" fill="#16181c"/>
            <path d="M645 288 Q660 302 675 288" fill="none" stroke="#16181c" stroke-width="5" stroke-linecap="round"/>
          </g>
        </svg>
      </div>
    </div>"""
        anim.append(f'    tl.fromTo("#{sid}-fam", {{ y: 60, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.40, ease: "back.out(1.4)" }}, {round(st + 0.06, 2)});')
        anim.append(f'    tl.fromTo("#{sid}-fam-bob", {{ y: 0 }}, {{ y: -6, duration: 0.90, repeat: -1, yoyo: true, ease: "sine.inOut" }}, {round(st + 0.48, 2)});')
        anim.append(f'    tl.fromTo("#{sid}-badge", {{ scale: 0.35, y: 20, opacity: 0 }}, {{ scale: 1, y: 0, opacity: 1, duration: 0.38, ease: "back.out(2.0)" }}, {round(st + 0.32, 2)});')
        return dom, anim

    if kind == "list_law":
        rows = sc.get("rows", [["Rule A", "BANNED", "no"], ["Rule B", "BANNED", "no"], ["Rule C", "APPROVED", "ok"]])
        rows_html = ""
        for r_i, row in enumerate(rows[:3]):
            label = row[0]
            badge_txt = row[1] if len(row) > 1 else ""
            if len(row) >= 3:
                status = row[2]
            else:
                low_b = str(badge_txt).lower()
                status = "no" if any(w in low_b for w in ("ban", "illegal", "crime", "rude", "offens", "imposs", "no", "skip", "trap", "tax")) else "ok"
            col = "#2a9d8f" if status == "ok" else "#e63946"
            rot = -4 if r_i % 2 == 0 else 4
            border = "border-bottom:3px dashed #cbd5e1;" if r_i < 2 else ""
            rows_html += (
                f'<div style="display:flex;justify-content:space-between;align-items:center;font-size:38px;font-weight:700;padding:18px 0;{border}">'
                f'<span>{esc(label)}</span>'
                f'<span id="{sid}-r{r_i}" style="background:{col};color:#fff;border:5px solid #16181c;padding:4px 18px;border-radius:12px;transform:rotate({rot}deg);">{esc(badge_txt)}</span>'
                f'</div>'
            )
        char_svg = render_character_svg(ch, 56, 1140, 260, 310, f"{sid}-char", mood=infer_mood(sc))
        dom = f"""    <div id="{sid}" class="scene wall-bg">
      {life_bar}
      <div class="top-cartoon-title">{esc(sc["header"])}</div>
      {age_html}
      <div id="{sid}-card" style="position:absolute;left:155px;top:448px;width:770px;background:#f4efe6;border:7px solid #16181c;border-radius:26px;padding:38px 42px;box-shadow:0 18px 0 rgba(22,24,28,0.22);z-index:20;">
        <div style="font-size:40px;font-weight:800;text-align:center;border-bottom:5px solid #16181c;padding-bottom:14px;margin-bottom:22px;">{esc(sc.get("card_title", "OFFICIAL RULES"))}</div>
        {rows_html}
      </div>
      {char_svg}
    </div>"""
        anim.append(f'    tl.fromTo("#{sid}-card", {{ scale: 0.74, y: 50, opacity: 0 }}, {{ scale: 1, y: 0, opacity: 1, duration: 0.40, ease: "back.out(1.5)" }}, {round(st + 0.10, 2)});')
        anim.append(f'    tl.fromTo("#{sid}-char", {{ x: -70, opacity: 0 }}, {{ x: 0, opacity: 1, duration: 0.36, ease: "back.out(1.5)" }}, {round(st + 0.20, 2)});')
        anim.append(f'    tl.fromTo("#{sid}-r0", {{ scale: 1.65, opacity: 0 }}, {{ scale: 1, opacity: 1, duration: 0.26, ease: "back.out(1.8)" }}, {round(st + dur * 0.26, 2)});')
        anim.append(f'    tl.fromTo("#{sid}-r1", {{ scale: 1.65, opacity: 0 }}, {{ scale: 1, opacity: 1, duration: 0.26, ease: "back.out(1.8)" }}, {round(st + dur * 0.40, 2)});')
        anim.append(f'    tl.fromTo("#{sid}-r2", {{ scale: 1.65, opacity: 0 }}, {{ scale: 1, opacity: 1, duration: 0.26, ease: "back.out(1.8)" }}, {round(st + dur * 0.54, 2)});')
        return dom, anim

    if kind == "ban_sign":
        icon_key = sc.get("icon", "mosquito")
        icon_markup = VECTOR_ICONS.get(icon_key, VECTOR_ICONS["mosquito"])
        pill_html = f'<div id="{sid}-pill" class="pill-row" style="top:310px;"><div class="sub-pill-tag" style="background:#f4efe6;">{esc(sc["pill"])}</div></div>' if sc.get("pill") else ""
        bd = render_scene_backdrop(ep.get("biome", "forest"))
        is_ban = sc.get("is_ban")
        if is_ban is None:
            chk_txt = sc.get("header", "").lower()
            is_ban = any(k in chk_txt for k in ("zero", "ban", "no ", "illegal", "stopped", "never", "without", "can't", "quit", "don't", "vaping", "inflation", "tiny", "strict", "disconnect"))
        ring_markup = (
            f'<g id="{sid}-ban">'
            f'<circle cx="300" cy="260" r="190" fill="none" stroke="#e63946" stroke-width="26"/>'
            f'<line x1="165" y1="125" x2="435" y2="395" stroke="#e63946" stroke-width="26" stroke-linecap="round"/>'
            f'</g>'
        ) if is_ban else (
            f'<g id="{sid}-ban">'
            f'<circle cx="300" cy="260" r="192" fill="none" stroke="#2a9d8f" stroke-width="22"/>'
            f'</g>'
        )
        dom = f"""    <div id="{sid}" class="scene meadow-bg">
      {bd}{life_bar}
      <div class="top-cartoon-title">{esc(sc["header"])}</div>
      {age_html}{pill_html}
      <div id="{sid}-sign" style="position:absolute;left:240px;top:495px;width:600px;height:660px;z-index:22;">
        <svg viewBox="0 0 600 660" width="600" height="660">
          <rect x="282" y="420" width="36" height="220" fill="#5c4033" stroke="#16181c" stroke-width="7"/>
          <circle cx="300" cy="260" r="215" fill="#f4efe6" stroke="#16181c" stroke-width="10"/>
          {icon_markup}
          {ring_markup}
        </svg>
      </div>
    </div>"""
        anim.append(f'    tl.fromTo("#{sid}-sign", {{ scale: 0.54, rotation: -8, opacity: 0 }}, {{ scale: 1, rotation: 0, opacity: 1, duration: 0.40, ease: "back.out(1.8)" }}, {round(st + 0.14, 2)});')
        anim.append(f'    tl.fromTo("#{sid}-ban", {{ scale: 1.65, opacity: 0 }}, {{ scale: 1, opacity: 1, duration: 0.32, ease: "expo.out" }}, {round(st + dur * 0.34, 2)});')
        return dom, anim

    if kind == "receipt_zero":
        rows = sc.get("rows", [["College Tuition", "$0"], ["Hospital Birth", "$0"], ["Sales Tax", "$0"]])
        rows_html = "".join(
            f'<div style="display:flex;justify-content:space-between;font-size:38px;font-weight:700;padding:16px 0;border-bottom:3px dashed #cbd5e1;"><span>{esc(k)}</span><span style="color:#2a9d8f;">{esc(v)}</span></div>'
            for k, v in rows[:3]
        )
        char_svg = render_character_svg(ch, 750, 1140, 260, 310, f"{sid}-char", mood="rich")
        dom = f"""    <div id="{sid}" class="scene wall-bg">
      {life_bar}
      <div class="top-cartoon-title">{esc(sc["header"])}</div>
      {age_html}
      <div id="{sid}-rec" style="position:absolute;left:200px;top:448px;width:660px;background:#ffffff;border:7px solid #16181c;border-radius:14px;padding:40px 44px;box-shadow:0 18px 0 rgba(22,24,28,0.22);z-index:20;">
        <div style="font-size:42px;font-weight:800;text-align:center;letter-spacing:3px;border-bottom:5px solid #16181c;padding-bottom:14px;margin-bottom:22px;">{esc(sc.get("card_title", "RECEIPT"))}</div>
        {rows_html}
        <div style="display:flex;justify-content:space-between;font-size:48px;font-weight:800;padding-top:24px;">
          <span>TOTAL</span><span style="color:#e63946;">{esc(sc.get("total", "$0"))}</span>
        </div>
      </div>
      {char_svg}
    </div>"""
        anim.append(f'    tl.fromTo("#{sid}-rec", {{ y: 85, scale: 0.80, opacity: 0 }}, {{ y: 0, scale: 1, opacity: 1, duration: 0.42, ease: "back.out(1.6)" }}, {round(st + 0.12, 2)});')
        anim.append(f'    tl.fromTo("#{sid}-char", {{ x: 70, opacity: 0 }}, {{ x: 0, opacity: 1, duration: 0.36, ease: "back.out(1.5)" }}, {round(st + 0.24, 2)});')
        return dom, anim

    if kind == "big_stat":
        bg_cls = "snow-bg" if sc.get("snow") else "meadow-bg"
        bd = render_scene_backdrop("alps" if sc.get("snow") else ep.get("biome", "forest"))
        mood = infer_mood(sc)
        char_svg = render_character_svg(ch, 58, 1085, 290, 345, f"{sid}-char", mood=mood)
        dom = f"""    <div id="{sid}" class="scene {bg_cls}">
      {bd}{life_bar}
      <div class="top-cartoon-title">{esc(sc["header"])}</div>
      {age_html}
      <div id="{sid}-pill" class="pill-row" style="top:310px;"><div class="sub-pill-tag" style="background:#f4efe6;">{esc(sc.get("pill", ""))}</div></div>
      <div id="{sid}-box" style="position:absolute;left:145px;top:495px;width:790px;background:#f4efe6;border:8px solid #16181c;border-radius:36px;padding:48px 36px;text-align:center;box-shadow:0 20px 0 rgba(22,24,28,0.22);z-index:20;">
        <div style="font-size:122px;font-weight:800;line-height:0.95;color:#f7c948;-webkit-text-stroke:6px #16181c;paint-order:stroke fill;text-shadow:0 8px 0 #16181c;">{esc(sc["big_num"])}</div>
        <div style="margin-top:16px;font-size:44px;font-weight:800;color:#16181c;">{esc(sc["big_sub"])}</div>
        <div style="margin-top:8px;font-size:28px;font-weight:700;color:#4b5563;">{esc(sc.get("big_note", ""))}</div>
      </div>
      {char_svg}
    </div>"""
        anim.append(f'    tl.fromTo("#{sid}-pill", {{ scale: 0.55, opacity: 0 }}, {{ scale: 1, opacity: 1, duration: 0.36, ease: "back.out(1.8)" }}, {round(st + 0.12, 2)});')
        anim.append(f'    tl.fromTo("#{sid}-box", {{ scale: 0.68, y: 45, opacity: 0 }}, {{ scale: 1, y: 0, opacity: 1, duration: 0.42, ease: "back.out(1.7)" }}, {round(st + 0.22, 2)});')
        anim.append(f'    tl.fromTo("#{sid}-char", {{ y: 70, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.36, ease: "back.out(1.5)" }}, {round(st + 0.28, 2)});')
        anim.append(f'    tl.fromTo("#{sid}-char-bob", {{ y: 0 }}, {{ y: -6, duration: 0.80, repeat: -1, yoyo: true, ease: "sine.inOut" }}, {round(st + 0.65, 2)});')
        return dom, anim

    if kind == "rank_shield":
        bd = render_scene_backdrop(ep.get("biome", "forest"))
        dom = f"""    <div id="{sid}" class="scene meadow-bg">
      {bd}{life_bar}
      <div class="top-cartoon-title">{esc(sc["header"])}</div>
      {age_html}
      <div id="{sid}-sh" style="position:absolute;left:230px;top:435px;width:620px;height:760px;z-index:22;">
        <svg viewBox="0 0 620 760" width="620" height="760">
          <path d="M310 60 L540 150 L540 380 C540 540 310 670 310 670 C310 670 80 540 80 380 L80 150 Z" fill="#f7c948" stroke="#16181c" stroke-width="12" stroke-linejoin="round"/>
          <path d="M310 110 L495 182 L495 375 C495 505 310 612 310 612 C310 612 125 505 125 375 L125 182 Z" fill="#2a9d8f" stroke="#16181c" stroke-width="8" stroke-linejoin="round"/>
          <text x="310" y="315" text-anchor="middle" font-size="114" font-weight="900" fill="#f7c948" stroke="#16181c" stroke-width="6">{esc(sc["rank_big"])}</text>
          <text x="310" y="395" text-anchor="middle" font-size="34" font-weight="900" fill="#ffffff" stroke="#16181c" stroke-width="3">{esc(sc["rank_title"])}</text>
          <text x="310" y="455" text-anchor="middle" font-size="27" font-weight="800" fill="#f4efe6">{esc(sc.get("rank_sub", ""))}</text>
        </svg>
      </div>
    </div>"""
        anim.append(f'    tl.fromTo("#{sid}-sh", {{ scale: 0.55, y: 40, opacity: 0 }}, {{ scale: 1, y: 0, opacity: 1, duration: 0.42, ease: "back.out(1.7)" }}, {round(st + 0.14, 2)});')
        return dom, anim

    if kind == "phone_card":
        dom = f"""    <div id="{sid}" class="scene wall-bg">
      {life_bar}
      <div class="top-cartoon-title">{esc(sc["header"])}</div>
      {age_html}
      <div id="{sid}-cl" style="position:absolute;left:90px;top:730px;width:340px;height:660px;">
        <svg viewBox="0 0 340 660" width="340" height="660">
          <path d="M55 640 L105 320 L235 320 L285 640 Z" fill="#4f7cac" stroke="#16181c" stroke-width="8"/>
          <circle cx="170" cy="230" r="82" fill="{skin}" stroke="#16181c" stroke-width="8"/>
          <path d="M88 225 C92 140 248 140 252 225 Z" fill="{hair}" stroke="#16181c" stroke-width="7"/>
          <circle cx="145" cy="232" r="6.5" fill="#16181c"/><circle cx="195" cy="232" r="6.5" fill="#16181c"/>
          <path d="M155 260 Q170 272 185 260" fill="none" stroke="#16181c" stroke-width="5" stroke-linecap="round"/>
        </svg>
      </div>
      <div id="{sid}-cr" style="position:absolute;right:90px;top:730px;width:340px;height:660px;">
        <svg viewBox="0 0 340 660" width="340" height="660">
          <path d="M55 640 L105 320 L235 320 L285 640 Z" fill="#e76f51" stroke="#16181c" stroke-width="8"/>
          <circle cx="170" cy="230" r="82" fill="{skin}" stroke="#16181c" stroke-width="8"/>
          <path d="M88 215 C92 145 248 145 252 215 Z" fill="#2c3e50" stroke="#16181c" stroke-width="7"/>
          <circle cx="145" cy="232" r="6.5" fill="#16181c"/><circle cx="195" cy="232" r="6.5" fill="#16181c"/>
          <path d="M155 260 Q170 272 185 260" fill="none" stroke="#16181c" stroke-width="5" stroke-linecap="round"/>
        </svg>
      </div>
      <div id="{sid}-card" style="position:absolute;left:220px;top:380px;width:640px;background:#f4efe6;border:7px solid #16181c;border-radius:36px;padding:28px 32px;text-align:center;box-shadow:0 16px 0 rgba(22,24,28,0.22);z-index:28;">
        <div style="font-size:28px;font-weight:700;color:#6b7280;">{esc(sc.get("card_kicker", ""))}</div>
        <div style="font-size:48px;font-weight:800;color:#2a9d8f;margin-top:6px;">{esc(sc["card_main"])}</div>
        <div style="font-size:26px;font-weight:700;color:#16181c;margin-top:4px;">{esc(sc.get("card_sub", ""))}</div>
      </div>
    </div>"""
        anim.append(f'    tl.fromTo("#{sid}-cl", {{ x: -80, opacity: 0 }}, {{ x: 0, opacity: 1, duration: 0.38, ease: "power2.out" }}, {round(st + 0.08, 2)});')
        anim.append(f'    tl.fromTo("#{sid}-cr", {{ x: 80, opacity: 0 }}, {{ x: 0, opacity: 1, duration: 0.38, ease: "power2.out" }}, {round(st + 0.08, 2)});')
        anim.append(f'    tl.fromTo("#{sid}-card", {{ scale: 0.42, opacity: 0 }}, {{ scale: 1, opacity: 1, duration: 0.38, ease: "back.out(1.9)" }}, {round(st + dur * 0.32, 2)});')
        return dom, anim

    if kind == "compare_split":
        top_ico_k = sc.get("top_icon") or infer_split_icon(sc["top_label"], "moon")
        bot_ico_k = sc.get("bot_icon") or infer_split_icon(sc["bot_label"], "sun")
        top_ico = MINI_BADGES.get(top_ico_k, MINI_BADGES["moon"])
        bot_ico = MINI_BADGES.get(bot_ico_k, MINI_BADGES["sun"])
        dom = f"""    <div id="{sid}" class="scene">
      {life_bar}
      <div id="{sid}-wrap" style="position:absolute;inset:0;display:grid;grid-template-rows:1fr 1fr;">
        <div style="background:{esc(sc.get("top_bg", "#173255"))};border-bottom:8px solid #16181c;display:flex;flex-direction:column;align-items:center;justify-content:center;padding:80px 55px 20px;text-align:center;">
          {top_ico}
          <div style="font-size:56px;font-weight:800;line-height:1.1;color:#f4efe6;-webkit-text-stroke:4px #16181c;paint-order:stroke fill;margin-top:12px;">{esc(sc["top_label"])}</div>
        </div>
        <div style="background:{esc(sc.get("bot_bg", "#38bdf8"))};display:flex;flex-direction:column;align-items:center;justify-content:center;padding:0 55px 260px;text-align:center;">
          <div id="{sid}-bot" style="display:flex;flex-direction:column;align-items:center;">
            {bot_ico}
            <div style="font-size:56px;font-weight:800;line-height:1.1;color:#f7c948;-webkit-text-stroke:4px #16181c;paint-order:stroke fill;text-shadow:0 5px 0 #16181c;margin-top:10px;">{esc(sc["bot_label"])}</div>
          </div>
        </div>
      </div>
    </div>"""
        anim.append(f'    tl.fromTo("#{sid}-wrap", {{ scale: 0.90, opacity: 0 }}, {{ scale: 1, opacity: 1, duration: 0.38, ease: "back.out(1.5)" }}, {round(st + 0.12, 2)});')
        anim.append(f'    tl.fromTo("#{sid}-bot", {{ y: 40, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.38, ease: "back.out(1.6)" }}, {round(st + dur * 0.34, 2)});')
        return dom, anim

    # Finale scene: starry aurora ending + character + Life Score Comment-Bait Stamp!
    sky = sc.get("sky", "linear-gradient(180deg, #0d253f 0%, #144d53 45%, #2a9d8f 72%, #2f5d38 72.5%, #23472a 100%)")
    tier = esc(ep.get("tier_label", "KEEP OR RE-SPIN?"))
    dom = f"""    <div id="{sid}" class="scene" style="background: {esc(sky)};">
      <svg viewBox="0 0 1080 1920" width="1080" height="1920" style="position:absolute;inset:0;">
        {stars_svg}
        <path d="M-40 360 Q280 180 560 320 T1120 240 L1120 500 Q760 410 490 540 T-40 480 Z" fill="#4ade80" opacity="0.34"/>
      </svg>
      <div id="{sid}-pill" class="pill-row" style="top:190px;">
        <div class="sub-pill-tag" style="font-size:48px;padding:12px 44px;">{esc(ep["odds"])} · {esc(ep["country_label"].upper())}</div>
      </div>
      <div id="{sid}-hero" style="position:absolute;left:290px;top:520px;width:500px;height:660px;">
        <svg viewBox="0 0 400 560" width="500" height="660">
          <g id="{sid}-hero-bob">
            <path d="M85 530 L135 280 L265 280 L315 530 Z" fill="{shirt}" stroke="#16181c" stroke-width="9" stroke-linejoin="round"/>
            <circle cx="200" cy="195" r="88" fill="{skin}" stroke="#16181c" stroke-width="9"/>
            <path d="M112 186 C118 96 282 96 288 186 C290 220 264 168 200 168 C136 168 110 220 112 186 Z" fill="{hair}" stroke="#16181c" stroke-width="8"/>
            <circle cx="172" cy="198" r="7" fill="#16181c"/><circle cx="228" cy="198" r="7" fill="#16181c"/>
            <ellipse cx="152" cy="216" rx="13" ry="7" fill="#f4978e"/><ellipse cx="248" cy="216" rx="13" ry="7" fill="#f4978e"/>
            <path d="M180 226 Q200 245 220 226" fill="none" stroke="#16181c" stroke-width="6" stroke-linecap="round"/>
          </g>
        </svg>
      </div>
      <div id="{sid}-verdict" style="position:absolute;left:180px;top:1190px;width:720px;background:#f4efe6;border:7px solid #16181c;border-radius:26px;padding:22px 28px;text-align:center;box-shadow:0 14px 0 #16181c;">
        <div style="font-size:26px;font-weight:800;color:#6b7280;letter-spacing:2px;">RATE THIS SPAWN OUT OF 10</div>
        <div style="font-size:44px;font-weight:900;color:#e63946;margin-top:4px;">{tier}</div>
      </div>
    </div>"""
    anim.append(f'    tl.fromTo("#{sid}-hero", {{ scale: 0.78, y: 50, opacity: 0 }}, {{ scale: 1, y: 0, opacity: 1, duration: 0.45, ease: "back.out(1.5)" }}, {round(st + 0.12, 2)});')
    anim.append(f'    tl.fromTo("#{sid}-hero-bob", {{ y: 0 }}, {{ y: -8, duration: 0.90, repeat: -1, yoyo: true, ease: "sine.inOut" }}, {round(st + 0.60, 2)});')
    anim.append(f'    tl.fromTo("#{sid}-pill", {{ scale: 0.65, opacity: 0 }}, {{ scale: 1, opacity: 1, duration: 0.38, ease: "back.out(1.7)" }}, {round(st + 0.25, 2)});')
    anim.append(f'    tl.fromTo("#{sid}-verdict", {{ y: 36, scale: 0.85, opacity: 0 }}, {{ y: 0, scale: 1, opacity: 1, duration: 0.40, ease: "back.out(1.8)" }}, {round(st + dur * 0.45, 2)});')
    return dom, anim


async def _stream_tts(clean: str, voice_name: str, out_mp3: Path):
    communicate = edge_tts.Communicate(clean, voice_name, rate="+5%", boundary="WordBoundary")
    words = []
    got_audio = False
    with open(out_mp3, "wb") as f:
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
                got_audio = True
            elif chunk["type"] in ("WordBoundary", "SentenceBoundary"):
                s = chunk["offset"] / 10_000_000.0
                d = chunk["duration"] / 10_000_000.0
                words.append({"text": chunk["text"], "start": s, "end": s + d})
    if not got_audio or out_mp3.stat().st_size <= 1000:
        raise RuntimeError(f"Empty audio from {voice_name}")
    return words


async def synth_segment(text: str, out_mp3: Path):
    clean = text.replace("...", ",").replace("—", ", ")
    for voice_name in (VOICE, VOICE, "en-US-ChristopherNeural", "en-US-GuyNeural"):
        try:
            return await asyncio.wait_for(_stream_tts(clean, voice_name, out_mp3), timeout=28.0)
        except Exception:
            await asyncio.sleep(0.5)
            continue
    raise RuntimeError("All Edge TTS voices failed")


def fallback_words(text: str, dur: float):
    toks = text.split()
    weights = [max(2, len(t)) for t in toks]
    tot = sum(weights) or 1
    cur = 0.0
    out = []
    for tok, w in zip(toks, weights):
        d = (w / tot) * dur
        out.append({"text": tok, "start": cur, "end": cur + d})
        cur += d
    return out


def probe_duration(path: Path) -> float:
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(path)
    ]).decode().strip()
    return float(out)


def _apply_highlights(txt: str, highlights) -> str:
    if isinstance(highlights, str):
        highlights = [highlights]
    clean_hl = [h.rstrip(".,!?").strip() for h in (highlights or []) if isinstance(h, str) and len(h.rstrip(".,!?").strip()) >= 2]
    if not clean_hl:
        return esc(txt)
    pat = "|".join(rf"{re.escape(h)}[.,!?]?" for h in sorted(clean_hl, key=len, reverse=True))
    out = []
    pos = 0
    for m in re.finditer(pat, txt, flags=re.I):
        if m.start() > pos:
            out.append(esc(txt[pos:m.start()]))
        out.append(f'<span class="cap-hi">{esc(m.group(0))}</span>')
        pos = m.end()
    if pos < len(txt):
        out.append(esc(txt[pos:]))
    return "".join(out)


def split_sentence_captions(orig_text: str, words: list, highlights: list, max_words: int = 5) -> list:
    orig_toks = orig_text.split()
    if len(orig_toks) == len(words):
        for w, ot in zip(words, orig_toks):
            w["text"] = ot
    chunks = []
    cur = []
    for w in words:
        cur.append(w)
        ends = w["text"].endswith((".", "!", "?"))
        if len(cur) >= max_words or (ends and len(cur) >= 2):
            txt = " ".join(x["text"] for x in cur)
            chunks.append({
                "html": _apply_highlights(txt, highlights),
                "start": round(cur[0]["start"], 3),
                "end": round(max(cur[-1]["end"] + 0.07, cur[0]["start"] + 0.35), 3),
            })
            cur = []
    if cur:
        txt = " ".join(x["text"] for x in cur)
        chunks.append({
            "html": _apply_highlights(txt, highlights),
            "start": round(cur[0]["start"], 3),
            "end": round(max(cur[-1]["end"] + 0.12, cur[0]["start"] + 0.35), 3),
        })
    for i in range(len(chunks) - 1):
        if chunks[i]["end"] > chunks[i + 1]["start"] - 0.02:
            chunks[i]["end"] = round(chunks[i + 1]["start"] - 0.02, 3)
    return chunks


def load_pcm(mp3_path: Path) -> np.ndarray:
    raw = subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", str(mp3_path),
        "-f", "f32le", "-acodec", "pcm_f32le", "-ar", str(SR), "-ac", "2", "pipe:1"
    ])
    return np.frombuffer(raw, dtype=np.float32).reshape(-1, 2)


def make_roulette_tick(dur_s: float = 0.024, freq: float = 920.0) -> np.ndarray:
    n = int(SR * dur_s)
    t = np.arange(n, dtype=np.float32) / SR
    env = np.exp(-t * 170.0)
    sig = env * (0.65 * np.sin(2.0 * np.pi * freq * t) + 0.35 * np.sin(2.0 * np.pi * (freq * 1.9) * t))
    return np.column_stack([sig, sig]).astype(np.float32)


def render_sfx(total_dur: float, cues: list, sfx_dir: Path, out_wav: Path):
    n = int(SR * (total_dur + 1.5))
    buf = np.zeros((n, 2), dtype=np.float32)
    fmap = {
        "ding": ("sfx_ding.mp3", 0.50),
        "pop": ("sfx_pop_soft.mp3", 0.38),
        "whoosh": ("sfx_air_soft.mp3", 0.30),
    }
    cache = {}
    for k, (fn, g) in fmap.items():
        p = sfx_dir / fn
        if p.exists():
            cache[k] = (load_pcm(p), g)
    cache["tick"] = (make_roulette_tick(), 0.24)
    for kind, t0 in cues:
        if kind not in cache:
            continue
        sig, g = cache[kind]
        i0 = int(max(0.0, t0) * SR)
        if i0 >= n:
            continue
        i1 = min(n, i0 + len(sig))
        buf[i0:i1] += sig[: i1 - i0] * g
    buf = np.tanh(buf * 0.95)
    pcm = (np.clip(buf, -0.96, 0.96) * 32767).astype(np.int16)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(pcm.tobytes())


def generate_html(ep: dict, total_dur: float, scenes_timed: list, captions: list) -> str:
    dom_parts = []
    tl_lines = []
    for idx, sc in enumerate(scenes_timed):
        sc_copy = dict(sc)
        sc_copy["is_last"] = (idx == len(scenes_timed) - 1)
        dom, anim = build_scene_dom(sc_copy, ep, idx)
        dom_parts.append(dom)
        tl_lines.extend(anim)

    scenes_html = "\n".join(dom_parts)
    tl_js = "\n".join(tl_lines)
    t_lon = float(ep["lon"])
    t_lat = float(ep["lat"])
    end_lat0 = round(max(-24.0, min(42.0, t_lat - 18.0)), 2)
    globe_target = ep.get("globe_key") or GLOBE_KEY_ALIASES.get(ep["country_label"], ep["country_label"])

    payload_js = json.dumps({
        "dur": round(total_dur, 2),
        "s0_end": scenes_timed[0]["end"],
        "t_lon": t_lon,
        "t_lat": t_lat,
        "end_lat0": end_lat0,
        "country": ep["country_label"].upper(),
        "globe_target": globe_target,
        "roulette": [r for r in ROULETTE_NAMES if r != ep["country_label"].upper()],
        "captions": captions,
    }, ensure_ascii=False)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=1080, height=1920, initial-scale=1.0" />
  <title>{esc(ep["tiktok_title"])}</title>
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=Fredoka:wght@500;600;700&family=Nunito:wght@700;800;900&display=swap" rel="stylesheet" />
  <script src="https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js"></script>
  <script src="assets/map/world_countries.js"></script>
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    html, body {{ width: 1080px; height: 1920px; overflow: hidden; background: #173255; font-family: 'Fredoka', 'Nunito', sans-serif; color: #16181c; }}
    #stage {{ position: relative; width: 1080px; height: 1920px; overflow: hidden; }}
    .scene {{ position: absolute; inset: 0; width: 1080px; height: 1920px; opacity: 0; overflow: hidden; pointer-events: none; }}
    .wall-bg {{ background: linear-gradient(180deg, #b8b5ab 0%, #aba79c 68%, #9b7d5c 68.5%, #8a6c4c 100%); }}
    .meadow-bg {{ background: linear-gradient(180deg, #74849a 0%, #8fa1b5 58%, #477838 58.5%, #3c682e 100%); }}
    .snow-bg {{ background: linear-gradient(180deg, #7d8b99 0%, #99a7b5 62%, #edf2f7 62.5%, #dce5ef 100%); }}
    .top-cartoon-title {{ position: absolute; top: 158px; left: 50px; right: 50px; text-align: center; font-size: 82px; font-weight: 700; line-height: 1.05; color: #f7c948; -webkit-text-stroke: 5px #16181c; paint-order: stroke fill; text-shadow: 0 7px 0 #16181c; z-index: 25; }}
    .pill-row {{ position: absolute; left: 0; right: 0; display: flex; justify-content: center; z-index: 26; }}
    .sub-pill-tag {{ background: #f7c948; color: #16181c; border: 5px solid #16181c; border-radius: 16px; padding: 8px 28px; font-size: 36px; font-weight: 700; box-shadow: 0 6px 0 #16181c; white-space: nowrap; }}
    .age-stamp {{ position: absolute; top: 358px; right: 50px; font-size: 52px; font-weight: 700; color: #f7c948; -webkit-text-stroke: 4px #16181c; paint-order: stroke fill; transform: rotate(-9deg); z-index: 35; }}
    .ticket-card {{ position: absolute; top: 500px; left: 50%; width: 750px; margin-left: -375px; background: #f4efe6; border: 7px solid #16181c; border-radius: 36px; padding: 34px 38px; text-align: center; box-shadow: 0 18px 0 rgba(22,24,28,0.22); z-index: 22; }}
    .tk-kicker {{ font-size: 25px; font-weight: 700; letter-spacing: 3px; color: #6b7280; }}
    .tk-place {{ margin-top: 8px; font-size: 54px; font-weight: 700; color: #16181c; }}
    .tk-gender {{ font-size: 38px; font-weight: 700; color: #d95d39; margin-top: 2px; }}
    .tk-odds {{ margin-top: 6px; font-size: 92px; font-weight: 700; line-height: 1; color: #f7c948; -webkit-text-stroke: 5px #16181c; paint-order: stroke fill; text-shadow: 0 6px 0 #16181c; }}
    .tk-desc {{ margin-top: 12px; font-size: 31px; font-weight: 700; color: #16181c; }}
    .tk-est {{ margin-top: 4px; font-size: 24px; color: #6b7280; }}
    #cap-wrap {{ position: absolute; left: 55px; right: 55px; bottom: 350px; display: flex; justify-content: center; z-index: 60; pointer-events: none; }}
    #cap-pill {{ background: rgba(18,20,25,0.92); border: 4px solid #16181c; border-radius: 20px; padding: 14px 30px; font-family: 'Nunito', sans-serif; font-size: 40px; font-weight: 900; line-height: 1.24; color: #fff; text-align: center; box-shadow: 0 10px 0 rgba(22,24,28,0.45); opacity: 0; }}
    .cap-hi {{ color: #f7c948; }}
    #badge-cta {{ position: absolute; left: 50%; bottom: 245px; transform: translateX(-50%); background: #f4efe6; border: 4px solid #16181c; border-radius: 12px; padding: 6px 20px; font-size: 24px; font-weight: 700; color: #16181c; box-shadow: 0 4px 0 #16181c; z-index: 58; white-space: nowrap; }}
  </style>
</head>
<body>
  <div id="stage" data-composition-id="main" data-width="1080" data-height="1920" data-start="0" data-duration="{total_dur:.2f}">
{scenes_html}
    <div id="cap-wrap"><div id="cap-pill"></div></div>
    <div id="badge-cta">Born in {esc(ep["country_label"])} · {esc(ep["odds"])}</div>
    <div class="track" data-track-id="audio-track">
      <audio id="main-audio" class="clip" data-start="0" data-duration="{total_dur:.2f}" src="assets/audio/final_mix.wav"></audio>
    </div>
  </div>
  <script>
    const D = {payload_js};
    const COUNTRIES = window.__COUNTRIES || {{}};
    const gCanvas = document.getElementById("globe-canvas");
    const gCtx = gCanvas ? gCanvas.getContext("2d") : null;
    const gPin = document.getElementById("g-pin");
    const rPill = document.getElementById("roulette-pill");
    const capPill = document.getElementById("cap-pill");

    function drawCartoonGlobe(t) {{
      if (!gCtx) return;
      const W = 820, H = 820, CX = 410, CY = 415, R = 352;
      gCtx.clearRect(0, 0, W, H);
      gCtx.beginPath();
      gCtx.arc(CX, CY, R + 28, 0, Math.PI * 2);
      gCtx.fillStyle = "rgba(88, 152, 212, 0.18)";
      gCtx.fill();

      const p = Math.min(1, t / 2.10);
      const easeLeft = Math.pow(1 - p, 2.7);
      const lon0 = (D.t_lon - 460.0 * easeLeft) * Math.PI / 180;
      const lat0 = (D.end_lat0 - 18.0 * easeLeft) * Math.PI / 180;

      if (rPill) {{
        if (p >= 0.96) {{
          rPill.textContent = D.country + "!";
          rPill.style.background = "#f7c948";
          rPill.style.color = "#16181c";
        }} else {{
          const idx = Math.floor(Math.pow(p, 0.65) * D.roulette.length) % D.roulette.length;
          rPill.textContent = D.roulette[idx] + "...";
          rPill.style.background = "#f4efe6";
          rPill.style.color = "#16181c";
        }}
      }}

      let pinTipY = 272;
      if (gPin) {{
        const tla = D.t_lat * Math.PI / 180;
        const targetY = CY - R * (Math.cos(lat0) * Math.sin(tla) - Math.sin(lat0) * Math.cos(tla));
        const clampedTop = Math.max(-24, Math.min(180, targetY - 272));
        gPin.style.top = `${{clampedTop.toFixed(1)}}px`;
        pinTipY = clampedTop + 272;
      }}

      gCtx.save();
      gCtx.beginPath();
      gCtx.arc(CX, CY, R, 0, Math.PI * 2);
      const oceanGrad = gCtx.createRadialGradient(CX - 95, CY - 110, 40, CX, CY, R);
      oceanGrad.addColorStop(0, "#6fb2ec");
      oceanGrad.addColorStop(0.65, "#4f90cc");
      oceanGrad.addColorStop(1, "#2c5b8c");
      gCtx.fillStyle = oceanGrad;
      gCtx.fill();
      gCtx.clip();

      for (const name of Object.keys(COUNTRIES)) {{
        const polys = COUNTRIES[name];
        if (!polys) continue;
        const isTarget = name === D.globe_target && p > 0.72;
        gCtx.beginPath();
        let any = false;
        for (const poly of polys) {{
          for (const ring of poly) {{
            let penDown = false;
            for (let i = 0; i < ring.length; i++) {{
              const lo = ring[i][0] * Math.PI / 180;
              const la = ring[i][1] * Math.PI / 180;
              const cosC = Math.sin(lat0) * Math.sin(la) + Math.cos(lat0) * Math.cos(la) * Math.cos(lo - lon0);
              if (cosC < -0.05) {{ penDown = false; continue; }}
              const x = CX + R * Math.cos(la) * Math.sin(lo - lon0);
              const y = CY - R * (Math.cos(lat0) * Math.sin(la) - Math.sin(lat0) * Math.cos(la) * Math.cos(lo - lon0));
              if (!penDown) {{ gCtx.moveTo(x, y); penDown = true; any = true; }}
              else gCtx.lineTo(x, y);
            }}
          }}
        }}
        if (any) {{
          gCtx.fillStyle = isTarget ? "#f7c948" : "#b5c57c";
          gCtx.fill();
          gCtx.strokeStyle = "#16181c";
          gCtx.lineWidth = isTarget ? 3.4 : 2.2;
          gCtx.stroke();
        }}
      }}
      if (p >= 0.96) {{
        const rp = Math.min(1, (t - 2.02) / 0.45);
        if (rp > 0) {{
          gCtx.beginPath();
          gCtx.arc(CX, pinTipY, 12 + rp * 54, 0, Math.PI * 2);
          gCtx.strokeStyle = `rgba(247, 201, 72, ${{(1 - rp * 0.85).toFixed(2)}})`;
          gCtx.lineWidth = 6;
          gCtx.stroke();
        }}
      }}
      const rimGrad = gCtx.createRadialGradient(CX - 70, CY - 80, R * 0.45, CX, CY, R);
      rimGrad.addColorStop(0, "rgba(0,0,0,0)");
      rimGrad.addColorStop(0.80, "rgba(12,24,44,0.10)");
      rimGrad.addColorStop(1, "rgba(8,16,32,0.42)");
      gCtx.fillStyle = rimGrad;
      gCtx.fillRect(0, 0, W, H);
      gCtx.restore();

      gCtx.beginPath();
      gCtx.arc(CX, CY, R, 0, Math.PI * 2);
      gCtx.strokeStyle = "#16181c";
      gCtx.lineWidth = 7.5;
      gCtx.stroke();
    }}

    let lastCap = "";
    function renderCap(t) {{
      if (t < D.s0_end) {{ capPill.style.opacity = "0"; lastCap = ""; return; }}
      let active = null;
      for (const c of D.captions) {{
        if (t >= c.start - 0.02 && t <= c.end + 0.04) {{ active = c; break; }}
      }}
      if (!active) {{
        if (lastCap !== "") {{ lastCap = ""; capPill.style.opacity = "0"; }}
        return;
      }}
      capPill.style.opacity = "1";
      if (active.html !== lastCap) {{ lastCap = active.html; capPill.innerHTML = active.html; }}
    }}

    const state = {{ t: 0 }};
    const tl = gsap.timeline({{
      paused: true,
      onUpdate: () => {{
        const t = tl.time();
        if (t < D.s0_end + 0.15) drawCartoonGlobe(t);
        renderCap(t);
      }},
    }});
    tl.to(state, {{ t: D.dur, duration: D.dur, ease: "none" }}, 0);
{tl_js}
    tl.set({{}}, {{}}, D.dur);

    window.__timelines = window.__timelines || {{}};
    window.__timelines["main"] = tl;
    window.addEventListener("hf-seek", (e) => {{
      const t = (e.detail && typeof e.detail.time === "number") ? e.detail.time : tl.time();
      tl.time(t);
      drawCartoonGlobe(t);
      renderCap(t);
    }});
    drawCartoonGlobe(0);
    renderCap(0);
  </script>
</body>
</html>
"""


async def build_episode(slug_filter=None):
    queue = json.loads(QUEUE_PATH.read_text(encoding="utf-8"))
    ep = None
    if slug_filter:
        for item in queue:
            if item["slug"] == slug_filter:
                ep = item
                break
    else:
        for item in queue:
            if item.get("status") == "pending":
                ep = item
                break
        if ep is None and queue:
            for item in queue:
                item["status"] = "pending"
            QUEUE_PATH.write_text(json.dumps(queue, indent=2, ensure_ascii=False), encoding="utf-8")
            ep = queue[0]

    if ep is None:
        raise RuntimeError("No topics found in topics_queue.json")

    slug = ep["slug"]
    ep_dir = FACTORY_DIR / "episodes" / slug
    assets_dir = ep_dir / "assets"
    audio_dir = assets_dir / "audio"
    map_dir = assets_dir / "map"
    out_dir = ep_dir / "out"
    for d in (audio_dir, map_dir, out_dir):
        d.mkdir(parents=True, exist_ok=True)

    shutil.copyfile(FACTORY_DIR / "assets" / "map" / "world_countries.js", map_dir / "world_countries.js")

    cursor = 0.20
    scenes_timed = []
    captions = []
    seg_wavs = []
    sfx_cues = []
    pause_gap = 0.14

    for idx, sc in enumerate(ep["scenes"]):
        mp3_p = audio_dir / f"sc_{idx}.mp3"
        wav_p = audio_dir / f"sc_{idx}.wav"
        words = await synth_segment(sc["text"], mp3_p)
        dur = probe_duration(mp3_p)
        if not words:
            words = fallback_words(sc["text"], dur)
        subprocess.run([
            "ffmpeg", "-y", "-v", "error", "-i", str(mp3_p),
            "-ar", str(SR), "-ac", "2", str(wav_p)
        ], check=True)
        seg_wavs.append((cursor, wav_p, dur))
        shifted = [{"text": w["text"], "start": cursor + w["start"], "end": cursor + w["end"]} for w in words]
        captions.extend(split_sentence_captions(sc["text"], shifted, sc.get("highlights", []), max_words=5))

        st = round(cursor, 2)
        min_s0 = 2.45 if idx == 0 else dur + pause_gap
        en = round(max(cursor + dur + pause_gap, cursor + min_s0), 2)
        sc_copy = dict(sc)
        sc_copy["start"] = st
        sc_copy["end"] = en
        scenes_timed.append(sc_copy)

        if idx == 0:
            sfx_cues.append(("whoosh", st + 0.04))
            for tk_t in (0.35, 0.50, 0.67, 0.87, 1.12, 1.42, 1.76):
                sfx_cues.append(("tick", tk_t))
            sfx_cues.append(("ding", st + 2.02))
        else:
            sfx_cues.append(("whoosh", st + 0.02))
            sfx_cues.append(("ding" if sc["kind"] in ("parents", "ban_sign", "rank_shield", "phone_card", "finale") else "pop", st + min(0.80, (en - st) * 0.40)))

        cursor = en

    total_dur = max(61.5, round(cursor + 0.65, 2))

    voice_raw = audio_dir / "voice_raw.wav"
    n_tot = int((total_dur + 1.0) * SR)
    vbuf = np.zeros((n_tot, 2), dtype=np.float32)
    for st, wav_p, _ in seg_wavs:
        pcm = load_pcm(wav_p)
        si = int(st * SR)
        ei = min(n_tot, si + len(pcm))
        if ei > si:
            vbuf[si:ei] += pcm[:ei - si]
    vpcm16 = (np.clip(vbuf, -0.98, 0.98) * 32767.0).astype(np.int16)
    with wave.open(str(voice_raw), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(vpcm16.tobytes())

    sfx_wav = audio_dir / "sfx.wav"
    render_sfx(total_dur, sfx_cues, FACTORY_DIR / "assets" / "sfx", sfx_wav)

    bgm_src = FACTORY_DIR / "assets" / "sfx" / "bg_birth_quirky.mp3"
    final_mix = audio_dir / "final_mix.wav"
    fade_out_s = max(0.5, total_dur - 1.2)
    filter_complex = (
        f"[0:a]loudnorm=I=-14:TP=-1.5:LRA=7,volume=1.10[v];"
        f"[1:a]aloop=loop=-1:size=2000000,atrim=0:{total_dur:.2f},highpass=f=45,lowpass=f=11000,"
        f"volume=0.20,afade=t=in:st=0:d=0.4,afade=t=out:st={fade_out_s:.2f}:d=1.1[m];"
        f"[2:a]atrim=0:{total_dur:.2f},volume=0.82[s];"
        f"[v][m][s]amix=inputs=3:duration=longest:dropout_transition=0:normalize=0,alimiter=limit=0.95[out]"
    )
    subprocess.run([
        "ffmpeg", "-y", "-v", "error",
        "-i", str(voice_raw), "-i", str(bgm_src), "-i", str(sfx_wav),
        "-filter_complex", filter_complex,
        "-map", "[out]", "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le",
        str(final_mix),
    ], check=True)

    html_out = generate_html(ep, total_dur, scenes_timed, captions)
    (ep_dir / "index.html").write_text(html_out, encoding="utf-8")

    (ep_dir / "hyperframes.json").write_text(json.dumps({
        "name": slug,
        "entry": "index.html",
        "width": 1080,
        "height": 1920,
        "fps": 60,
        "duration": total_dur,
    }, indent=2), encoding="utf-8")

    ready_dir = FACTORY_DIR / "ready-to-post"
    ready_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y-%m-%d_%H%M")
    ready_mp4 = ready_dir / f"{ts}_{slug}.mp4"
    ready_cap = ready_dir / f"{ts}_{slug}_caption.txt"
    ready_cap.write_text(f"{ep['tiktok_title']}\n\n{ep['tiktok_caption']}\n", encoding="utf-8")

    info = {
        "slug": slug,
        "episode_dir": str(ep_dir),
        "output_mp4": str(out_dir / f"{slug}_tiktok.mp4"),
        "ready_mp4": str(ready_mp4),
        "ready_caption": str(ready_cap),
        "tiktok_title": ep["tiktok_title"],
        "tiktok_caption": ep["tiktok_caption"],
        "voice": VOICE,
        "duration": total_dur,
        "scenes_count": len(scenes_timed),
        "caption_count": len(captions),
    }
    (ep_dir / "post_meta.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    (ep_dir / "episode_meta.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    print(json.dumps(info, indent=2))


if __name__ == "__main__":
    slug_arg = None
    if "--slug" in sys.argv:
        i = sys.argv.index("--slug")
        if i + 1 < len(sys.argv):
            slug_arg = sys.argv[i + 1]
    asyncio.run(build_episode(slug_arg))
