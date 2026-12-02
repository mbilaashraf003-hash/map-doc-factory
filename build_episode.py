import asyncio
import html as html_lib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
import wave
from datetime import datetime
from pathlib import Path

import edge_tts
import numpy as np
from PIL import Image, ImageEnhance

FACTORY_DIR = Path(__file__).resolve().parent
QUEUE_PATH = FACTORY_DIR / "topics_queue.json"
VOICE = "en-US-AndrewMultilingualNeural"
SR = 48000


def esc(s: str) -> str:
    return html_lib.escape(str(s), quote=True)


def ensure_tactical_map(dest_path: Path):
    """Pre-grade satellite map ONCE with PIL so browser Canvas runs at silky 60fps with ZERO ctx.filter lag!"""
    if dest_path.exists() and dest_path.stat().st_size > 100_000:
        return
    src = FACTORY_DIR / "assets" / "map" / "world_sat_vivid.jpg"
    if not src.exists():
        src = FACTORY_DIR / "assets" / "map" / "world_sat_doc.jpg"
    with Image.open(src) as im:
        im = im.convert("RGB")
        im = ImageEnhance.Color(im).enhance(0.36)
        im = ImageEnhance.Contrast(im).enhance(1.22)
        im = ImageEnhance.Brightness(im).enhance(0.64)
        im.save(dest_path, "JPEG", quality=92)


def fetch_topic_photos(queries: list, out_dir: Path, count: int = 6) -> list:
    """Fetch 6 real, unique, dark-cinematic documentary photographs from Openverse."""
    out_dir.mkdir(parents=True, exist_ok=True)
    saved = []
    used_urls = set()
    for idx in range(count):
        q = queries[idx % len(queries)]
        dest = out_dir / f"shot_{idx+1}.jpg"
        if dest.exists() and dest.stat().st_size > 12000:
            saved.append({"slot": idx + 1, "query": q, "src": f"assets/cards/shot_{idx+1}.jpg"})
            continue
        ok = False
        try:
            url = "https://api.openverse.org/v1/images/?" + urllib.parse.urlencode({
                "q": q, "page_size": 14, "aspect_ratio": "wide", "mature": "false",
            })
            req = urllib.request.Request(url, headers={"User-Agent": "MapDocFactory/5.2"})
            data = json.loads(urllib.request.urlopen(req, timeout=15).read().decode("utf-8"))
            for item in data.get("results", []):
                img_url = item.get("url") or item.get("thumbnail")
                if not img_url or img_url in used_urls:
                    continue
                if any(ext in img_url.lower() for ext in (".svg", ".gif", ".tif", ".webp")):
                    continue
                try:
                    ireq = urllib.request.Request(img_url, headers={"User-Agent": "Mozilla/5.0"})
                    raw = urllib.request.urlopen(ireq, timeout=12).read()
                    tmp = out_dir / f"_tmp_{idx}.bin"
                    tmp.write_bytes(raw)
                    with Image.open(tmp) as im:
                        im = im.convert("RGB")
                        w, h = im.size
                        if w < 640 or h < 360 or w < h * 1.05:
                            tmp.unlink(missing_ok=True)
                            continue
                        tr = 16 / 9
                        cr = w / h
                        if cr > tr:
                            nw = int(h * tr)
                            im = im.crop(((w - nw) // 2, 0, (w + nw) // 2, h))
                        else:
                            nh = int(w / tr)
                            im = im.crop((0, (h - nh) // 2, w, (h + nh) // 2))
                        im = im.resize((960, 540), Image.LANCZOS)
                        im = ImageEnhance.Contrast(im).enhance(1.14)
                        im = ImageEnhance.Color(im).enhance(0.86)
                        im.save(dest, "JPEG", quality=90)
                    tmp.unlink(missing_ok=True)
                    used_urls.add(img_url)
                    saved.append({"slot": idx + 1, "query": q, "src": f"assets/cards/shot_{idx+1}.jpg"})
                    ok = True
                    break
                except Exception:
                    continue
        except Exception:
            pass
        if not ok:
            if saved:
                shutil.copyfile(out_dir / f"shot_{saved[0]['slot']}.jpg", dest)
                saved.append({"slot": idx + 1, "query": q, "src": f"assets/cards/shot_{idx+1}.jpg"})
            else:
                Image.new("RGB", (960, 540), (12, 16, 22)).save(dest, "JPEG", quality=85)
                saved.append({"slot": idx + 1, "query": q, "src": f"assets/cards/shot_{idx+1}.jpg"})
    return saved


async def _stream_tts(clean: str, voice_name: str, out_mp3: Path):
    communicate = edge_tts.Communicate(clean, voice_name, rate="+1%", boundary="WordBoundary")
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
    clean = text.replace("—", ", ").replace("–", ", ")
    for voice_name in (VOICE, VOICE, "en-US-ChristopherNeural", "en-US-GuyNeural"):
        try:
            return await asyncio.wait_for(_stream_tts(clean, voice_name, out_mp3), timeout=28.0)
        except Exception:
            await asyncio.sleep(0.5)
            continue
    raise RuntimeError("All Edge TTS voices failed")


def fallback_words(text: str, dur: float):
    toks = text.split()
    weights = [max(2, len(t)) + (4 if t.endswith((".", "?", "!")) else (2 if t.endswith(",") else 0)) for t in toks]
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


def build_editorial_captions(words: list, max_words: int = 5) -> list:
    chunks = []
    cur = []
    for w in words:
        cur.append(w)
        ends = w["text"].endswith((".", "!", "?", ",", ";", ":"))
        if len(cur) >= max_words or (ends and len(cur) >= 3):
            chunks.append({
                "text": " ".join(x["text"] for x in cur),
                "start": round(cur[0]["start"], 3),
                "end": round(max(cur[-1]["end"] + 0.05, cur[0]["start"] + 0.30), 3),
            })
            cur = []
    if cur:
        chunks.append({
            "text": " ".join(x["text"] for x in cur),
            "start": round(cur[0]["start"], 3),
            "end": round(max(cur[-1]["end"] + 0.08, cur[0]["start"] + 0.30), 3),
        })
    for i in range(len(chunks) - 1):
        if chunks[i]["end"] > chunks[i + 1]["start"] - 0.02:
            chunks[i]["end"] = round(chunks[i + 1]["start"] - 0.02, 3)
    return chunks


def load_sfx_pcm(mp3_path: Path) -> np.ndarray:
    raw = subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", str(mp3_path),
        "-f", "f32le", "-acodec", "pcm_f32le", "-ar", str(SR), "-ac", "2", "pipe:1"
    ])
    return np.frombuffer(raw, dtype=np.float32).reshape(-1, 2)


def render_sfx_track(total_dur: float, cues: list, sfx_dir: Path, out_wav: Path):
    n = int(SR * (total_dur + 1.5))
    buf = np.zeros((n, 2), dtype=np.float32)
    file_map = {
        "whoosh": ("sfx_air_soft.mp3", 0.45),
        "boom": ("sfx_boom.mp3", 0.56),
        "shutter": ("sfx_shutter.mp3", 0.30),
        "paper": ("sfx_paper.mp3", 0.46),
        "riser": ("sfx_riser.mp3", 0.36),
        "pop": ("sfx_pop_soft.mp3", 0.26),
    }
    cache = {}
    for kind, (fname, gain) in file_map.items():
        fpath = sfx_dir / fname
        if fpath.exists():
            cache[kind] = (load_sfx_pcm(fpath), gain)
    for kind, t0 in cues:
        if kind not in cache:
            continue
        sig, gain = cache[kind]
        i0 = int(max(0.0, t0) * SR)
        if i0 >= n:
            continue
        i1 = min(n, i0 + len(sig))
        buf[i0:i1] += sig[: i1 - i0] * gain
    buf = np.tanh(buf * 0.95)
    pcm = (np.clip(buf, -0.96, 0.96) * 32767).astype(np.int16)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(pcm.tobytes())


def generate_3stage_routes_html(
    ep: dict,
    total_dur: float,
    scenes_timed: list,
    photo_srcs: list,
    captions: list,
) -> str:
    """
    BUTTER-SMOOTH 60FPS DbTClamSiPW 3-STAGE ENGINE (1080x1920):
    - ZERO ctx.filter lag (pre-graded tactical satellite JPEG!)
    - ZERO CSS blur lag (pure GPU transform + clip-path + opacity!)
    - ZERO random background grid lines or stray beams!
    - STRICT 3-STAGE CHOREOGRAPHY PER SCENE:
        Stage 1 (0% -> 46%): PURE MAP ANIMATION (camera swoop + glowing country + shooting comet — ZERO photos!)
        Stage 2 (46% -> 66%): PHOTO REVEAL (sleek dark-framed photo pops cleanly AFTER map settles!)
        Stage 3 (62% -> 94%): TEXT / STAT ANIMATION (crisp red stat tag wipes in right onto the photo!)
    - 100.0% EXACT SENTENCE-BY-SENTENCE VOICE-TO-VISUAL SYNC!
    """
    a2 = ep["act2"]
    a5 = ep["act5"]
    a6 = ep["act6"]
    a7 = ep["act7"]

    # Build DOM elements for each scene dynamically
    scene_dom = []
    tl_lines = []

    for i, sc in enumerate(scenes_timed):
        st = sc["start"]
        en = sc["end"]
        dur = en - st
        kind = sc["kind"]  # "map_photo", "bbc", "stat_hero", "network", "finale"
        z0 = round(max(2.0, min(6.2, float(sc["zoom"]))), 2)
        z1 = round(min(6.6, z0 * 1.12), 2)

        # Smooth camera move into this scene
        if i == 0:
            tl_lines.append(f'    tl.set(cam, {{ lon: {sc["lon"]}, lat: {sc["lat"]}, zoom: {max(1.98, round(z0 * 0.84, 2))}, tiltX: 16, rotZ: -1.8, activeIdx: 0, fillAlpha: 0, beamProg: 0 }}, 0);')
            tl_lines.append(f'    tl.to(cam, {{ zoom: {z0}, fillAlpha: 1, tiltX: 11, rotZ: -0.4, duration: 0.90, ease: "power3.out" }}, {st:.2f});')
        else:
            tl_lines.append(f'    tl.set(cam, {{ activeIdx: {i}, fillAlpha: 0, beamProg: 0 }}, {st:.2f});')
            tl_lines.append(f'    tl.to(cam, {{ lon: {sc["lon"]}, lat: {sc["lat"]}, zoom: {z0}, fillAlpha: 1, tiltX: {14 if i % 2 == 0 else 10}, rotZ: {-1.4 if i % 2 == 0 else 1.3}, duration: 0.78, ease: "power2.inOut" }}, {round(st + 0.02, 2)});')

        # Stage 1: PURE MAP ANIMATION (comet beam draws cleanly BEFORE any photo appears!)
        if sc.get("from_lon") is not None:
            tl_lines.append(f'    tl.to(cam, {{ beamProg: 1, duration: {round(min(1.5, dur * 0.34), 2)}, ease: "power2.out" }}, {round(st + 0.62, 2)});')
        # Gentle continuous zoom-in drift while holding
        drift_s = round(st + 0.92, 2) if i == 0 else round(st + 0.85, 2)
        tl_lines.append(f'    tl.to(cam, {{ zoom: {z1}, duration: {max(0.5, round(dur - 1.0, 2))}, ease: "none" }}, {drift_s});')

        if kind == "map_photo":
            photo_idx = int(sc.get("photo_idx", 0)) % len(photo_srcs)
            p_src = photo_srcs[photo_idx]
            stat_big = esc(sc.get("stat_big", ""))
            stat_sub = esc(sc.get("stat_sub", ""))
            side_cls = "photo-right" if i % 2 == 0 else "photo-left"
            scene_dom.append(f"""    <div id="sc-card-{i}" class="ev-card {side_cls}">
      <img src="{esc(p_src)}" alt="" />
      <div id="sc-txt-{i}" class="ev-stat-strip">
        <div class="ev-stat-big">{stat_big}</div>
        <div class="ev-stat-sub">{stat_sub}</div>
      </div>
    </div>""")
            # STRICT 3-STAGE TIMING:
            # Stage 1 (0% -> 44%): PURE MAP ONLY (no photo yet!)
            # Stage 2 (44%): Photo pops smoothly!
            # Stage 3 (58%): Text strip wipes cleanly onto the photo!
            p_in = round(st + dur * 0.44, 2)
            t_in = round(st + dur * 0.58, 2)
            p_out = round(en - 0.30, 2)
            tl_lines.append(f'    tl.fromTo("#sc-card-{i}", {{ scale: 0.72, y: 42, rotation: {3.5 if i % 2 == 0 else -3.5}, opacity: 0 }}, {{ scale: 1, y: 0, rotation: {1.2 if i % 2 == 0 else -1.2}, opacity: 1, duration: 0.44, ease: "back.out(1.4)" }}, {p_in});')
            tl_lines.append(f'    tl.fromTo("#sc-txt-{i}", {{ clipPath: "inset(0 100% 0 0)", opacity: 0 }}, {{ clipPath: "inset(0 0% 0 0)", opacity: 1, duration: 0.42, ease: "power3.out" }}, {t_in});')
            tl_lines.append(f'    tl.to("#sc-card-{i}", {{ scale: 0.88, y: -24, opacity: 0, duration: 0.28, ease: "power2.in" }}, {p_out});')

        elif kind == "bbc":
            scene_dom.append(f"""    <div id="bbc-wrap">
      <div id="bbc-sheet">
        <div class="bbc-logo-row"><div class="bbc-sq">B</div><div class="bbc-sq">B</div><div class="bbc-sq">C</div></div>
        <div class="bbc-headline">{esc(ep["tiktok_title"])}</div>
        <div class="bbc-para">Global intelligence briefings warn of a <span class="hl-span">{esc(a2["badge_top"])} — {esc(a2["badge_sub"])}<span id="hl-1" class="hl-bar"></span></span> across international supply networks.</div>
        <div class="bbc-para">Analysts confirm <span class="hl-span">{esc(a2["sub"].lower())}<span id="hl-2" class="hl-bar"></span></span>, leaving major economies exposed.</div>
      </div>
    </div>""")
            tl_lines.append(f'    tl.fromTo("#bbc-wrap", {{ scale: 0.74, y: 70, rotationY: -12, rotationX: 10, opacity: 0 }}, {{ scale: 1.0, y: 0, rotationY: -3, rotationX: 3, opacity: 1, duration: 0.56, ease: "power3.out" }}, {round(st + 0.15, 2)});')
            tl_lines.append(f'    tl.to("#bbc-wrap", {{ scale: 1.12, rotationY: 2, y: -14, duration: {max(0.6, round(dur - 1.05, 2))}, ease: "none" }}, {round(st + 0.74, 2)});')
            tl_lines.append(f'    tl.to("#hl-1", {{ scaleX: 1, duration: 0.78, ease: "power2.out" }}, {round(st + 0.85, 2)});')
            tl_lines.append(f'    tl.to("#hl-2", {{ scaleX: 1, duration: 0.78, ease: "power2.out" }}, {round(st + dur * 0.52, 2)});')
            tl_lines.append(f'    tl.to("#bbc-wrap", {{ scale: 0.86, y: -50, opacity: 0, duration: 0.28, ease: "power2.in" }}, {round(en - 0.30, 2)});')

        elif kind == "stat_hero":
            scene_dom.append(f"""    <div id="billion-banner">
      <div class="b-main">{esc(a5["big_num"])} {esc(a5["big_unit"])}</div>
      <div class="b-sub">{esc(a5["divider"])}</div>
    </div>
    <div id="mini-stats-row">
      <div class="mini-glass"><div class="mg-t">{esc(a5["left_title"])}</div><div class="mg-s">{esc(a5["left_sub"])}</div></div>
      <div class="mini-glass"><div class="mg-t">{esc(a5["right_title"])}</div><div class="mg-s">{esc(a5["right_sub"])}</div></div>
    </div>""")
            tl_lines.append(f'    tl.fromTo("#billion-banner", {{ scale: 1.35, opacity: 0 }}, {{ scale: 1.0, opacity: 1, duration: 0.42, ease: "expo.out" }}, {round(st + 0.20, 2)});')
            tl_lines.append(f'    tl.fromTo("#mini-stats-row", {{ y: 40, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.42, ease: "power3.out" }}, {round(st + dur * 0.42, 2)});')
            tl_lines.append(f'    tl.to("#billion-banner", {{ scale: 0.92, opacity: 0, duration: 0.28 }}, {round(en - 0.30, 2)});')
            tl_lines.append(f'    tl.to("#mini-stats-row", {{ opacity: 0, duration: 0.28 }}, {round(en - 0.30, 2)});')

        elif kind == "network":
            scene_dom.append(f"""    <div id="ratio-box" class="stat-box">
      <div class="stat-num-red">{esc(a6["stat_a"])} {esc(a6["stat_mid"])} {esc(a6["stat_b"])}</div>
      <div class="stat-sub">{esc(a6["desc"])}</div>
    </div>""")
            tl_lines.append(f'    tl.to(cam, {{ beamProg: 1, duration: 1.4, ease: "power2.out" }}, {round(st + 0.55, 2)});')
            tl_lines.append(f'    tl.fromTo("#ratio-box", {{ scale: 0.75, opacity: 0 }}, {{ scale: 1, opacity: 1, duration: 0.42, ease: "back.out(1.5)" }}, {round(st + dur * 0.44, 2)});')
            tl_lines.append(f'    tl.to("#ratio-box", {{ opacity: 0, duration: 0.28 }}, {round(en - 0.30, 2)});')

        elif kind == "finale":
            scene_dom.append(f"""    <div id="finale-box">
      <div class="fin-t">{esc(a7["title"])}</div>
      <div class="fin-s">{esc(a7["sub"])}</div>
    </div>""")
            tl_lines.append(f'    tl.fromTo("#finale-box", {{ scale: 0.86, y: 28, opacity: 0 }}, {{ scale: 1, y: 0, opacity: 1, duration: 0.55, ease: "power2.out" }}, {round(st + 0.22, 2)});')
            tl_lines.append(f'    tl.to("#fade-end", {{ opacity: 1, duration: 1.1, ease: "power2.inOut" }}, {round(total_dur - 1.15, 2)});')

    scene_dom_html = "\n".join(scene_dom)
    tl_js = "\n".join(tl_lines)

    payload_js = json.dumps({
        "dur": round(total_dur, 2),
        "scenes": scenes_timed,
        "a6_countries": a6["countries"],
        "origin": {"name": ep["origin"]["name"], "lon": ep["origin"]["lon"], "lat": ep["origin"]["lat"]},
        "captions": captions,
    }, ensure_ascii=False)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=1080, height=1920, initial-scale=1.0" />
  <title>{esc(ep["title"])}</title>
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@600;700&family=Montserrat:wght@700;800;900&display=swap" rel="stylesheet" />
  <script src="https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js"></script>
  <script src="assets/map/world_countries.js"></script>
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    html, body {{
      width: 1080px;
      height: 1920px;
      overflow: hidden;
      background: #070b0f;
      color: #f8fafc;
      font-family: 'Montserrat', system-ui, sans-serif;
    }}
    #stage {{
      position: relative;
      width: 1080px;
      height: 1920px;
      overflow: hidden;
      background: #070b0f;
      perspective: 1400px;
    }}
    #map-3d-wrap {{
      position: absolute;
      left: -140px;
      top: -160px;
      width: 1360px;
      height: 2240px;
      perspective: 1400px;
      z-index: 2;
    }}
    #map-canvas {{
      width: 1360px;
      height: 2240px;
      display: block;
      transform-origin: 50% 50%;
    }}
    .doc-vignette {{
      position: absolute;
      inset: 0;
      background: radial-gradient(ellipse at 50% 48%, rgba(6,10,14,0.02) 40%, rgba(4,7,11,0.78) 100%);
      z-index: 8;
      pointer-events: none;
    }}

    /* MINIMAL TOP-LEFT CHAPTER TITLE */
    #top-title {{
      position: absolute;
      top: 112px;
      left: 54px;
      right: 54px;
      padding-left: 18px;
      border-left: 5px solid #ff2a4b;
      z-index: 35;
      pointer-events: none;
    }}
    .tt-main {{
      font-size: 36px;
      font-weight: 900;
      letter-spacing: 0.04em;
      text-transform: uppercase;
      color: #ffffff;
      text-shadow: 0 4px 16px rgba(0,0,0,0.95);
    }}
    .tt-sub {{
      font-family: 'Barlow Condensed', sans-serif;
      font-size: 22px;
      font-weight: 700;
      letter-spacing: 0.16em;
      color: #cbd5e1;
      text-transform: uppercase;
      margin-top: 2px;
    }}

    /* STAGE 2 + STAGE 3: SLEEK DARK EVIDENCE PHOTO + ANIMATED STAT STRIP */
    .ev-card {{
      position: absolute;
      top: 300px;
      width: 560px;
      padding: 8px;
      background: rgba(10, 14, 20, 0.92);
      border: 2px solid rgba(255, 255, 255, 0.28);
      box-shadow: 0 28px 70px rgba(0,0,0,0.88), 0 0 34px rgba(255, 42, 75, 0.22);
      z-index: 24;
      opacity: 0;
      pointer-events: none;
    }}
    .photo-right {{ right: 64px; }}
    .photo-left {{ left: 64px; }}
    .ev-card img {{
      width: 100%;
      height: 315px;
      object-fit: cover;
      display: block;
    }}
    .ev-stat-strip {{
      margin-top: 8px;
      padding: 12px 18px;
      background: rgba(8, 10, 14, 0.96);
      border-left: 5px solid #ff2a4b;
      opacity: 0;
    }}
    .ev-stat-big {{
      font-size: 34px;
      font-weight: 900;
      color: #ff2a4b;
      letter-spacing: 0.02em;
      text-transform: uppercase;
      text-shadow: 0 0 20px rgba(255, 42, 75, 0.65);
    }}
    .ev-stat-sub {{
      font-family: 'Barlow Condensed', sans-serif;
      font-size: 21px;
      font-weight: 700;
      letter-spacing: 0.14em;
      color: #e2e8f0;
      text-transform: uppercase;
      margin-top: 2px;
    }}

    /* BBC NEWS SHEET */
    #bbc-wrap {{
      position: absolute;
      top: 290px;
      left: 50%;
      width: 780px;
      margin-left: -390px;
      perspective: 1400px;
      z-index: 30;
      opacity: 0;
      pointer-events: none;
    }}
    #bbc-sheet {{
      width: 100%;
      background: #f5f3ef;
      color: #141416;
      padding: 46px 50px;
      box-shadow: 0 42px 100px rgba(0,0,0,0.88);
      border: 1px solid #d4d0c8;
      display: flex;
      flex-direction: column;
      gap: 22px;
      isolation: isolate;
    }}
    .bbc-logo-row {{ display: flex; justify-content: center; gap: 7px; }}
    .bbc-sq {{
      width: 38px; height: 38px; background: #111111; color: #ffffff;
      font-size: 24px; font-weight: 800; display: flex; align-items: center; justify-content: center;
    }}
    .bbc-headline {{
      font-family: Georgia, serif; font-size: 40px; font-weight: 700; line-height: 1.18;
      color: #111111; border-bottom: 2px solid #d4d0c8; padding-bottom: 18px;
    }}
    .bbc-para {{ font-family: Georgia, serif; font-size: 25px; line-height: 1.54; color: #26262a; }}
    .hl-span {{ position: relative; display: inline-block; font-weight: 700; z-index: 2; }}
    .hl-bar {{
      position: absolute; left: -4px; right: -4px; top: 2px; bottom: 2px;
      background: #fde047; transform-origin: 0% 50%; transform: scaleX(0); z-index: -1;
    }}

    /* HERO STAT BANNER */
    #billion-banner {{
      position: absolute;
      top: 540px;
      left: 50%;
      width: 900px;
      margin-left: -450px;
      padding: 36px 40px;
      background: rgba(8, 10, 14, 0.94);
      border: 2px solid rgba(255, 255, 255, 0.26);
      box-shadow: 0 36px 96px rgba(0,0,0,0.92), 0 0 80px rgba(255, 42, 75, 0.34);
      display: flex; flex-direction: column; align-items: center; gap: 10px;
      z-index: 32; opacity: 0; pointer-events: none;
    }}
    .b-main {{
      font-size: 98px; font-weight: 900; color: #ff2a4b;
      text-shadow: 0 0 42px rgba(255, 42, 75, 0.85); line-height: 1; text-align: center;
    }}
    .b-sub {{
      font-family: 'Barlow Condensed', sans-serif; font-size: 28px; font-weight: 700;
      letter-spacing: 0.20em; color: #f1f5f9; text-transform: uppercase; text-align: center;
    }}
    #mini-stats-row {{
      position: absolute; top: 830px; left: 70px; right: 70px;
      display: grid; grid-template-columns: 1fr 1fr; gap: 20px;
      z-index: 31; opacity: 0; pointer-events: none;
    }}
    .mini-glass {{
      background: rgba(8, 10, 14, 0.92); border: 1.5px solid rgba(255,255,255,0.22);
      padding: 18px 22px; box-shadow: 0 20px 50px rgba(0,0,0,0.85);
    }}
    .mg-t {{ font-family: 'Barlow Condensed', sans-serif; font-size: 26px; font-weight: 700; letter-spacing: 0.12em; color: #ff2a4b; text-transform: uppercase; }}
    .mg-s {{ margin-top: 4px; font-size: 19px; font-weight: 700; color: #e2e8f0; line-height: 1.3; }}

    .stat-box {{
      position: absolute; top: 290px; left: 50%; transform: translateX(-50%);
      padding: 22px 42px; background: rgba(8, 10, 14, 0.94);
      border: 2px solid rgba(255,255,255,0.26);
      box-shadow: 0 24px 62px rgba(0,0,0,0.88), 0 0 48px rgba(255, 42, 75, 0.28);
      display: flex; flex-direction: column; align-items: center; gap: 6px;
      z-index: 28; opacity: 0; pointer-events: none; min-width: 640px;
    }}
    .stat-num-red {{
      font-size: 72px; font-weight: 900; color: #ff2a4b;
      text-shadow: 0 0 28px rgba(255, 42, 75, 0.8); line-height: 1;
    }}
    .stat-sub {{
      font-family: 'Barlow Condensed', sans-serif; font-size: 25px; font-weight: 700;
      letter-spacing: 0.14em; color: #e2e8f0; text-transform: uppercase; text-align: center;
    }}

    #finale-box {{
      position: absolute; top: 640px; left: 70px; right: 70px; text-align: center;
      z-index: 34; opacity: 0; pointer-events: none;
    }}
    .fin-t {{ font-size: 74px; font-weight: 900; color: #ffffff; text-transform: uppercase; letter-spacing: 0.05em; text-shadow: 0 8px 32px rgba(0,0,0,0.95); }}
    .fin-s {{ margin-top: 16px; font-family: 'Barlow Condensed', sans-serif; font-size: 32px; font-weight: 700; letter-spacing: 0.14em; color: #ff2a4b; text-transform: uppercase; }}
    #fade-end {{ position: absolute; inset: 0; background: #040608; opacity: 0; z-index: 60; pointer-events: none; }}

    /* CLEAN GPU-SMOOTH SUBTITLES */
    #sub-wrap {{
      position: absolute; left: 64px; right: 64px; bottom: 340px;
      display: flex; justify-content: center; z-index: 45; pointer-events: none;
    }}
    #sub-pill {{
      background: rgba(7, 11, 15, 0.82); border-left: 4px solid #ff2a4b;
      padding: 13px 26px; font-size: 33px; font-weight: 800; line-height: 1.32;
      color: #f8fafc; text-align: center; box-shadow: 0 14px 34px rgba(0,0,0,0.78);
      opacity: 0;
    }}
    .sub-hi {{ color: #ff2a4b; text-shadow: 0 0 16px rgba(255, 42, 75, 0.7); }}
  </style>
</head>
<body>
  <div id="stage" data-composition-id="main" data-width="1080" data-height="1920" data-start="0" data-duration="{total_dur:.2f}">
    <img id="sat-img" src="assets/map/world_sat_tactical.jpg" alt="" style="position:absolute;width:1px;height:1px;opacity:0;pointer-events:none" />

    <div id="map-3d-wrap">
      <canvas id="map-canvas" width="1360" height="2240"></canvas>
    </div>
    <div class="doc-vignette"></div>

    <div id="top-title">
      <div class="tt-main">{esc(ep["title"])}</div>
      <div class="tt-sub">{esc(ep["subtitle"])}</div>
    </div>

{scene_dom_html}
    <div id="fade-end"></div>
    <div id="sub-wrap"><div id="sub-pill"></div></div>

    <div class="track" data-track-id="audio-track">
      <audio id="main-audio" class="clip" data-start="0" data-duration="{total_dur:.2f}" src="assets/audio/final_mix.wav"></audio>
    </div>
  </div>

  <script>
    const D = {payload_js};
    const COUNTRIES = window.__COUNTRIES || {{}};
    const canvas = document.getElementById("map-canvas");
    const ctx = canvas.getContext("2d");
    const satImg = document.getElementById("sat-img");
    const subPill = document.getElementById("sub-pill");

    const cam = {{
      lon: {scenes_timed[0]["lon"]},
      lat: {scenes_timed[0]["lat"]},
      zoom: {max(2.0, scenes_timed[0]["zoom"])},
      tiltX: 14,
      rotZ: -1.4,
      activeIdx: 0,
      fillAlpha: 0,
      beamProg: 0,
      curTime: 0,
    }};

    function project(lon, lat) {{
      const z = Math.max(1.94, cam.zoom);
      const scaleX = (2400 * z) / 360;
      const scaleY = (1200 * z) / 180;
      const maxLat = Math.max(0, 90 - (1120 / scaleY));
      const effLat = Math.max(-maxLat, Math.min(maxLat, cam.lat));
      return [
        680 + (lon - cam.lon) * scaleX,
        1120 - (lat - effLat) * scaleY,
      ];
    }}

    function drawCountryGlow(name, fillRgba, strokeRgba, alpha) {{
      if (alpha <= 0.01 || !name) return;
      const polys = COUNTRIES[name];
      if (!polys || !polys.length) return;
      ctx.save();
      ctx.globalAlpha = Math.min(1, alpha);
      ctx.beginPath();
      for (const poly of polys) {{
        for (const ring of poly) {{
          for (let i = 0; i < ring.length; i++) {{
            const [x, y] = project(ring[i][0], ring[i][1]);
            if (i === 0) ctx.moveTo(x, y);
            else ctx.lineTo(x, y);
          }}
          ctx.closePath();
        }}
      }}
      ctx.fillStyle = fillRgba;
      ctx.fill();
      ctx.lineWidth = 3.0;
      ctx.strokeStyle = strokeRgba;
      ctx.setLineDash([12, 9]);
      ctx.lineDashOffset = -cam.curTime * 30;
      ctx.stroke();
      ctx.restore();
    }}

    function drawMapPill(lon, lat, label, alpha) {{
      if (alpha <= 0.01 || !label) return;
      const [x, y] = project(lon, lat);
      if (x < 180 || x > 1180 || y < 320 || y > 1680) return;
      ctx.save();
      ctx.globalAlpha = Math.min(1, alpha);
      ctx.font = "800 22px 'Montserrat', sans-serif";
      const tw = ctx.measureText(label.toUpperCase()).width;
      const pw = tw + 26;
      const ph = 38;
      ctx.fillStyle = "#ffffff";
      ctx.fillRect(x - pw / 2, y - ph / 2, pw, ph);
      ctx.fillStyle = "#0f172a";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(label.toUpperCase(), x, y + 1);
      ctx.restore();
    }}

    function drawCometBeam(lon1, lat1, lon2, lat2, prog, color) {{
      if (prog <= 0.01) return;
      const p1 = project(lon1, lat1);
      const p2 = project(lon2, lat2);
      const mx = (p1[0] + p2[0]) * 0.5;
      const my = (p1[1] + p2[1]) * 0.5;
      const dist = Math.hypot(p2[0] - p1[0], p2[1] - p1[1]);
      const cy = my - Math.min(240, dist * 0.25);

      const steps = 48;
      const endIdx = Math.max(1, Math.floor(steps * Math.min(1, prog)));
      ctx.save();
      ctx.beginPath();
      for (let i = 0; i <= endIdx; i++) {{
        const t = i / steps;
        const it = 1 - t;
        const x = it * it * p1[0] + 2 * it * t * mx + t * t * p2[0];
        const y = it * it * p1[1] + 2 * it * t * cy + t * t * p2[1];
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }}
      ctx.strokeStyle = color || "#ff2a4b";
      ctx.lineWidth = 5.0;
      ctx.lineCap = "round";
      ctx.stroke();

      const ht = endIdx / steps;
      const iht = 1 - ht;
      const hx = iht * iht * p1[0] + 2 * iht * ht * mx + ht * ht * p2[0];
      const hy = iht * iht * p1[1] + 2 * iht * ht * cy + ht * ht * p2[1];
      ctx.beginPath();
      ctx.arc(hx, hy, 9, 0, Math.PI * 2);
      ctx.fillStyle = "#ffffff";
      ctx.fill();
      ctx.restore();
    }}

    function drawRadarHotspot(lon, lat, alpha) {{
      if (alpha <= 0.01) return;
      const [x, y] = project(lon, lat);
      const pulse = (cam.curTime * 0.8 + Math.abs(lon) * 0.02) % 1;
      ctx.save();
      ctx.globalAlpha = Math.min(1, alpha);
      ctx.beginPath();
      ctx.arc(x, y, 10 + pulse * 44, 0, Math.PI * 2);
      ctx.strokeStyle = `rgba(255, 42, 75, ${{(1 - pulse) * 0.9}})`;
      ctx.lineWidth = 3;
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(x, y, 7, 0, Math.PI * 2);
      ctx.fillStyle = "#ff2a4b";
      ctx.fill();
      ctx.restore();
    }}

    const COLOR_MAP = {{
      red: ["rgba(225, 29, 72, 0.56)", "rgba(255, 255, 255, 0.94)", "#ff2a4b"],
      green: ["rgba(16, 185, 129, 0.52)", "rgba(255, 255, 255, 0.92)", "#10b981"],
      purple: ["rgba(124, 58, 237, 0.56)", "rgba(255, 255, 255, 0.94)", "#a78bfa"],
    }};

    function drawMap() {{
      canvas.style.transform = `rotateX(${{cam.tiltX.toFixed(2)}}deg) rotateZ(${{cam.rotZ.toFixed(2)}}deg) scale(1.07)`;

      ctx.fillStyle = "#060b10";
      ctx.fillRect(0, 0, 1360, 2240);

      // SILKY 60FPS: Pre-graded dark tactical satellite image (ZERO ctx.filter lag!)
      const tlP = project(-180, 90);
      const brP = project(180, -90);
      const mw = brP[0] - tlP[0];
      const mh = brP[1] - tlP[1];
      if (satImg && satImg.complete && satImg.naturalWidth > 0) {{
        for (const shift of [-mw, 0, mw]) {{
          ctx.drawImage(satImg, tlP[0] + shift, tlP[1], mw, mh);
        }}
      }}

      const sc = D.scenes[Math.round(cam.activeIdx)];
      if (!sc) return;

      if (sc.kind === "map_photo") {{
        const [fc, scCol, beamCol] = COLOR_MAP[sc.color || "red"];
        if (sc.from_country) {{
          drawCountryGlow(sc.from_country, "rgba(255,255,255,0.14)", "rgba(255,255,255,0.65)", 0.75);
        }}
        if (sc.from_lon !== null && sc.from_lon !== undefined) {{
          drawCometBeam(sc.from_lon, sc.from_lat, sc.lon, sc.lat, cam.beamProg, beamCol);
        }}
        drawCountryGlow(sc.country, fc, scCol, cam.fillAlpha);
        drawRadarHotspot(sc.lon, sc.lat, cam.fillAlpha);
        drawMapPill(sc.lon, sc.lat + 2.4, sc.label, cam.fillAlpha);
      }} else if (sc.kind === "network" || sc.kind === "finale") {{
        const cols = [COLOR_MAP.red, COLOR_MAP.green, COLOR_MAP.purple];
        for (let i = 0; i < D.a6_countries.length; i++) {{
          const c = D.a6_countries[i];
          const [fc, scCol] = cols[i % cols.length];
          drawCountryGlow(c.name, fc, scCol, cam.fillAlpha);
          if (c.name !== D.origin.name && sc.kind === "network") {{
            drawCometBeam(D.origin.lon, D.origin.lat, c.lon, c.lat, cam.beamProg, "#ff2a4b");
          }}
          drawRadarHotspot(c.lon, c.lat, cam.fillAlpha);
          drawMapPill(c.lon, c.lat + 2.4, c.label, cam.fillAlpha);
        }}
      }} else if (sc.kind === "stat_hero") {{
        for (const c of D.a6_countries) {{
          drawRadarHotspot(c.lon, c.lat, 0.85);
        }}
      }}
      // Note: For "bbc" scene, map stays 100% CLEAN (zero stray lines moving behind the article!)
    }}

    const HI_RE = /\\b(Taiwan|Taiwanese|United States|Netherlands|Dutch|Japan|China|chokepoint|trillion|billion|million|nine|ten|ninety|percent|zero|blockade|flashpoint|oil|gold|cobalt|lithium|cables|strait|canal)\\b/gi;
    let lastSubKey = "";
    function renderSub(t) {{
      let active = null;
      for (const c of D.captions) {{
        if (t >= c.start - 0.02 && t <= c.end + 0.04) {{
          active = c;
          break;
        }}
      }}
      if (!active) {{
        if (lastSubKey !== "") {{
          lastSubKey = "";
          subPill.style.opacity = "0";
        }}
        return;
      }}
      const prog = Math.min(1, Math.max(0, (t - active.start) / 0.18));
      const ease = 1 - Math.pow(1 - prog, 3);
      subPill.style.opacity = ease.toFixed(3);
      subPill.style.transform = `translateY(${{((1 - ease) * 14).toFixed(1)}}px)`;
      if (active.text !== lastSubKey) {{
        lastSubKey = active.text;
        subPill.innerHTML = active.text.replace(HI_RE, '<span class="sub-hi">$1</span>');
      }}
    }}

    const tl = gsap.timeline({{
      paused: true,
      onUpdate: () => {{
        drawMap();
        renderSub(tl.time());
      }},
    }});
    tl.to(cam, {{ curTime: D.dur, duration: D.dur, ease: "none" }}, 0);
{tl_js}
    tl.set({{}}, {{}}, D.dur);

    window.__timelines = window.__timelines || {{}};
    window.__timelines["main"] = tl;
    window.addEventListener("hf-seek", (e) => {{
      const t = (e.detail && typeof e.detail.time === "number") ? e.detail.time : tl.time();
      tl.time(t);
      drawMap();
      renderSub(t);
    }});
    drawMap();
    renderSub(0);
  </script>
</body>
</html>
"""


def build_default_scenes(ep: dict) -> list:
    """Auto-build 10 synced 3-stage scenes for any episode if custom `scenes` not provided."""
    if "scenes" in ep and ep["scenes"]:
        return ep["scenes"]
    orig = ep["origin"]
    dest = ep["dest"]
    a2 = ep["act2"]
    a3 = ep["act3"]
    a4 = ep["act4"]
    a5 = ep["act5"]
    a6 = ep["act6"]
    a7 = ep["act7"]
    hubs = a4["hubs"]
    return [
        {"kind": "map_photo", "country": orig["name"], "label": orig["label"], "lon": orig["lon"], "lat": orig["lat"], "zoom": orig["zoom"], "color": "red", "photo_idx": 0, "stat_big": orig["card_title"], "stat_sub": orig["card_sub"], "text": f"{ep['title']}. {ep['subtitle']}"},
        {"kind": "map_photo", "country": dest["name"], "label": dest["label"], "lon": dest["lon"], "lat": dest["lat"], "zoom": dest["zoom"], "from_country": orig["name"], "from_lon": orig["lon"], "from_lat": orig["lat"], "color": "green", "photo_idx": 1, "stat_big": dest["card_title"], "stat_sub": dest["card_sub"], "text": f"From {orig['label']}, the supply chain connects directly to {dest['label']}."},
        {"kind": "bbc", "country": "", "label": "", "lon": orig["lon"], "lat": orig["lat"], "zoom": 2.4, "text": f"Global reports warn of a {a2['badge_top'].lower()} — {a2['sub'].lower()}."},
        {"kind": "map_photo", "country": hubs[0]["name"], "label": hubs[0]["label"], "lon": hubs[0]["lon"], "lat": hubs[0]["lat"], "zoom": hubs[0]["zoom"], "color": "green", "photo_idx": 2, "stat_big": hubs[0]["label"], "stat_sub": a4["stamp1"], "text": f"The route begins in {hubs[0]['label']}: {a4['stamp1'].lower()}."},
        {"kind": "map_photo", "country": hubs[1]["name"], "label": hubs[1]["label"], "lon": hubs[1]["lon"], "lat": hubs[1]["lat"], "zoom": hubs[1]["zoom"], "from_country": hubs[0]["name"], "from_lon": hubs[0]["lon"], "from_lat": hubs[0]["lat"], "color": "purple", "photo_idx": 3, "stat_big": hubs[1]["label"], "stat_sub": a4["stamp2"], "text": f"Next it moves through {hubs[1]['label']}: {a4['stamp2'].lower()}."},
        {"kind": "map_photo", "country": hubs[2]["name"], "label": hubs[2]["label"], "lon": hubs[2]["lon"], "lat": hubs[2]["lat"], "zoom": hubs[2]["zoom"], "from_country": hubs[1]["name"], "from_lon": hubs[1]["lon"], "from_lat": hubs[1]["lat"], "color": "red", "photo_idx": 4, "stat_big": hubs[2]["label"], "stat_sub": a4["stamp3"], "text": f"Everything converges in {hubs[2]['label']}: {a4['stamp3'].lower()}."},
        {"kind": "stat_hero", "country": "", "label": "", "lon": a6["cam"]["lon"], "lat": a6["cam"]["lat"], "zoom": 2.1, "text": f"The stakes reach {a5['big_num']} {a5['big_unit']} {a5['divider'].lower()}."},
        {"kind": "network", "country": "", "label": "", "lon": a6["cam"]["lon"], "lat": a6["cam"]["lat"], "zoom": a6["cam"]["zoom"], "text": f"{a6['stat_a']} {a6['stat_mid'].lower()} {a6['stat_b']} {a6['desc'].lower()}."},
        {"kind": "finale", "country": "", "label": "", "lon": a6["cam"]["lon"], "lat": a6["cam"]["lat"], "zoom": 2.0, "text": f"{a7['title']}. {a7['sub']}"},
    ]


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
    scenes = build_default_scenes(ep)
    ep_dir = FACTORY_DIR / "episodes" / slug
    assets_dir = ep_dir / "assets"
    audio_dir = assets_dir / "audio"
    map_dir = assets_dir / "map"
    cards_dir = assets_dir / "cards"
    out_dir = ep_dir / "out"
    for d in (audio_dir, map_dir, cards_dir, out_dir):
        d.mkdir(parents=True, exist_ok=True)

    # Pre-grade tactical satellite map ONCE for silky 60fps preview & render!
    ensure_tactical_map(map_dir / "world_sat_tactical.jpg")
    shutil.copyfile(FACTORY_DIR / "assets" / "map" / "world_countries.js", map_dir / "world_countries.js")

    photo_records = fetch_topic_photos(ep.get("photo_queries", [ep["title"]]), cards_dir, count=6)
    photo_srcs = [r["src"] for r in photo_records]

    # Synthesize EACH scene's own exact spoken sentence -> 100.0% EXACT VOICE-TO-VISUAL SYNC!
    cursor = 0.25
    scenes_timed = []
    captions = []
    seg_wavs = []
    sfx_cues = []
    pause_gap = 0.22

    for idx, sc in enumerate(scenes):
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
        captions.extend(build_editorial_captions(shifted, max_words=5))

        st = round(cursor, 2)
        en = round(cursor + dur + pause_gap, 2)
        sc_copy = dict(sc)
        sc_copy["start"] = st
        sc_copy["end"] = en
        scenes_timed.append(sc_copy)

        # Clean DbTClamSiPW SFX synced to the 3 stages!
        k = sc["kind"]
        if k == "map_photo":
            sfx_cues.append(("whoosh", st))
            sfx_cues.append(("shutter", st + (en - st) * 0.44))
            sfx_cues.append(("pop", st + (en - st) * 0.58))
        elif k == "bbc":
            sfx_cues.append(("paper", st + 0.14))
            sfx_cues.append(("pop", st + 0.85))
        elif k == "stat_hero":
            sfx_cues.append(("riser", max(0.0, st - 1.1)))
            sfx_cues.append(("boom", st + 0.18))
        elif k == "network":
            sfx_cues.append(("whoosh", st))
            sfx_cues.append(("boom", st + (en - st) * 0.44))
        elif k == "finale":
            sfx_cues.append(("whoosh", st + 0.08))

        cursor = en

    total_dur = max(60.0, round(cursor + 1.2, 2))

    voice_raw = audio_dir / "voice_raw.wav"
    n_tot = int((total_dur + 1.0) * SR)
    vbuf = np.zeros((n_tot, 2), dtype=np.float32)
    for st, wav_p, _ in seg_wavs:
        pcm = load_sfx_pcm(wav_p)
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
    render_sfx_track(total_dur, sfx_cues, FACTORY_DIR / "assets" / "sfx", sfx_wav)

    bgm_src = FACTORY_DIR / "assets" / "sfx" / "bg_score_loop.mp3"
    final_mix = audio_dir / "final_mix.wav"
    fade_out_s = max(0.5, total_dur - 1.4)
    filter_complex = (
        f"[0:a]loudnorm=I=-14:TP=-1.5:LRA=8,volume=1.08[v];"
        f"[1:a]aloop=loop=-1:size=2000000,atrim=0:{total_dur:.2f},equalizer=f=2400:t=q:w=1.4:g=-4,"
        f"volume=0.32,afade=t=in:st=0:d=0.7,afade=t=out:st={fade_out_s:.2f}:d=1.3[m];"
        f"[2:a]atrim=0:{total_dur:.2f},volume=0.80[s];"
        f"[v][m][s]amix=inputs=3:duration=longest:dropout_transition=0:normalize=0,alimiter=limit=0.95[out]"
    )
    subprocess.run([
        "ffmpeg", "-y", "-v", "error",
        "-i", str(voice_raw), "-i", str(bgm_src), "-i", str(sfx_wav),
        "-filter_complex", filter_complex,
        "-map", "[out]", "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le",
        str(final_mix),
    ], check=True)

    html_out = generate_3stage_routes_html(ep, total_dur, scenes_timed, photo_srcs, captions)
    (ep_dir / "index.html").write_text(html_out, encoding="utf-8")

    hf_json = {
        "name": slug,
        "entry": "index.html",
        "width": 1080,
        "height": 1920,
        "fps": 30,
        "duration": total_dur,
    }
    (ep_dir / "hyperframes.json").write_text(json.dumps(hf_json, indent=2), encoding="utf-8")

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
        "photos_count": len(photo_srcs),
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
