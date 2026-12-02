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
ISO2_PATH = FACTORY_DIR / "assets" / "map" / "country_iso2.json"
VOICE = "en-US-AndrewMultilingualNeural"
SR = 48000


def esc(s: str) -> str:
    return html_lib.escape(str(s), quote=True)


def fetch_topic_photos(queries: list, out_dir: Path, count: int = 6) -> list:
    """Fetch 6 real, unique, crisp documentary photographs from Openverse (zero reuse across topics)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    saved = []
    used_urls = set()

    for idx in range(count):
        q = queries[idx % len(queries)]
        dest = out_dir / f"shot_{idx+1}.jpg"
        if dest.exists() and dest.stat().st_size > 12000:
            saved.append({"slot": idx + 1, "query": q, "src": f"assets/photos/shot_{idx+1}.jpg"})
            continue
        ok = False
        try:
            url = "https://api.openverse.org/v1/images/?" + urllib.parse.urlencode({
                "q": q,
                "page_size": 14,
                "aspect_ratio": "wide",
                "mature": "false",
            })
            req = urllib.request.Request(url, headers={"User-Agent": "MapDocFactory/3.5"})
            data = json.loads(urllib.request.urlopen(req, timeout=15).read().decode("utf-8"))
            for item in data.get("results", []):
                img_url = item.get("url") or item.get("thumbnail")
                if not img_url or img_url in used_urls:
                    continue
                if any(ext in img_url.lower() for ext in (".svg", ".gif", ".tif", ".webp")):
                    continue
                try:
                    ireq = urllib.request.Request(img_url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
                    raw = urllib.request.urlopen(ireq, timeout=12).read()
                    tmp = out_dir / f"_tmp_{idx}.bin"
                    tmp.write_bytes(raw)
                    with Image.open(tmp) as im:
                        im = im.convert("RGB")
                        w, h = im.size
                        if w < 640 or h < 360 or w < h * 1.05:
                            tmp.unlink(missing_ok=True)
                            continue
                        target_ratio = 16 / 9
                        cur_ratio = w / h
                        if cur_ratio > target_ratio:
                            nw = int(h * target_ratio)
                            left = (w - nw) // 2
                            im = im.crop((left, 0, left + nw, h))
                        else:
                            nh = int(w / target_ratio)
                            top = (h - nh) // 2
                            im = im.crop((0, top, w, top + nh))
                        im = im.resize((960, 540), Image.LANCZOS)
                        # Bright, vivid editorial polish matching crisp Esri satellite!
                        im = ImageEnhance.Contrast(im).enhance(1.10)
                        im = ImageEnhance.Color(im).enhance(1.10)
                        im = ImageEnhance.Sharpness(im).enhance(1.15)
                        im.save(dest, "JPEG", quality=90)
                    tmp.unlink(missing_ok=True)
                    used_urls.add(img_url)
                    saved.append({"slot": idx + 1, "query": q, "src": f"assets/photos/shot_{idx+1}.jpg"})
                    ok = True
                    break
                except Exception:
                    continue
        except Exception:
            pass
        if not ok:
            if saved:
                shutil.copyfile(out_dir / f"shot_{saved[0]['slot']}.jpg", dest)
                saved.append({"slot": idx + 1, "query": q, "src": f"assets/photos/shot_{idx+1}.jpg"})
            else:
                # Generate clean dark-blue fallback only if network completely blocked
                im = Image.new("RGB", (960, 540), (14, 30, 52))
                im.save(dest, "JPEG", quality=85)
                saved.append({"slot": idx + 1, "query": q, "src": f"assets/photos/shot_{idx+1}.jpg"})
    return saved


def fetch_country_flags(country_names: list, flags_dir: Path) -> dict:
    """Download crisp HD national flags (640px PNG) from flagcdn.com for every featured country."""
    flags_dir.mkdir(parents=True, exist_ok=True)
    iso_map = json.loads(ISO2_PATH.read_text(encoding="utf-8"))
    result = {}
    for cname in sorted(set(country_names)):
        iso = iso_map.get(cname)
        if not iso:
            continue
        dest = flags_dir / f"{iso}.png"
        if not dest.exists() or dest.stat().st_size < 200:
            url = f"https://flagcdn.com/w640/{iso}.png"
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                raw = urllib.request.urlopen(req, timeout=15).read()
                if len(raw) > 200:
                    dest.write_bytes(raw)
            except Exception:
                continue
        if dest.exists() and dest.stat().st_size > 200:
            result[cname] = f"assets/flags/{iso}.png"
    return result


def fetch_esri_tiles_doc(stops: list, tiles_dir: Path) -> dict:
    """Fetch pixel-exact Esri World Imagery HD satellite tiles via f=json so extent aligns 100% with GeoJSON."""
    tiles_dir.mkdir(parents=True, exist_ok=True)
    result = {}
    for key, lon, lat, zoom in stops:
        z = max(1.4, min(float(zoom), 9.5))
        # Compute viewport lon/lat span on 1360x2240 canvas (with comfortable 1.35x pan buffer)
        half_lon = (1360.0 / (2400.0 * z)) * 180.0 * 1.35
        half_lat = (2240.0 / (1200.0 * z)) * 90.0 * 1.35
        min_lon = max(-179.5, round(lon - half_lon, 4))
        max_lon = min(179.5, round(lon + half_lon, 4))
        min_lat = max(-82.0, round(lat - half_lat, 4))
        max_lat = min(82.0, round(lat + half_lat, 4))
        dest = tiles_dir / f"tile_{key}.jpg"
        meta_path = tiles_dir / f"tile_{key}.json"
        if dest.exists() and meta_path.exists() and dest.stat().st_size > 8000:
            result[key] = json.loads(meta_path.read_text(encoding="utf-8"))
            continue
        url = (
            "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?"
            + urllib.parse.urlencode({
                "bbox": f"{min_lon},{min_lat},{max_lon},{max_lat}",
                "bboxSR": "4326",
                "imageSR": "4326",
                "size": "1024,1536",
                "format": "jpg",
                "f": "json",
            })
        )
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            meta = json.loads(urllib.request.urlopen(req, timeout=20).read().decode("utf-8"))
            href = meta.get("href")
            ext = meta.get("extent")
            if not href or not ext:
                continue
            img_raw = urllib.request.urlopen(
                urllib.request.Request(href, headers={"User-Agent": "Mozilla/5.0"}), timeout=25
            ).read()
            if len(img_raw) > 8000:
                dest.write_bytes(img_raw)
                info = {
                    "src": f"assets/tiles/tile_{key}.jpg",
                    "minLon": float(ext["xmin"]),
                    "maxLon": float(ext["xmax"]),
                    "minLat": float(ext["ymin"]),
                    "maxLat": float(ext["ymax"]),
                }
                meta_path.write_text(json.dumps(info), encoding="utf-8")
                result[key] = info
        except Exception:
            continue
    return result


async def _stream_edge_tts(clean: str, voice_name: str, out_mp3: Path):
    communicate = edge_tts.Communicate(clean, voice_name, rate="+4%", boundary="WordBoundary")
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
            return await asyncio.wait_for(_stream_edge_tts(clean, voice_name, out_mp3), timeout=28.0)
        except Exception:
            await asyncio.sleep(0.6)
            continue
    raise RuntimeError("All Edge TTS voices failed for segment")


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


def split_into_7_acts(ep: dict) -> list:
    if "acts_narration" in ep and len(ep["acts_narration"]) == 7:
        return ep["acts_narration"]
    sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", ep["narration"].strip()) if s.strip()]
    if len(sents) < 7:
        words = ep["narration"].split()
        step = max(1, len(words) // 7)
        return [" ".join(words[i * step:(i + 1) * step if i < 6 else len(words)]) for i in range(7)]
    groups = [[] for _ in range(7)]
    for i, s in enumerate(sents):
        groups[min(6, int(i * 7 / len(sents)))].append(s)
    return [" ".join(g) for g in groups]


def build_karaoke_lines(words: list, max_words: int = 4) -> list:
    """Group words into crisp 3-4 word karaoke caption lines per act (zero bleed across acts)."""
    lines = []
    cur = []
    for w in words:
        cur.append(w)
        ends = w["text"].endswith((".", "!", "?", ",", ";", ":"))
        if len(cur) >= max_words or (ends and len(cur) >= 2):
            lines.append({
                "start": round(cur[0]["start"], 3),
                "end": round(max(cur[-1]["end"] + 0.08, cur[0]["start"] + 0.35), 3),
                "words": [{"t": x["text"], "s": round(x["start"], 3), "e": round(x["end"], 3)} for x in cur],
            })
            cur = []
    if cur:
        lines.append({
            "start": round(cur[0]["start"], 3),
            "end": round(max(cur[-1]["end"] + 0.12, cur[0]["start"] + 0.35), 3),
            "words": [{"t": x["text"], "s": round(x["start"], 3), "e": round(x["end"], 3)} for x in cur],
        })
    for i in range(len(lines) - 1):
        if lines[i]["end"] > lines[i + 1]["start"]:
            lines[i]["end"] = lines[i + 1]["start"]
    return lines


def load_sfx_pcm(mp3_path: Path) -> np.ndarray:
    raw = subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", str(mp3_path),
        "-f", "f32le", "-acodec", "pcm_f32le", "-ar", str(SR), "-ac", "2", "pipe:1"
    ])
    return np.frombuffer(raw, dtype=np.float32).reshape(-1, 2)


def render_sfx_track(total_dur: float, cues: list, sfx_dir: Path, out_wav: Path):
    """Place crisp studio ElevenLabs SFX clips at exact camera/reveal/stat animation beats."""
    n_total = int((total_dur + 1.5) * SR)
    buf = np.zeros((n_total, 2), dtype=np.float32)
    cache = {}
    for t_sec, fname, gain in cues:
        p = sfx_dir / fname
        if not p.exists():
            continue
        if fname not in cache:
            cache[fname] = load_sfx_pcm(p)
        clip = cache[fname]
        s_idx = int(max(0.0, t_sec) * SR)
        e_idx = min(n_total, s_idx + len(clip))
        if e_idx > s_idx:
            buf[s_idx:e_idx] += clip[:e_idx - s_idx] * float(gain)
    buf = np.tanh(buf * 0.96)
    pcm16 = (np.clip(buf, -0.98, 0.98) * 32767.0).astype(np.int16)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(pcm16.tobytes())


def clamp_zoom(z: float, lo: float = 1.92, hi: float = 7.2) -> float:
    return round(max(lo, min(hi, float(z))), 2)


def generate_doc_v35_html(
    ep: dict,
    total_dur: float,
    act_windows: list,
    flag_paths: dict,
    tile_info: dict,
    photo_srcs: list,
    karaoke_lines: list,
) -> str:
    """V3.5 Viral Investigative Documentary HTML: Esri HD Tiles + Real Clipped National Flags + Animated Routes + Fresh Photo Popups + Yellow Karaoke."""

    t0, e0 = act_windows[0]
    t1, e1 = act_windows[1]
    t2, e2 = act_windows[2]
    t3, e3 = act_windows[3]
    t4, e4 = act_windows[4]
    t5, e5 = act_windows[5]
    t6, e6 = act_windows[6]

    # Split Act 3 (3 hubs) into 3 crisp sub-beats!
    h_dur = (e3 - t3) / 3.0
    h0_s = round(t3, 2)
    h1_s = round(t3 + h_dur, 2)
    h2_s = round(t3 + h_dur * 2.0, 2)

    orig = ep["origin"]
    dest = ep["dest"]
    a2 = ep["act2"]
    a3 = ep["act3"]
    a4 = ep["act4"]
    a5 = ep["act5"]
    a6 = ep["act6"]
    a7 = ep["act7"]
    hubs = a4["hubs"]

    # Smart zoom clamping so Esri HD tiles & flags fill 100% of 1080x1920 with ZERO black bars!
    z_orig = clamp_zoom(orig["zoom"], 2.2, 6.2)
    z_orig_tight = clamp_zoom(z_orig * 1.28, 2.8, 7.2)
    z_a3 = clamp_zoom(a3["cam"]["zoom"], 1.95, 3.8)
    z_h0 = clamp_zoom(hubs[0]["zoom"], 3.2, 6.8)
    z_h1 = clamp_zoom(hubs[1]["zoom"], 3.2, 6.8)
    z_h2 = clamp_zoom(hubs[2]["zoom"], 3.2, 6.8)
    z_a6 = clamp_zoom(a6["cam"]["zoom"], 1.95, 3.6)

    # Hidden preloaded flag & Esri tile <img> tags so HyperFrames waits for 100% decode before frame 0!
    flag_imgs_html = "\n".join(
        f'      <img id="flag-{idx}" data-country="{esc(cn)}" src="{esc(path)}" alt="" style="position:absolute;width:1px;height:1px;opacity:0;pointer-events:none" />'
        for idx, (cn, path) in enumerate(sorted(flag_paths.items()))
    )
    tile_imgs_html = "\n".join(
        f'      <img id="tile-{esc(key)}" data-tile-key="{esc(key)}" src="{esc(info["src"])}" alt="" style="position:absolute;width:1px;height:1px;opacity:0;pointer-events:none" />'
        for key, info in sorted(tile_info.items())
    )

    payload_js = json.dumps({
        "dur": round(total_dur, 2),
        "origin": {"name": orig["name"], "label": orig["label"], "lon": orig["lon"], "lat": orig["lat"]},
        "dest": {"name": dest["name"], "label": dest["label"], "lon": dest["lon"], "lat": dest["lat"]},
        "a3_a": a3["country_a"],
        "a3_b": a3["country_b"],
        "hubs": [{"name": h["name"], "label": h["label"].upper(), "lon": h["lon"], "lat": h["lat"]} for h in hubs],
        "a6_countries": a6["countries"],
        "tiles": tile_info,
        "lines": karaoke_lines,
        "t": {
            "t0": round(t0, 2), "e0": round(e0, 2),
            "t1": round(t1, 2), "e1": round(e1, 2),
            "t2": round(t2, 2), "e2": round(e2, 2),
            "h0": h0_s, "h1": h1_s, "h2": h2_s, "e3": round(e3, 2),
            "t4": round(t4, 2), "e4": round(e4, 2),
            "t5": round(t5, 2), "e5": round(e5, 2),
            "t6": round(t6, 2), "e6": round(e6, 2),
        },
    }, ensure_ascii=False)

    # Helper to format short crisp photo URLs
    p1 = photo_srcs[0] if len(photo_srcs) > 0 else "assets/photos/shot_1.jpg"
    p2 = photo_srcs[1] if len(photo_srcs) > 1 else p1
    p3 = photo_srcs[2] if len(photo_srcs) > 2 else p1
    p4 = photo_srcs[3] if len(photo_srcs) > 3 else p1
    p5 = photo_srcs[4] if len(photo_srcs) > 4 else p1
    p6 = photo_srcs[5] if len(photo_srcs) > 5 else p1

    row0_l = esc(a3["rows"][0]["left"]) if len(a3.get("rows", [])) > 0 else ""
    row0_r = esc(a3["rows"][0]["right"]) if len(a3.get("rows", [])) > 0 else ""
    row1_l = esc(a3["rows"][1]["left"]) if len(a3.get("rows", [])) > 1 else ""
    row1_r = esc(a3["rows"][1]["right"]) if len(a3.get("rows", [])) > 1 else ""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=1080, height=1920, initial-scale=1.0" />
  <title>{esc(ep["title"])}</title>
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=Anton&family=Montserrat:wght@700;800;900&family=Oswald:wght@600;700&display=swap" rel="stylesheet" />
  <script src="https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js"></script>
  <script src="assets/map/world_countries.js"></script>
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    html, body {{
      width: 1080px;
      height: 1920px;
      overflow: hidden;
      background: #0d2a48;
      font-family: 'Montserrat', sans-serif;
      color: #ffffff;
    }}
    #stage {{
      position: relative;
      width: 1080px;
      height: 1920px;
      overflow: hidden;
      background: #0d2a48;
    }}
    #map-canvas {{
      position: absolute;
      left: -140px;
      top: -160px;
      width: 1360px;
      height: 2240px;
      display: block;
    }}
    #vignette {{
      position: absolute;
      inset: 0;
      pointer-events: none;
      background:
        linear-gradient(180deg, rgba(6,16,30,0.48) 0%, rgba(6,16,30,0.04) 22%, rgba(6,16,30,0.02) 66%, rgba(6,16,30,0.62) 100%);
    }}
    #dark-wash {{
      position: absolute;
      inset: 0;
      pointer-events: none;
      background: radial-gradient(circle at 50% 42%, rgba(7,16,30,0.46) 0%, rgba(4,10,20,0.74) 100%);
      opacity: 0;
    }}

    /* TOP HOOK / CHAPTER HEADER (CLEAN, BOLD, ZERO CLUTTER — TIKTOK SAFE ZONE) */
    .top-header {{
      position: absolute;
      top: 120px;
      left: 56px;
      right: 56px;
      text-align: center;
      pointer-events: none;
      opacity: 0;
      z-index: 20;
    }}
    .top-kicker {{
      display: inline-flex;
      align-items: center;
      gap: 10px;
      background: rgba(235, 32, 46, 0.96);
      color: #ffffff;
      font-family: 'Oswald', sans-serif;
      font-size: 25px;
      font-weight: 700;
      letter-spacing: 3px;
      text-transform: uppercase;
      padding: 7px 22px;
      border-radius: 999px;
      box-shadow: 0 8px 24px rgba(0,0,0,0.45);
      margin-bottom: 14px;
    }}
    .live-dot {{
      width: 11px;
      height: 11px;
      border-radius: 50%;
      background: #ffe033;
      box-shadow: 0 0 10px #ffe033;
    }}
    .top-title {{
      font-family: 'Anton', sans-serif;
      font-size: 80px;
      line-height: 1.02;
      letter-spacing: 2px;
      text-transform: uppercase;
      color: #ffffff;
      -webkit-text-stroke: 2.5px #000000;
      paint-order: stroke fill;
      text-shadow: 0 6px 0 #000000, 0 14px 32px rgba(0,0,0,0.65);
    }}
    .top-sub {{
      margin-top: 10px;
      font-family: 'Montserrat', sans-serif;
      font-size: 27px;
      font-weight: 800;
      color: #ffe033;
      letter-spacing: 1.2px;
      text-transform: uppercase;
      text-shadow: 0 3px 0 #000000, 0 6px 18px rgba(0,0,0,0.85);
    }}

    /* FLOATING ROUNDED EVIDENCE PHOTO CARDS (FRESH PER EPISODE!) */
    .photo-pop {{
      position: absolute;
      top: 390px;
      right: 54px;
      width: 440px;
      border-radius: 24px;
      overflow: hidden;
      border: 4px solid rgba(255, 255, 255, 0.94);
      box-shadow: 0 22px 48px rgba(0, 0, 0, 0.65);
      background: #0d1726;
      opacity: 0;
      transform-origin: center center;
      z-index: 25;
      pointer-events: none;
    }}
    .photo-pop.left {{
      right: auto;
      left: 54px;
    }}
    .photo-pop img {{
      width: 100%;
      height: 248px;
      object-fit: cover;
      display: block;
    }}
    .photo-cap {{
      padding: 12px 18px;
      background: rgba(9, 17, 30, 0.92);
      display: flex;
      flex-direction: column;
      gap: 3px;
    }}
    .photo-cap-title {{
      font-family: 'Oswald', sans-serif;
      font-size: 26px;
      font-weight: 700;
      letter-spacing: 1.5px;
      color: #ffe033;
      text-transform: uppercase;
    }}
    .photo-cap-sub {{
      font-size: 18px;
      font-weight: 700;
      color: #e2e8f0;
      letter-spacing: 0.6px;
    }}

    /* FLOATING ALERT / HUB / DATA PILLS */
    .info-pill {{
      position: absolute;
      top: 335px;
      left: 50%;
      transform: translateX(-50%);
      background: rgba(9, 17, 30, 0.88);
      border: 3px solid #ffe033;
      border-radius: 20px;
      padding: 16px 32px;
      text-align: center;
      box-shadow: 0 18px 42px rgba(0,0,0,0.62);
      opacity: 0;
      z-index: 26;
      pointer-events: none;
      max-width: 920px;
    }}
    .info-pill-kicker {{
      font-family: 'Oswald', sans-serif;
      font-size: 24px;
      font-weight: 700;
      color: #ffe033;
      letter-spacing: 2.5px;
      text-transform: uppercase;
    }}
    .info-pill-main {{
      font-family: 'Anton', sans-serif;
      font-size: 46px;
      letter-spacing: 1.5px;
      color: #ffffff;
      text-transform: uppercase;
      margin-top: 2px;
    }}

    /* ACT 3 COMPARISON CHIP */
    #chain-chip {{
      position: absolute;
      top: 390px;
      left: 50px;
      width: 470px;
      background: rgba(9, 18, 32, 0.88);
      border: 3px solid rgba(255, 255, 255, 0.88);
      border-radius: 22px;
      padding: 18px 22px;
      box-shadow: 0 20px 44px rgba(0,0,0,0.62);
      opacity: 0;
      z-index: 26;
      pointer-events: none;
    }}
    .chain-head {{
      font-family: 'Oswald', sans-serif;
      font-size: 22px;
      font-weight: 700;
      letter-spacing: 2px;
      color: #ffe033;
      text-transform: uppercase;
      border-bottom: 2px solid rgba(255,255,255,0.2);
      padding-bottom: 8px;
      margin-bottom: 10px;
    }}
    .chain-row {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 6px 0;
      font-size: 22px;
      font-weight: 800;
    }}
    .chain-l {{ color: #ffffff; }}
    .chain-r {{
      color: #0b1220;
      background: #ffe033;
      padding: 4px 12px;
      border-radius: 8px;
      font-family: 'Oswald', sans-serif;
      letter-spacing: 1px;
    }}

    /* ACT 5 MEGA STAT SLAM */
    #mega-stat {{
      position: absolute;
      top: 290px;
      left: 54px;
      right: 54px;
      text-align: center;
      opacity: 0;
      z-index: 28;
      pointer-events: none;
    }}
    .mega-pill {{
      display: inline-block;
      background: #ef1d2b;
      color: #ffffff;
      font-family: 'Oswald', sans-serif;
      font-size: 30px;
      font-weight: 700;
      letter-spacing: 3px;
      padding: 8px 26px;
      border-radius: 999px;
      box-shadow: 0 10px 26px rgba(0,0,0,0.55);
      margin-bottom: 12px;
    }}
    .mega-num-row {{
      display: flex;
      justify-content: center;
      align-items: baseline;
      gap: 18px;
    }}
    .mega-num {{
      font-family: 'Anton', sans-serif;
      font-size: 168px;
      line-height: 0.95;
      color: #ffe033;
      -webkit-text-stroke: 4px #000000;
      paint-order: stroke fill;
      text-shadow: 0 10px 0 #000000, 0 22px 42px rgba(0,0,0,0.75);
    }}
    .mega-unit {{
      font-family: 'Anton', sans-serif;
      font-size: 86px;
      color: #ffffff;
      -webkit-text-stroke: 3px #000000;
      paint-order: stroke fill;
      text-shadow: 0 8px 0 #000000;
    }}
    .mega-div {{
      margin-top: 12px;
      font-family: 'Montserrat', sans-serif;
      font-size: 32px;
      font-weight: 900;
      color: #ffffff;
      text-transform: uppercase;
      letter-spacing: 1.5px;
      text-shadow: 0 4px 0 #000000, 0 10px 24px rgba(0,0,0,0.85);
    }}
    .mega-cards {{
      margin-top: 28px;
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 20px;
    }}
    .mega-mini {{
      background: rgba(10, 18, 34, 0.88);
      border: 3px solid rgba(255,255,255,0.86);
      border-radius: 20px;
      padding: 18px 20px;
      text-align: left;
      box-shadow: 0 16px 36px rgba(0,0,0,0.58);
    }}
    .mega-mini-t {{
      font-family: 'Oswald', sans-serif;
      font-size: 28px;
      color: #ffe033;
      letter-spacing: 1.2px;
      text-transform: uppercase;
    }}
    .mega-mini-s {{
      margin-top: 4px;
      font-size: 20px;
      font-weight: 700;
      color: #f1f5f9;
      line-height: 1.25;
    }}

    /* ACT 6 GLOBAL RATIO CALLOUT */
    #ratio-card {{
      position: absolute;
      top: 165px;
      left: 54px;
      right: 54px;
      text-align: center;
      opacity: 0;
      z-index: 28;
      pointer-events: none;
    }}
    .ratio-nums {{
      display: inline-flex;
      align-items: center;
      gap: 18px;
      background: rgba(9, 17, 30, 0.86);
      border: 3px solid #ffe033;
      border-radius: 24px;
      padding: 12px 36px;
      box-shadow: 0 18px 42px rgba(0,0,0,0.65);
    }}
    .r-big {{
      font-family: 'Anton', sans-serif;
      font-size: 108px;
      line-height: 1;
      color: #ffe033;
      -webkit-text-stroke: 2.5px #000000;
      paint-order: stroke fill;
    }}
    .r-mid {{
      font-family: 'Oswald', sans-serif;
      font-size: 44px;
      font-weight: 700;
      color: #ffffff;
    }}
    .ratio-desc {{
      margin-top: 14px;
      font-family: 'Montserrat', sans-serif;
      font-size: 30px;
      font-weight: 900;
      color: #ffffff;
      text-transform: uppercase;
      text-shadow: 0 4px 0 #000000, 0 10px 24px rgba(0,0,0,0.9);
    }}

    /* ACT 7 OUTRO CLIMAX */
    #outro-card {{
      position: absolute;
      top: 430px;
      left: 64px;
      right: 64px;
      text-align: center;
      opacity: 0;
      z-index: 28;
      pointer-events: none;
    }}
    .outro-title {{
      font-family: 'Anton', sans-serif;
      font-size: 98px;
      line-height: 1.02;
      letter-spacing: 2px;
      color: #ffe033;
      -webkit-text-stroke: 3.5px #000000;
      paint-order: stroke fill;
      text-shadow: 0 8px 0 #000000, 0 20px 44px rgba(0,0,0,0.8);
    }}
    .outro-sub {{
      margin-top: 18px;
      font-family: 'Montserrat', sans-serif;
      font-size: 34px;
      font-weight: 800;
      line-height: 1.3;
      color: #ffffff;
      text-shadow: 0 4px 0 #000000, 0 10px 26px rgba(0,0,0,0.92);
    }}

    /* REFERENCE-GRADE YELLOW-HIGHLIGHTED KARAOKE CAPTIONS (ZERO BLACK BOX!) */
    #karaoke-box {{
      position: absolute;
      left: 52px;
      right: 52px;
      bottom: 340px;
      min-height: 175px;
      display: flex;
      flex-wrap: wrap;
      justify-content: center;
      align-content: center;
      gap: 16px 26px;
      text-align: center;
      pointer-events: none;
      z-index: 40;
    }}
    .kw {{
      display: inline-block;
      padding: 0 7px;
      font-family: 'Montserrat', sans-serif;
      font-size: 48px;
      font-weight: 900;
      line-height: 1.18;
      color: #ffffff;
      letter-spacing: 0.4px;
      text-transform: uppercase;
      -webkit-text-stroke: 3px #000000;
      paint-order: stroke fill;
      text-shadow:
        -3px -3px 0 #000, 3px -3px 0 #000,
        -3px  3px 0 #000, 3px  3px 0 #000,
         0px  6px 0 #000, 0px 12px 24px rgba(0,0,0,0.85);
      transform-origin: center center;
    }}
    .kw.active {{
      color: #ffe033;
      transform: scale(1.09);
    }}
    .kw.past {{
      color: #f8fafc;
    }}

    #esri-credit {{
      position: absolute;
      right: 22px;
      bottom: 18px;
      font-size: 16px;
      font-weight: 700;
      color: rgba(255, 255, 255, 0.72);
      text-shadow: 0 2px 4px rgba(0,0,0,0.85);
      pointer-events: none;
      z-index: 35;
    }}
  </style>
</head>
<body>
  <div id="stage" data-composition-id="main" data-width="1080" data-height="1920" data-start="0" data-duration="{total_dur:.2f}">
    <img id="sat-base" src="assets/map/world_sat_vivid.jpg" alt="" style="position:absolute;width:1px;height:1px;opacity:0;pointer-events:none" />
{flag_imgs_html}
{tile_imgs_html}
    <canvas id="map-canvas" width="1360" height="2240"></canvas>
    <div id="vignette"></div>
    <div id="dark-wash"></div>

    <!-- ACT 0: HOOK HEADER + ORIGIN PHOTO -->
    <div id="hdr-0" class="top-header">
      <div class="top-kicker"><span class="live-dot"></span>{esc(orig["label"])} · LIVE SATELLITE</div>
      <div class="top-title">{esc(ep["title"])}</div>
      <div class="top-sub">{esc(ep["subtitle"])}</div>
    </div>
    <div id="photo-1" class="photo-pop">
      <img src="{esc(p1)}" alt="" />
      <div class="photo-cap">
        <div class="photo-cap-title">{esc(orig["card_title"])}</div>
        <div class="photo-cap-sub">{esc(orig["card_sub"])}</div>
      </div>
    </div>

    <!-- ACT 1: CHOKEPOINT HEADER + ALERT PILL + PHOTO 2 -->
    <div id="hdr-1" class="top-header">
      <div class="top-kicker"><span class="live-dot"></span>{esc(a2["badge_top"])} · {esc(a2["badge_sub"])}</div>
      <div class="top-title">{esc(a2["title"])}</div>
      <div class="top-sub">{esc(a2["sub"])}</div>
    </div>
    <div id="photo-2" class="photo-pop left">
      <img src="{esc(p2)}" alt="" />
      <div class="photo-cap">
        <div class="photo-cap-title">{esc(a2["badge_top"])}</div>
        <div class="photo-cap-sub">{esc(a2["badge_sub"])}</div>
      </div>
    </div>

    <!-- ACT 2: GLOBAL CHAIN HEADER + COMPARISON CHIP + PHOTO 3 -->
    <div id="hdr-2" class="top-header">
      <div class="top-kicker"><span class="live-dot"></span>{esc(a3["doc_title"])}</div>
      <div class="top-title">{esc(a3["title"])}</div>
      <div class="top-sub">{esc(a3["sub"])}</div>
    </div>
    <div id="chain-chip">
      <div class="chain-head">{esc(a3["doc_sec"])}</div>
      <div class="chain-row"><span class="chain-l">{row0_l}</span><span class="chain-r">{row0_r}</span></div>
      <div class="chain-row"><span class="chain-l">{row1_l}</span><span class="chain-r">{row1_r}</span></div>
    </div>
    <div id="photo-3" class="photo-pop">
      <img src="{esc(p3)}" alt="" />
      <div class="photo-cap">
        <div class="photo-cap-title">{esc(dest["card_title"])}</div>
        <div class="photo-cap-sub">{esc(dest["card_sub"])}</div>
      </div>
    </div>

    <!-- ACT 3: 3-HUB RAPID HOP PILLS + PHOTO 4 -->
    <div id="hub-pill-0" class="info-pill">
      <div class="info-pill-kicker">STEP 1 · {esc(hubs[0]["label"])}</div>
      <div class="info-pill-main">{esc(a4["stamp1"])}</div>
    </div>
    <div id="hub-pill-1" class="info-pill">
      <div class="info-pill-kicker">STEP 2 · {esc(hubs[1]["label"])}</div>
      <div class="info-pill-main">{esc(a4["stamp2"])}</div>
    </div>
    <div id="hub-pill-2" class="info-pill">
      <div class="info-pill-kicker">STEP 3 · {esc(hubs[2]["label"])}</div>
      <div class="info-pill-main">{esc(a4["stamp3"])}</div>
    </div>
    <div id="photo-4" class="photo-pop">
      <img src="{esc(p4)}" alt="" />
      <div class="photo-cap">
        <div class="photo-cap-title">{esc(a4["title"])}</div>
        <div class="photo-cap-sub">{esc(hubs[1]["label"])} → {esc(hubs[2]["label"])}</div>
      </div>
    </div>

    <!-- ACT 4: MEGA STAT SLAM + PHOTO 5 -->
    <div id="mega-stat">
      <div class="mega-pill">{esc(a5["pill"])}</div>
      <div class="mega-num-row">
        <span class="mega-num">{esc(a5["big_num"])}</span>
        <span class="mega-unit">{esc(a5["big_unit"])}</span>
      </div>
      <div class="mega-div">{esc(a5["divider"])}</div>
      <div class="mega-cards">
        <div class="mega-mini">
          <div class="mega-mini-t">{esc(a5["left_title"])}</div>
          <div class="mega-mini-s">{esc(a5["left_sub"])}</div>
        </div>
        <div class="mega-mini">
          <div class="mega-mini-t">{esc(a5["right_title"])}</div>
          <div class="mega-mini-s">{esc(a5["right_sub"])}</div>
        </div>
      </div>
    </div>

    <!-- ACT 5: GLOBAL IMPACT WEB + RATIO CALLOUT + PHOTO 6 -->
    <div id="ratio-card">
      <div class="ratio-nums">
        <span class="r-big">{esc(a6["stat_a"])}</span>
        <span class="r-mid">{esc(a6["stat_mid"])}</span>
        <span class="r-big">{esc(a6["stat_b"])}</span>
      </div>
      <div class="ratio-desc">{esc(a6["desc"])}</div>
    </div>
    <div id="photo-6" class="photo-pop left" style="top: 410px; width: 390px;">
      <img src="{esc(p6)}" alt="" style="height: 220px;" />
      <div class="photo-cap">
        <div class="photo-cap-title">{esc(a6["org"])} · {esc(a6["org_sub"])}</div>
        <div class="photo-cap-sub">{esc(a6["cards"][0]["title"])}</div>
      </div>
    </div>

    <!-- ACT 6: CLOSING CLIMAX -->
    <div id="outro-card">
      <div class="outro-title">{esc(a7["title"])}</div>
      <div class="outro-sub">{esc(a7["sub"])}</div>
    </div>

    <!-- WORD-BY-WORD YELLOW KARAOKE CAPTIONS -->
    <div id="karaoke-box"></div>
    <div id="esri-credit">Tiles © Esri, Earthstar Geographics</div>

    <div class="track" data-track-id="audio-track">
      <audio id="main-audio" class="clip" data-start="0" data-duration="{total_dur:.2f}" src="assets/audio/final_mix.wav"></audio>
    </div>
  </div>

  <script>
    const D = {payload_js};
    const COUNTRIES = window.__COUNTRIES || {{}};
    const canvas = document.getElementById("map-canvas");
    const ctx = canvas.getContext("2d");
    const satBase = document.getElementById("sat-base");
    const karaokeBox = document.getElementById("karaoke-box");

    const flagMap = {{}};
    document.querySelectorAll("img[data-country]").forEach((el) => {{
      flagMap[el.getAttribute("data-country")] = el;
    }});
    const tileMap = {{}};
    document.querySelectorAll("img[data-tile-key]").forEach((el) => {{
      tileMap[el.getAttribute("data-tile-key")] = el;
    }});

    // Animated deterministic state driven purely by paused GSAP master timeline!
    const cam = {{
      lon: {orig["lon"]},
      lat: {orig["lat"]},
      zoom: {max(1.4, z_orig * 0.72):.2f},
      mode: 0,       // 0=origin, 1=orig_tight, 2=a3_chain, 3=hub0, 4=hub1, 5=hub2, 6=mega, 7=a6_web, 8=outro
      flagAlpha: 0,
      routeProg: 0,
      pulse: 0,
      tileKey: "origin",
      curTime: 0,
    }};

    function project(lon, lat) {{
      const z = Math.max(1.92, cam.zoom);
      const scaleX = (2400 * z) / 360;
      const scaleY = (1200 * z) / 180;
      // Clamp effective camera latitude so satellite Earth fills 100% of vertical frame (ZERO black pole gaps!)
      const maxLat = Math.max(0, 90 - (1120 / scaleY));
      const effLat = Math.max(-maxLat, Math.min(maxLat, cam.lat));
      return {{
        x: 680 + (lon - cam.lon) * scaleX,
        y: 1120 - (lat - effLat) * scaleY,
      }};
    }}

    function tracePolygons(polys) {{
      ctx.beginPath();
      let minX = 1e9, minY = 1e9, maxX = -1e9, maxY = -1e9;
      for (const poly of polys) {{
        for (const ring of poly) {{
          for (let i = 0; i < ring.length; i++) {{
            const pt = project(ring[i][0], ring[i][1]);
            if (pt.x < minX) minX = pt.x;
            if (pt.x > maxX) maxX = pt.x;
            if (pt.y < minY) minY = pt.y;
            if (pt.y > maxY) maxY = pt.y;
            if (i === 0) ctx.moveTo(pt.x, pt.y);
            else ctx.lineTo(pt.x, pt.y);
          }}
          ctx.closePath();
        }}
      }}
      return {{ minX, minY, maxX, maxY, w: maxX - minX, h: maxY - minY }};
    }}

    function drawFlagCountry(name, label, alpha, borderColor) {{
      if (alpha <= 0.01) return;
      const polys = COUNTRIES[name];
      if (!polys || !polys.length) return;
      const img = flagMap[name];

      ctx.save();
      ctx.globalAlpha = Math.min(1, alpha);

      // Soft 3D lift shadow behind country silhouette
      ctx.save();
      ctx.shadowColor = "rgba(0, 0, 0, 0.72)";
      ctx.shadowBlur = 26;
      ctx.shadowOffsetY = 10;
      const b = tracePolygons(polys);
      ctx.fillStyle = "rgba(255, 255, 255, 0.92)";
      ctx.fill();
      ctx.restore();

      // Clip real HD national flag cleanly inside exact borders!
      ctx.save();
      tracePolygons(polys);
      ctx.clip();
      if (img && img.complete && img.naturalWidth > 0 && b.w > 2 && b.h > 2) {{
        const imgAspect = img.naturalWidth / img.naturalHeight;
        const boxAspect = b.w / b.h;
        let dw = b.w, dh = b.h, dx = b.minX, dy = b.minY;
        if (boxAspect > imgAspect) {{
          dh = b.w / imgAspect;
          dy = b.minY - (dh - b.h) * 0.5;
        }} else {{
          dw = b.h * imgAspect;
          dx = b.minX - (dw - b.w) * 0.5;
        }}
        ctx.drawImage(img, dx, dy, dw, dh);
      }} else {{
        ctx.fillStyle = "#ffe033";
        ctx.fill();
      }}
      ctx.restore();

      // Crisp bright glowing border
      tracePolygons(polys);
      ctx.strokeStyle = borderColor || "#ffffff";
      ctx.lineWidth = 4.2;
      ctx.lineJoin = "round";
      ctx.shadowColor = borderColor === "#ffe033" ? "rgba(255,224,51,0.85)" : "rgba(255,255,255,0.75)";
      ctx.shadowBlur = 14;
      ctx.stroke();
      ctx.restore();

      // Clean bold country label (clamped strictly inside safe zone ABOVE karaoke captions!)
      if (label && b.w > 1 && b.h > 1) {{
        const cx = Math.max(250, Math.min(1110, (b.minX + b.maxX) * 0.5));
        const rawY = b.h > 360 ? (b.minY + b.maxY) * 0.5 : (b.maxY + 34);
        const cy = Math.max(540, Math.min(1410, rawY));
        ctx.save();
        ctx.globalAlpha = Math.min(1, alpha);
        ctx.font = "900 30px 'Montserrat', sans-serif";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.lineWidth = 8;
        ctx.lineJoin = "round";
        ctx.strokeStyle = "#000000";
        ctx.strokeText(label.toUpperCase(), cx, cy);
        ctx.fillStyle = "#ffffff";
        ctx.fillText(label.toUpperCase(), cx, cy);
        ctx.restore();
      }}
    }}

    function drawPulsingBeacon(lon, lat, color) {{
      const p = project(lon, lat);
      const r1 = 14 + (cam.pulse % 1) * 58;
      const a1 = Math.max(0, 1 - (cam.pulse % 1));
      ctx.save();
      ctx.beginPath();
      ctx.arc(p.x, p.y, r1, 0, Math.PI * 2);
      ctx.strokeStyle = color || "#ffe033";
      ctx.globalAlpha = a1 * 0.85;
      ctx.lineWidth = 4;
      ctx.stroke();

      ctx.globalAlpha = 1;
      ctx.beginPath();
      ctx.arc(p.x, p.y, 10, 0, Math.PI * 2);
      ctx.fillStyle = color || "#ef1d2b";
      ctx.fill();
      ctx.lineWidth = 3.5;
      ctx.strokeStyle = "#ffffff";
      ctx.stroke();
      ctx.restore();
    }}

    function drawAnimatedArc(lon1, lat1, lon2, lat2, prog, color) {{
      if (prog <= 0.01) return;
      const p1 = project(lon1, lat1);
      const p2 = project(lon2, lat2);
      const mx = (p1.x + p2.x) * 0.5;
      const my = (p1.y + p2.y) * 0.5;
      const dist = Math.hypot(p2.x - p1.x, p2.y - p1.y);
      const cy = my - Math.min(260, dist * 0.28);

      const steps = 64;
      const maxStep = Math.max(1, Math.floor(steps * Math.min(1, prog)));
      ctx.save();
      ctx.beginPath();
      for (let i = 0; i <= maxStep; i++) {{
        const t = i / steps;
        const it = 1 - t;
        const x = it * it * p1.x + 2 * it * t * mx + t * t * p2.x;
        const y = it * it * p1.y + 2 * it * t * cy + t * t * p2.y;
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }}
      // Glowing halo
      ctx.strokeStyle = color === "#ef1d2b" ? "rgba(239,29,43,0.42)" : "rgba(255,224,51,0.42)";
      ctx.lineWidth = 14;
      ctx.lineCap = "round";
      ctx.stroke();

      // Crisp animated dashed core
      ctx.setLineDash([18, 12]);
      ctx.lineDashOffset = -cam.curTime * 48;
      ctx.strokeStyle = color || "#ffe033";
      ctx.lineWidth = 5.5;
      ctx.stroke();
      ctx.setLineDash([]);

      // Moving glowing head orb
      const ht = maxStep / steps;
      const iht = 1 - ht;
      const hx = iht * iht * p1.x + 2 * iht * ht * mx + ht * ht * p2.x;
      const hy = iht * iht * p1.y + 2 * iht * ht * cy + ht * ht * p2.y;
      ctx.beginPath();
      ctx.arc(hx, hy, 11, 0, Math.PI * 2);
      ctx.fillStyle = "#ffffff";
      ctx.shadowColor = color || "#ffe033";
      ctx.shadowBlur = 18;
      ctx.fill();
      ctx.restore();
    }}

    function drawEsriTile(key) {{
      const info = D.tiles[key];
      const img = tileMap[key];
      if (!info || !img || !img.complete || !img.naturalWidth) return;
      const tl = project(info.minLon, info.maxLat);
      const br = project(info.maxLon, info.minLat);
      const w = br.x - tl.x;
      const h = br.y - tl.y;
      if (w > 20 && h > 20) {{
        ctx.drawImage(img, tl.x, tl.y, w, h);
      }}
    }}

    function drawMap() {{
      ctx.fillStyle = "#0e3054";
      ctx.fillRect(0, 0, 1360, 2240);

      // 1. Vivid global base satellite (wrapped horizontally so no seams near dateline)
      const tl = project(-180, 90);
      const br = project(180, -90);
      const mw = br.x - tl.x;
      const mh = br.y - tl.y;
      if (satBase && satBase.complete && satBase.naturalWidth > 0) {{
        for (const shift of [-mw, 0, mw]) {{
          ctx.drawImage(satBase, tl.x + shift, tl.y, mw, mh);
        }}
      }}

      // 2. Razor-sharp pixel-exact Esri World Imagery HD tile for current region!
      if (cam.tileKey && D.tiles[cam.tileKey]) {{
        drawEsriTile(cam.tileKey);
      }}

      // 3. Subtle crisp white international border lines on background countries
      ctx.save();
      ctx.strokeStyle = "rgba(255, 255, 255, 0.24)";
      ctx.lineWidth = 1.1;
      for (const name of Object.keys(COUNTRIES)) {{
        const polys = COUNTRIES[name];
        if (!polys) continue;
        ctx.beginPath();
        for (const poly of polys) {{
          for (const ring of poly) {{
            for (let i = 0; i < ring.length; i++) {{
              const pt = project(ring[i][0], ring[i][1]);
              if (i === 0) ctx.moveTo(pt.x, pt.y);
              else ctx.lineTo(pt.x, pt.y);
            }}
            ctx.closePath();
          }}
        }}
        ctx.stroke();
      }}
      ctx.restore();

      // 4. Mode-specific Flag-Filled Countries + Animated Trade Routes!
      const m = Math.round(cam.mode);
      if (m === 0 || m === 1) {{
        drawFlagCountry(D.origin.name, D.origin.label, cam.flagAlpha, "#ffe033");
        drawPulsingBeacon(D.origin.lon, D.origin.lat, "#ef1d2b");
      }} else if (m === 2) {{
        drawFlagCountry(D.a3_a.name, D.a3_a.label, cam.flagAlpha, "#ffffff");
        drawFlagCountry(D.a3_b.name, D.a3_b.label, cam.flagAlpha, "#ffe033");
        drawAnimatedArc(D.a3_a.lon, D.a3_a.lat, D.a3_b.lon, D.a3_b.lat, cam.routeProg, "#ffe033");
        drawPulsingBeacon(D.a3_a.lon, D.a3_a.lat, "#ffe033");
        drawPulsingBeacon(D.a3_b.lon, D.a3_b.lat, "#ef1d2b");
      }} else if (m === 3) {{
        drawFlagCountry(D.hubs[0].name, D.hubs[0].label, cam.flagAlpha, "#ffe033");
        drawPulsingBeacon(D.hubs[0].lon, D.hubs[0].lat, "#ffe033");
      }} else if (m === 4) {{
        drawFlagCountry(D.hubs[0].name, "", 0.85, "#ffffff");
        drawFlagCountry(D.hubs[1].name, D.hubs[1].label, cam.flagAlpha, "#ffe033");
        drawAnimatedArc(D.hubs[0].lon, D.hubs[0].lat, D.hubs[1].lon, D.hubs[1].lat, cam.routeProg, "#ffe033");
        drawPulsingBeacon(D.hubs[1].lon, D.hubs[1].lat, "#ffe033");
      }} else if (m === 5) {{
        drawFlagCountry(D.hubs[1].name, "", 0.85, "#ffffff");
        drawFlagCountry(D.hubs[2].name, D.hubs[2].label, cam.flagAlpha, "#ffe033");
        drawAnimatedArc(D.hubs[1].lon, D.hubs[1].lat, D.hubs[2].lon, D.hubs[2].lat, cam.routeProg, "#ef1d2b");
        drawPulsingBeacon(D.hubs[2].lon, D.hubs[2].lat, "#ef1d2b");
      }} else if (m === 6) {{
        drawFlagCountry(D.origin.name, D.origin.label, 0.95, "#ffe033");
        drawFlagCountry(D.dest.name, D.dest.label, 0.95, "#ffffff");
        drawAnimatedArc(D.origin.lon, D.origin.lat, D.dest.lon, D.dest.lat, 1.0, "#ffe033");
      }} else if (m === 7 || m === 8) {{
        for (const c of D.a6_countries) {{
          drawFlagCountry(c.name, c.label, cam.flagAlpha, c.name === D.origin.name ? "#ffe033" : "#ffffff");
        }}
        for (const c of D.a6_countries) {{
          if (c.name !== D.origin.name) {{
            drawAnimatedArc(D.origin.lon, D.origin.lat, c.lon, c.lat, cam.routeProg, "#ffe033");
          }}
        }}
        drawPulsingBeacon(D.origin.lon, D.origin.lat, "#ef1d2b");
      }}
    }}

    let lastLineIdx = -2;
    let lastActiveWord = -2;
    function renderKaraoke(t) {{
      let lineIdx = -1;
      for (let i = 0; i < D.lines.length; i++) {{
        if (t >= D.lines[i].start - 0.03 && t <= D.lines[i].end + 0.05) {{
          lineIdx = i;
          break;
        }}
      }}
      if (lineIdx === -1) {{
        if (lastLineIdx !== -1) {{
          karaokeBox.innerHTML = "";
          lastLineIdx = -1;
          lastActiveWord = -2;
        }}
        return;
      }}
      const line = D.lines[lineIdx];
      let activeIdx = 0;
      for (let j = 0; j < line.words.length; j++) {{
        if (t >= line.words[j].s - 0.02) activeIdx = j;
      }}
      if (lineIdx !== lastLineIdx || activeIdx !== lastActiveWord) {{
        let htmlStr = "";
        for (let j = 0; j < line.words.length; j++) {{
          const cls = j === activeIdx ? "kw active" : (j < activeIdx ? "kw past" : "kw");
          htmlStr += `<span class="${{cls}}">${{line.words[j].t}}</span>`;
        }}
        karaokeBox.innerHTML = htmlStr;
        lastLineIdx = lineIdx;
        lastActiveWord = activeIdx;
      }}
    }}

    // Build single paused deterministic GSAP master timeline (ZERO overlapping tweens!)
    const tl = gsap.timeline({{
      paused: true,
      onUpdate: () => {{
        drawMap();
        renderKaraoke(tl.time());
      }},
    }});
    tl.to(cam, {{ pulse: D.dur * 0.72, curTime: D.dur, duration: D.dur, ease: "none" }}, 0);

    // ACT 0: HOOK FLY-IN ON ORIGIN
    tl.set(cam, {{ mode: 0, tileKey: "origin", lon: {orig["lon"]}, lat: {orig["lat"]}, zoom: {max(1.4, z_orig * 0.74):.2f}, flagAlpha: 0, routeProg: 0 }}, 0);
    tl.to(cam, {{ zoom: {z_orig:.2f}, flagAlpha: 1, duration: 0.9, ease: "power2.out" }}, 0.12);
    tl.fromTo("#hdr-0", {{ y: -42, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.45, ease: "power3.out" }}, 0.15);
    tl.fromTo("#photo-1", {{ scale: 0.72, y: 40, opacity: 0, rotation: 3 }}, {{ scale: 1, y: 0, opacity: 1, rotation: 1.2, duration: 0.48, ease: "back.out(1.6)" }}, {round(t0 + 1.15, 2)});
    tl.to("#hdr-0", {{ y: -30, opacity: 0, duration: 0.32, ease: "power2.in" }}, {round(e0 - 0.35, 2)});
    tl.to("#photo-1", {{ scale: 0.85, opacity: 0, duration: 0.30, ease: "power2.in" }}, {round(e0 - 0.35, 2)});

    // ACT 1: CHOKEPOINT CLOSE-UP ON ORIGIN
    tl.set(cam, {{ mode: 1, tileKey: "origin" }}, {round(t1, 2)});
    tl.to(cam, {{ zoom: {z_orig_tight:.2f}, duration: 0.85, ease: "power2.inOut" }}, {round(t1 + 0.02, 2)});
    tl.fromTo("#hdr-1", {{ y: -40, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.42, ease: "power3.out" }}, {round(t1 + 0.15, 2)});
    tl.fromTo("#photo-2", {{ scale: 0.72, y: 40, opacity: 0, rotation: -3 }}, {{ scale: 1, y: 0, opacity: 1, rotation: -1.4, duration: 0.48, ease: "back.out(1.6)" }}, {round(t1 + 0.95, 2)});
    tl.to("#hdr-1", {{ y: -30, opacity: 0, duration: 0.30, ease: "power2.in" }}, {round(e1 - 0.34, 2)});
    tl.to("#photo-2", {{ scale: 0.85, opacity: 0, duration: 0.30, ease: "power2.in" }}, {round(e1 - 0.34, 2)});

    // ACT 2: GLOBAL CORRIDOR (COUNTRY A -> COUNTRY B + FLAG FILL + ANIMATED ROUTE)
    tl.set(cam, {{ mode: 2, tileKey: "act3", flagAlpha: 0, routeProg: 0 }}, {round(t2, 2)});
    tl.to(cam, {{ lon: {a3["cam"]["lon"]}, lat: {a3["cam"]["lat"]}, zoom: {z_a3:.2f}, flagAlpha: 1, duration: 0.80, ease: "power2.inOut" }}, {round(t2 + 0.02, 2)});
    tl.to(cam, {{ routeProg: 1, duration: 1.5, ease: "power2.out" }}, {round(t2 + 0.85, 2)});
    tl.fromTo("#hdr-2", {{ y: -40, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.42, ease: "power3.out" }}, {round(t2 + 0.18, 2)});
    tl.fromTo("#chain-chip", {{ x: -60, opacity: 0 }}, {{ x: 0, opacity: 1, duration: 0.45, ease: "back.out(1.5)" }}, {round(t2 + 0.75, 2)});
    tl.fromTo("#photo-3", {{ scale: 0.74, opacity: 0, rotation: 3 }}, {{ scale: 1, opacity: 1, rotation: 1.2, duration: 0.46, ease: "back.out(1.5)" }}, {round(t2 + 1.45, 2)});
    tl.to("#hdr-2", {{ opacity: 0, duration: 0.30 }}, {round(e2 - 0.34, 2)});
    tl.to("#chain-chip", {{ opacity: 0, duration: 0.30 }}, {round(e2 - 0.34, 2)});
    tl.to("#photo-3", {{ opacity: 0, duration: 0.30 }}, {round(e2 - 0.34, 2)});

    // ACT 3: 3-HUB RAPID HOP (HUB 0 -> HUB 1 -> HUB 2 ON HD ESRI TILES!)
    tl.set(cam, {{ mode: 3, tileKey: "hub0", flagAlpha: 0, routeProg: 0 }}, {h0_s});
    tl.to(cam, {{ lon: {hubs[0]["lon"]}, lat: {hubs[0]["lat"]}, zoom: {z_h0:.2f}, flagAlpha: 1, duration: 0.58, ease: "power2.inOut" }}, {round(h0_s + 0.02, 2)});
    tl.fromTo("#hub-pill-0", {{ scale: 0.65, opacity: 0 }}, {{ scale: 1, opacity: 1, duration: 0.38, ease: "back.out(1.8)" }}, {round(h0_s + 0.35, 2)});
    tl.to("#hub-pill-0", {{ scale: 0.85, opacity: 0, duration: 0.25 }}, {round(h1_s - 0.28, 2)});

    tl.set(cam, {{ mode: 4, tileKey: "hub1", flagAlpha: 0, routeProg: 0 }}, {h1_s});
    tl.to(cam, {{ lon: {hubs[1]["lon"]}, lat: {hubs[1]["lat"]}, zoom: {z_h1:.2f}, flagAlpha: 1, routeProg: 1, duration: 0.62, ease: "power2.inOut" }}, {round(h1_s + 0.02, 2)});
    tl.fromTo("#hub-pill-1", {{ scale: 0.65, opacity: 0 }}, {{ scale: 1, opacity: 1, duration: 0.38, ease: "back.out(1.8)" }}, {round(h1_s + 0.35, 2)});
    tl.fromTo("#photo-4", {{ scale: 0.72, opacity: 0 }}, {{ scale: 1, opacity: 1, duration: 0.42, ease: "back.out(1.5)" }}, {round(h1_s + 0.65, 2)});
    tl.to("#hub-pill-1", {{ scale: 0.85, opacity: 0, duration: 0.25 }}, {round(h2_s - 0.28, 2)});
    tl.to("#photo-4", {{ opacity: 0, duration: 0.25 }}, {round(h2_s - 0.28, 2)});

    tl.set(cam, {{ mode: 5, tileKey: "hub2", flagAlpha: 0, routeProg: 0 }}, {h2_s});
    tl.to(cam, {{ lon: {hubs[2]["lon"]}, lat: {hubs[2]["lat"]}, zoom: {z_h2:.2f}, flagAlpha: 1, routeProg: 1, duration: 0.62, ease: "power2.inOut" }}, {round(h2_s + 0.02, 2)});
    tl.fromTo("#hub-pill-2", {{ scale: 0.65, opacity: 0 }}, {{ scale: 1, opacity: 1, duration: 0.38, ease: "back.out(1.8)" }}, {round(h2_s + 0.35, 2)});
    tl.to("#hub-pill-2", {{ scale: 0.85, opacity: 0, duration: 0.25 }}, {round(e3 - 0.28, 2)});

    // ACT 4: MEGA STAT SLAM
    tl.set(cam, {{ mode: 6, tileKey: "act3" }}, {round(t4, 2)});
    tl.to(cam, {{ lon: {(orig["lon"] + dest["lon"]) * 0.5 if abs(orig["lon"] - dest["lon"]) < 140 else orig["lon"]:.2f}, lat: {max(-28, min(42, (orig["lat"] + dest["lat"]) * 0.5)):.2f}, zoom: 2.05, duration: 0.85, ease: "power2.inOut" }}, {round(t4 + 0.02, 2)});
    tl.to("#dark-wash", {{ opacity: 0.85, duration: 0.45 }}, {round(t4 + 0.05, 2)});
    tl.fromTo("#mega-stat", {{ scale: 0.55, opacity: 0 }}, {{ scale: 1, opacity: 1, duration: 0.48, ease: "back.out(1.7)" }}, {round(t4 + 0.22, 2)});
    tl.to("#mega-stat", {{ scale: 0.9, opacity: 0, duration: 0.30 }}, {round(e4 - 0.34, 2)});
    tl.to("#dark-wash", {{ opacity: 0, duration: 0.35 }}, {round(e4 - 0.38, 2)});

    // ACT 5: GLOBAL IMPACT WEB (ALL 6 COUNTRIES LIGHT UP WITH REAL HD FLAGS!)
    tl.set(cam, {{ mode: 7, tileKey: "act6", flagAlpha: 0, routeProg: 0 }}, {round(t5, 2)});
    tl.to(cam, {{ lon: {a6["cam"]["lon"]}, lat: {a6["cam"]["lat"]}, zoom: {z_a6:.2f}, flagAlpha: 1, duration: 0.78, ease: "power2.inOut" }}, {round(t5 + 0.02, 2)});
    tl.to(cam, {{ routeProg: 1, duration: 1.6, ease: "power2.out" }}, {round(t5 + 0.82, 2)});
    tl.fromTo("#ratio-card", {{ y: -45, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.45, ease: "back.out(1.5)" }}, {round(t5 + 0.25, 2)});
    tl.fromTo("#photo-6", {{ scale: 0.72, opacity: 0, rotation: -3 }}, {{ scale: 1, opacity: 1, rotation: -1.5, duration: 0.45, ease: "back.out(1.5)" }}, {round(t5 + 1.15, 2)});
    tl.to("#ratio-card", {{ opacity: 0, duration: 0.30 }}, {round(e5 - 0.34, 2)});
    tl.to("#photo-6", {{ opacity: 0, duration: 0.30 }}, {round(e5 - 0.34, 2)});

    // ACT 6: CLOSING CLIMAX
    tl.set(cam, {{ mode: 8, tileKey: "act6" }}, {round(t6, 2)});
    tl.to(cam, {{ zoom: {max(1.94, z_a6 * 0.92):.2f}, duration: {max(1.0, round(e6 - t6 - 0.2, 2))}, ease: "power1.out" }}, {round(t6 + 0.05, 2)});
    tl.to("#dark-wash", {{ opacity: 0.65, duration: 0.55 }}, {round(t6 + 0.05, 2)});
    tl.fromTo("#outro-card", {{ scale: 0.78, opacity: 0 }}, {{ scale: 1, opacity: 1, duration: 0.55, ease: "back.out(1.4)" }}, {round(t6 + 0.25, 2)});

    tl.set({{}}, {{}}, D.dur);
    window.__timelines = window.__timelines || {{}};
    window.__timelines["main"] = tl;
    window.addEventListener("hf-seek", (e) => {{
      const t = (e.detail && typeof e.detail.time === "number") ? e.detail.time : tl.time();
      tl.time(t);
      drawMap();
      renderKaraoke(t);
    }});
    drawMap();
    renderKaraoke(0);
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
    flags_dir = assets_dir / "flags"
    tiles_dir = assets_dir / "tiles"
    photos_dir = assets_dir / "photos"
    out_dir = ep_dir / "out"
    for d in (audio_dir, map_dir, flags_dir, tiles_dir, photos_dir, out_dir):
        d.mkdir(parents=True, exist_ok=True)

    # Copy base satellite texture + GeoJSON
    shutil.copyfile(FACTORY_DIR / "assets" / "map" / "world_sat_vivid.jpg", map_dir / "world_sat_vivid.jpg")
    shutil.copyfile(FACTORY_DIR / "assets" / "map" / "world_countries.js", map_dir / "world_countries.js")

    # 1. Fetch 6 fresh topic-specific documentary photos
    photo_records = fetch_topic_photos(ep.get("photo_queries", [ep["title"]]), photos_dir, count=6)
    photo_srcs = [r["src"] for r in photo_records]

    # 2. Fetch real HD national flags for ALL featured countries in this documentary
    featured_countries = [
        ep["origin"]["name"],
        ep["dest"]["name"],
        ep["act3"]["country_a"]["name"],
        ep["act3"]["country_b"]["name"],
    ] + [h["name"] for h in ep["act4"]["hubs"]] + [c["name"] for c in ep["act6"]["countries"]]
    flag_paths = fetch_country_flags(featured_countries, flags_dir)

    # 3. Fetch pixel-exact Esri World Imagery HD satellite tiles for EVERY zoom region!
    orig = ep["origin"]
    a3_cam = ep["act3"]["cam"]
    hubs = ep["act4"]["hubs"]
    a6_cam = ep["act6"]["cam"]
    tile_stops = [
        ("origin", orig["lon"], orig["lat"], clamp_zoom(orig["zoom"], 2.2, 6.2)),
        ("act3", a3_cam["lon"], a3_cam["lat"], clamp_zoom(a3_cam["zoom"], 1.4, 3.8)),
        ("hub0", hubs[0]["lon"], hubs[0]["lat"], clamp_zoom(hubs[0]["zoom"], 3.2, 6.8)),
        ("hub1", hubs[1]["lon"], hubs[1]["lat"], clamp_zoom(hubs[1]["zoom"], 3.2, 6.8)),
        ("hub2", hubs[2]["lon"], hubs[2]["lat"], clamp_zoom(hubs[2]["zoom"], 3.2, 6.8)),
        ("act6", a6_cam["lon"], a6_cam["lat"], clamp_zoom(a6_cam["zoom"], 1.45, 3.6)),
    ]
    tile_info = fetch_esri_tiles_doc(tile_stops, tiles_dir)

    # 4. Synthesize 7 acts of crisp English voiceover with exact WordBoundary timestamps
    acts_text = split_into_7_acts(ep)
    cursor = 0.25
    act_windows = []
    karaoke_lines = []
    seg_wavs = []
    pause_gap = 0.26

    for idx, txt in enumerate(acts_text):
        mp3_p = audio_dir / f"act_{idx}.mp3"
        wav_p = audio_dir / f"act_{idx}.wav"
        words = await synth_segment(txt, mp3_p)
        dur = probe_duration(mp3_p)
        if not words:
            words = fallback_words(txt, dur)
        subprocess.run([
            "ffmpeg", "-y", "-v", "error", "-i", str(mp3_p),
            "-ar", str(SR), "-ac", "2", str(wav_p)
        ], check=True)
        seg_wavs.append((cursor, wav_p, dur))
        shifted = [{"text": w["text"], "start": cursor + w["start"], "end": cursor + w["end"]} for w in words]
        karaoke_lines.extend(build_karaoke_lines(shifted, max_words=4))
        act_start = cursor
        act_end = cursor + dur + pause_gap
        act_windows.append((round(act_start, 2), round(act_end, 2)))
        cursor = act_end

    total_dur = round(cursor + 0.85, 2)

    # Assemble clean full voice track at exact offsets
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

    # 5. Studio ElevenLabs Animation SFX synced to EVERY camera flight, photo pop, hub jump & mega-stat!
    t0, e0 = act_windows[0]
    t1, e1 = act_windows[1]
    t2, e2 = act_windows[2]
    t3, e3 = act_windows[3]
    t4, e4 = act_windows[4]
    t5, e5 = act_windows[5]
    t6, e6 = act_windows[6]
    h_dur = (e3 - t3) / 3.0
    h0_s, h1_s, h2_s = t3, t3 + h_dur, t3 + h_dur * 2.0

    sfx_cues = [
        (0.08, "sfx_swoosh_fast.mp3", 0.45),
        (t0 + 1.15, "sfx_shutter.mp3", 0.36),
        (t1, "sfx_swoosh_fast.mp3", 0.42),
        (t1 + 0.95, "sfx_shutter.mp3", 0.36),
        (t2, "sfx_whoosh.mp3", 0.42),
        (t2 + 0.75, "sfx_pop.mp3", 0.40),
        (t2 + 1.45, "sfx_shutter.mp3", 0.35),
        (h0_s, "sfx_swoosh_fast.mp3", 0.45),
        (h0_s + 0.35, "sfx_pop.mp3", 0.42),
        (h1_s, "sfx_swoosh_fast.mp3", 0.45),
        (h1_s + 0.35, "sfx_pop.mp3", 0.42),
        (h1_s + 0.65, "sfx_shutter.mp3", 0.34),
        (h2_s, "sfx_swoosh_fast.mp3", 0.45),
        (h2_s + 0.35, "sfx_pop.mp3", 0.42),
        (t4 + 0.18, "sfx_boom.mp3", 0.58),
        (t5, "sfx_whoosh.mp3", 0.42),
        (t5 + 0.25, "sfx_radar.mp3", 0.36),
        (t5 + 1.15, "sfx_shutter.mp3", 0.34),
        (t6 + 0.10, "sfx_whoosh.mp3", 0.38),
    ]
    sfx_wav = audio_dir / "sfx.wav"
    render_sfx_track(total_dur, sfx_cues, FACTORY_DIR / "assets" / "sfx", sfx_wav)

    # 6. Mix Voice (loudnorm -14 LUFS) + Modern Studio Beat (bg_doc_pulse.mp3) + ElevenLabs SFX (normalize=0!)
    bgm_src = FACTORY_DIR / "assets" / "sfx" / "bg_doc_pulse.mp3"
    if not bgm_src.exists():
        bgm_src = FACTORY_DIR / "assets" / "sfx" / "bg_facts_beat.mp3"
    final_mix = audio_dir / "final_mix.wav"
    fade_out_s = max(0.5, total_dur - 1.6)
    filter_complex = (
        f"[0:a]loudnorm=I=-14:TP=-1.5:LRA=8,volume=1.0[v];"
        f"[1:a]aloop=loop=-1:size=2000000,atrim=0:{total_dur:.2f},highpass=f=45,lowpass=f=11500,"
        f"volume=0.22,afade=t=in:st=0:d=0.6,afade=t=out:st={fade_out_s:.2f}:d=1.5[m];"
        f"[2:a]atrim=0:{total_dur:.2f},volume=0.85[s];"
        f"[v][m][s]amix=inputs=3:duration=longest:dropout_transition=0:normalize=0,alimiter=limit=0.95[out]"
    )
    subprocess.run([
        "ffmpeg", "-y", "-v", "error",
        "-i", str(voice_raw),
        "-i", str(bgm_src),
        "-i", str(sfx_wav),
        "-filter_complex", filter_complex,
        "-map", "[out]", "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le",
        str(final_mix),
    ], check=True)

    # 7. Write HyperFrames HTML + project manifest
    html_out = generate_doc_v35_html(ep, total_dur, act_windows, flag_paths, tile_info, photo_srcs, karaoke_lines)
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

    # Save ready-to-post metadata
    ready_dir = FACTORY_DIR / "ready-to-post"
    ready_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y-%m-%d_%H%M")
    ready_mp4 = ready_dir / f"{ts}_{slug}.mp4"
    ready_cap = ready_dir / f"{ts}_{slug}_caption.txt"
    ready_cap.write_text(
        f"{ep['tiktok_title']}\n\n{ep['tiktok_caption']}\n",
        encoding="utf-8",
    )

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
        "flags_count": len(flag_paths),
        "esri_hd_tiles": len(tile_info),
        "photos_count": len(photo_srcs),
        "caption_lines": len(karaoke_lines),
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
