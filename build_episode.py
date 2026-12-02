import asyncio
import html as html_lib
import json
import math
import os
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
VOICE = "en-US-AndrewMultilingualNeural"  # Warm, natural, authoritative English documentary narrator
SR = 48000


def fetch_topic_photos(queries: list, out_dir: Path, count: int = 6):
    """Fetch real, unique, high-res landscape documentary photographs from Openverse (100% free)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    saved = []
    used_urls = set()

    for idx in range(count):
        q = queries[idx % len(queries)]
        dest = out_dir / f"shot_{idx+1}.jpg"
        ok = False
        try:
            url = "https://api.openverse.org/v1/images/?" + urllib.parse.urlencode({
                "q": q,
                "page_size": 12,
                "aspect_ratio": "wide",
                "mature": "false",
            })
            req = urllib.request.Request(url, headers={"User-Agent": "MapDocFactory/2.0"})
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
                        if w < 640 or h < 360 or w < h * 1.1:
                            tmp.unlink(missing_ok=True)
                            continue
                        # Crop/resize cleanly to 1280x720 16:9 documentary grade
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
                        im = im.resize((1280, 720), Image.LANCZOS)
                        im = ImageEnhance.Contrast(im).enhance(1.14)
                        im = ImageEnhance.Color(im).enhance(0.88)
                        im.save(dest, "JPEG", quality=90)
                    tmp.unlink(missing_ok=True)
                    used_urls.add(img_url)
                    saved.append({"slot": idx + 1, "query": q, "url": img_url, "title": item.get("title", "")[:60]})
                    ok = True
                    break
                except Exception:
                    continue
        except Exception:
            pass
        if not ok:
            # Never fall back to unrelated medicine photos! Reuse an already-fetched topic photo if one slot failed.
            if saved:
                shutil.copyfile(out_dir / f"shot_{saved[0]['slot']}.jpg", dest)
                saved.append({"slot": idx + 1, "query": q, "url": "reused_topic_shot"})
            else:
                raise RuntimeError(f"Could not fetch real topic photo for query: {q}")
    return saved


async def _stream_tts(clean: str, voice_name: str, out_mp3: Path):
    communicate = edge_tts.Communicate(clean, voice_name, rate="-4%", boundary="WordBoundary")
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
    # Auto-split sentence-cleanly into 7 balanced acts if legacy single narration string
    import re
    sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", ep["narration"].strip()) if s.strip()]
    if len(sents) < 7:
        words = ep["narration"].split()
        step = max(1, len(words) // 7)
        return [" ".join(words[i*step:(i+1)*step if i < 6 else len(words)]) for i in range(7)]
    groups = [[] for _ in range(7)]
    for i, s in enumerate(sents):
        groups[min(6, int(i * 7 / len(sents)))].append(s)
    return [" ".join(g) for g in groups]


def build_caption_chunks(words, max_words=4):
    chunks = []
    cur = []
    for w in words:
        cur.append(w)
        ends = w["text"].endswith((".", ",", "?", "!", ";", "—"))
        if len(cur) >= max_words or (ends and len(cur) >= 2):
            chunks.append({
                "text": " ".join(x["text"] for x in cur),
                "start": round(cur[0]["start"], 3),
                "end": round(max(cur[-1]["end"], cur[0]["start"] + 0.42), 3),
            })
            cur = []
    if cur:
        chunks.append({
            "text": " ".join(x["text"] for x in cur),
            "start": round(cur[0]["start"], 3),
            "end": round(max(cur[-1]["end"], cur[0]["start"] + 0.42), 3),
        })
    for i in range(len(chunks) - 1):
        if chunks[i]["end"] > chunks[i + 1]["start"] - 0.04:
            chunks[i]["end"] = round(max(chunks[i]["start"] + 0.22, chunks[i + 1]["start"] - 0.04), 3)
    return chunks


def load_sfx_pcm(mp3_path: Path) -> np.ndarray:
    """Decode an MP3 sound effect into stereo float32 PCM at SR (48kHz)."""
    raw = subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", str(mp3_path),
        "-f", "f32le", "-acodec", "pcm_f32le", "-ar", str(SR), "-ac", "2", "pipe:1"
    ])
    return np.frombuffer(raw, dtype=np.float32).reshape(-1, 2)


def render_sfx_track(total_dur: float, cues: list, sfx_dir: Path, out_wav: Path):
    """Place real studio-grade ElevenLabs SFX stereo clips at exact documentary animation beats."""
    n = int(SR * total_dur)
    buf = np.zeros((n, 2), dtype=np.float32)

    file_map = {
        "whoosh": ("sfx_whoosh.mp3", 0.85),
        "boom": ("sfx_boom.mp3", 0.92),
        "shutter": ("sfx_shutter.mp3", 0.78),
        "paper": ("sfx_paper.mp3", 0.84),
        "type": ("sfx_typewriter.mp3", 0.62),
        "ping": ("sfx_radar.mp3", 0.74),
        "riser": ("sfx_riser.mp3", 0.78),
        "glitch": ("sfx_glitch.mp3", 0.76),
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
        i0 = int(t0 * SR)
        if i0 < 0 or i0 >= n:
            continue
        i1 = min(n, i0 + len(sig))
        buf[i0:i1] += sig[: i1 - i0] * gain

    pcm = (np.clip(buf, -0.95, 0.95) * 32767).astype(np.int16)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(pcm.tobytes())


def assemble_master_audio(act_mp3s: list, act_starts: list, bed_mp3: Path, sfx_wav: Path, out_mp3: Path, total_dur: float):
    """Build loud (-14 LUFS) crystal-clear studio voiceover + real ElevenLabs SFX + thriller cello score."""
    inputs = []
    delays = []
    labels = []
    for i, (mp3, st) in enumerate(zip(act_mp3s, act_starts)):
        inputs += ["-i", str(mp3)]
        ms = int(round(st * 1000))
        delays.append(f"[{i}:a]adelay={ms}|{ms},apad=whole_dur={total_dur:.2f}[v{i}]")
        labels.append(f"[v{i}]")
    voice_mix_wav = out_mp3.parent / "_voice_master.wav"
    fc_v = ";".join(delays) + f";{''.join(labels)}amix=inputs={len(act_mp3s)}:duration=first:normalize=0,highpass=f=75,loudnorm=I=-14:TP=-1.5:LRA=8[vo]"
    subprocess.run(
        ["ffmpeg", "-y", *inputs, "-filter_complex", fc_v, "-map", "[vo]", "-ar", str(SR), "-ac", "2", str(voice_mix_wav)],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )

    # Loop seamless thriller score with vocal-clarity EQ carve so music feels rich and punchy without masking narrator!
    fc_final = (
        f"[0:a]volume=1.06[v];"
        f"[1:a]aloop=loop=-1:size=48000*24,atrim=0:{total_dur:.2f},equalizer=f=2400:t=q:w=1.4:g=-4,volume=0.38,afade=t=in:st=0:d=0.9,afade=t=out:st={total_dur-1.8:.2f}:d=1.8[b];"
        f"[2:a]volume=1.05[s];"
        f"[v][b][s]amix=inputs=3:duration=first:normalize=0,alimiter=limit=0.95[out]"
    )
    subprocess.run([
        "ffmpeg", "-y", "-i", str(voice_mix_wav), "-i", str(bed_mp3), "-i", str(sfx_wav),
        "-filter_complex", fc_final, "-map", "[out]",
        "-ar", str(SR), "-ac", "2", "-c:a", "libmp3lame", "-b:a", "192k", str(out_mp3)
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    voice_mix_wav.unlink(missing_ok=True)


def esc(s: str) -> str:
    return html_lib.escape(str(s))


def generate_html(ep: dict, total_dur: float, act_times: list, captions: list) -> str:
    # Exact measured act start/end times synchronized to the spoken narration!
    # act_times = [(s0, e0), (s1, e1), ..., (s6, e6)]
    o, d = ep["origin"], ep["dest"]
    a2, a3, a4, a5, a6, a7 = ep["act2"], ep["act3"], ep["act4"], ep["act5"], ep["act6"], ep["act7"]

    s1, e1 = act_times[0]
    s2, e2 = act_times[1]
    s3, e3 = act_times[2]
    s4, e4 = act_times[3]
    s5, e5 = act_times[4]
    s6, e6 = act_times[5]
    s7, e7 = act_times[6]

    d1 = e1 - s1
    d3 = e3 - s3
    d4 = e4 - s4
    d6 = e6 - s6
    d7 = total_dur - s7

    ep_js = json.dumps({
        "origin": o, "dest": d, "act3": a3, "act4": a4, "act6": a6,
        "captions": captions, "dur": round(total_dur, 2),
    }, ensure_ascii=False)

    return f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1.0" />
    <title>{esc(ep['title'])} — Map Documentary</title>
    <script src="https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js"></script>
    <script src="assets/map/world_countries.js"></script>
    <style>
      @font-face {{
        font-family: "DocMont";
        src: url("assets/fonts/Montserrat-ExtraBold.ttf") format("truetype");
        font-weight: 800; font-style: normal; font-display: block;
      }}
      @font-face {{
        font-family: "DocBarlow";
        src: url("assets/fonts/BarlowCondensed-Bold.ttf") format("truetype");
        font-weight: 700; font-style: normal; font-display: block;
      }}
      * {{ box-sizing: border-box; margin: 0; padding: 0; }}
      html, body {{
        width: 1080px; height: 1920px; overflow: hidden; background: #06090a;
        font-family: "DocMont", sans-serif; color: #f8fafc; -webkit-font-smoothing: antialiased;
      }}
      #root {{ position: relative; width: 1080px; height: 1920px; overflow: hidden; }}
      .solid-bg {{ position: absolute; inset: 0; background: #06090a; z-index: 0; }}
      #stage {{ position: relative; width: 1080px; height: 1920px; overflow: hidden; perspective: 1200px; z-index: 1; }}
      #map-tilt-wrap {{
        position: absolute; left: -170px; top: -200px; width: 1420px; height: 2320px;
        transform-style: preserve-3d; transform-origin: 50% 50%; z-index: 2;
      }}
      #map-canvas {{ width: 1420px; height: 2320px; display: block; }}
      #vignette {{
        position: absolute; inset: 0; pointer-events: none; z-index: 8;
        background:
          radial-gradient(ellipse at 50% 48%, rgba(0,0,0,0) 36%, rgba(2,6,8,0.88) 100%),
          linear-gradient(180deg, rgba(2,6,8,0.74) 0%, rgba(0,0,0,0) 18%, rgba(0,0,0,0) 75%, rgba(2,6,8,0.88) 100%);
      }}
      #film-grain {{
        position: absolute; inset: 0; pointer-events: none; opacity: 0.06; z-index: 9;
        background-image:
          repeating-radial-gradient(circle at 20% 30%, rgba(255,255,255,0.14) 0 1px, transparent 1px 4px),
          repeating-linear-gradient(0deg, rgba(255,255,255,0.06) 0 1px, transparent 1px 3px);
      }}
      .chapter-hdr {{ position: absolute; top: 175px; left: 48px; right: 90px; z-index: 48; opacity: 0; pointer-events: none; }}
      .ch-title-wrap {{ display: inline-block; overflow: hidden; white-space: nowrap; }}
      .ch-title {{
        font-family: "DocMont", sans-serif; font-size: 36px; font-weight: 800;
        letter-spacing: 0.04em; text-transform: uppercase; color: #ffffff;
        text-shadow: 0 0 22px rgba(255,255,255,0.35), 0 3px 14px rgba(0,0,0,0.95); line-height: 1.1;
      }}
      .ch-sub {{
        margin-top: 7px; font-family: "DocBarlow", sans-serif; font-size: 19px;
        letter-spacing: 0.12em; text-transform: uppercase; color: rgba(226,232,240,0.86);
        text-shadow: 0 2px 10px rgba(0,0,0,0.95); line-height: 1.2;
      }}
      .hud-card {{
        position: absolute; background: rgba(10,12,16,0.92); border: 2px solid rgba(255,255,255,0.56);
        border-radius: 14px; box-shadow: 0 26px 65px rgba(0,0,0,0.9), 0 0 26px rgba(255,40,55,0.28);
        overflow: hidden; z-index: 25; opacity: 0;
      }}
      .hud-card img {{ width: 100%; height: 100%; object-fit: cover; display: block; }}
      .hud-card-cap {{
        position: absolute; left: 0; right: 0; bottom: 0; padding: 22px 16px 12px;
        background: linear-gradient(180deg, rgba(6,8,11,0) 0%, rgba(6,8,11,0.95) 55%);
        border-bottom: 3px solid #ff2436;
      }}
      .hud-cap-title {{ font-family: "DocMont", sans-serif; font-size: 24px; font-weight: 800; letter-spacing: 0.04em; color: #ffffff; text-transform: uppercase; }}
      .hud-cap-sub {{ margin-top: 3px; font-family: "DocBarlow", sans-serif; font-size: 17px; letter-spacing: 0.09em; color: #e2e8f0; text-transform: uppercase; }}

      #act2-layer {{ position: absolute; inset: 0; z-index: 28; opacity: 0; pointer-events: none; background: #04070a; overflow: hidden; }}
      #act2-bg {{ position: absolute; inset: -40px; width: 1160px; height: 2000px; object-fit: cover; filter: brightness(0.55) contrast(1.18) saturate(0.75); }}
      #act2-red-wash {{ position: absolute; inset: 0; background: radial-gradient(circle at 50% 54%, rgba(220,14,30,0.38) 0%, rgba(120,4,16,0.22) 48%, rgba(4,6,10,0.78) 100%); }}
      #alert-hud {{
        position: absolute; top: 770px; left: 50%; transform: translateX(-50%);
        padding: 26px 46px; background: rgba(16,6,10,0.86); border: 3px solid #ff2436; border-radius: 14px;
        box-shadow: 0 0 60px rgba(255,36,54,0.6), inset 0 0 28px rgba(255,36,54,0.22), 0 26px 65px rgba(0,0,0,0.92);
        display: flex; align-items: center; gap: 20px; opacity: 0; z-index: 34; white-space: nowrap;
      }}
      .cf-main {{ font-family: "DocBarlow", sans-serif; font-size: 62px; font-weight: 700; letter-spacing: 0.08em; color: #ffffff; line-height: 0.94; text-shadow: 0 0 20px rgba(255,42,60,0.75); }}
      .cf-sub {{ font-family: "DocBarlow", sans-serif; font-size: 26px; letter-spacing: 0.22em; color: #ff4252; margin-top: 4px; }}

      .archival-clip {{ position: absolute; background: #eceae4; padding: 8px 8px 16px 8px; box-shadow: 0 24px 55px rgba(0,0,0,0.88); z-index: 25; opacity: 0; }}
      .archival-clip img {{ width: 100%; height: 100%; object-fit: cover; filter: grayscale(100%) contrast(1.32) brightness(0.95); display: block; }}
      #customs-3d-wrap {{ position: absolute; top: 855px; left: 50%; width: 660px; margin-left: -330px; perspective: 1100px; z-index: 30; opacity: 0; }}
      #customs-paper {{
        width: 100%; background: linear-gradient(155deg, #f8f7f3 0%, #eae8e1 55%, #f4f2ec 100%);
        color: #14161c; padding: 24px 26px 26px; border-radius: 12px; border: 2px solid #d7d4cb;
        box-shadow: 0 38px 90px rgba(0,0,0,0.92), 0 0 28px rgba(255,255,255,0.14);
        display: flex; flex-direction: column; gap: 14px; transform-style: preserve-3d;
      }}
      .cd-header {{ background: #d91c24; color: #ffffff; padding: 10px 18px; border-radius: 5px; font-family: "DocBarlow", sans-serif; font-size: 42px; font-weight: 700; letter-spacing: 0.08em; text-align: center; }}
      .cd-meta {{ text-align: center; font-family: "DocBarlow", sans-serif; font-size: 16px; letter-spacing: 0.22em; color: #52525b; margin-top: -8px; }}
      .cd-photo-box {{ position: relative; width: 100%; height: 175px; border: 1.5px solid #27272a; overflow: hidden; }}
      .cd-photo-box img {{ width: 100%; height: 100%; object-fit: cover; filter: grayscale(100%) contrast(1.28); }}
      .cd-photo-tag {{ position: absolute; top: 10px; right: 10px; background: rgba(255,255,255,0.94); color: #18181b; padding: 4px 12px; font-family: "DocBarlow", sans-serif; font-size: 18px; letter-spacing: 0.16em; border: 1px solid #18181b; }}
      .cd-sec-label {{ font-family: "DocBarlow", sans-serif; font-size: 17px; letter-spacing: 0.2em; color: #71717a; border-bottom: 1.5px solid #d4d4d8; padding-bottom: 4px; }}
      .cd-row {{ display: flex; align-items: center; justify-content: space-between; padding: 12px 16px; background: #e4e2db; border-left: 6px solid #d91c24; border-radius: 4px; }}
      .cd-country {{ font-family: "DocMont", sans-serif; font-size: 26px; font-weight: 800; color: #111827; }}
      .cd-pill {{ padding: 6px 14px; background: #d91c24; color: #ffffff; border-radius: 4px; font-family: "DocBarlow", sans-serif; font-size: 21px; letter-spacing: 0.1em; }}

      #crate-stage {{
        position: absolute; top: 670px; left: 50%; width: 920px; height: 520px; margin-left: -460px;
        border-radius: 18px; border: 3px solid rgba(255,255,255,0.72);
        box-shadow: 0 38px 95px rgba(0,0,0,0.92), 0 0 42px rgba(255,255,255,0.18);
        overflow: hidden; z-index: 30; opacity: 0; background: #140f0c;
      }}
      .crate-slide {{ position: absolute; inset: 0; opacity: 0; }}
      .crate-slide img {{ width: 100%; height: 100%; object-fit: cover; filter: brightness(0.72) contrast(1.15); }}
      .crate-label-box {{
        position: absolute; left: 50%; top: 50%; transform: translate(-50%, -50%) rotate(-3deg);
        padding: 18px 34px; background: rgba(248,246,240,0.94); border: 4px solid #dc2626;
        border-radius: 8px; box-shadow: 0 20px 60px rgba(0,0,0,0.88); text-align: center; min-width: 540px;
      }}
      .crate-label-txt {{ font-family: "DocBarlow", sans-serif; font-size: 44px; font-weight: 700; letter-spacing: 0.08em; color: #b91c1c; }}
      #crate-red-flash {{ position: absolute; inset: 0; background: rgba(235,16,36,0.52); mix-blend-mode: hard-light; opacity: 0; z-index: 5; }}

      #trade-ticker-wrap {{ position: absolute; top: 190px; left: 48px; right: 48px; z-index: 38; opacity: 0; overflow: hidden; }}
      #trade-ticker {{ display: flex; flex-direction: column; background: rgba(10,12,16,0.9); border: 2px solid rgba(255,255,255,0.55); border-radius: 12px; box-shadow: 0 20px 50px rgba(0,0,0,0.86); overflow: hidden; }}
      .tt-red {{ background: linear-gradient(90deg, #b91c1c, #ef233c); padding: 9px 22px; font-family: "DocBarlow", sans-serif; font-size: 26px; font-weight: 700; letter-spacing: 0.14em; color: #ffffff; text-align: center; }}
      .tt-main {{ padding: 12px 20px; font-family: "DocBarlow", sans-serif; font-size: 42px; font-weight: 700; letter-spacing: 0.05em; color: #ffffff; text-align: center; line-height: 1.05; }}
      .stamp-badge {{
        position: absolute; top: 28%; left: 50%; transform: translate(-50%, -50%) rotate(-12deg);
        padding: 6px 20px; border: 4px solid #ef233c; border-radius: 5px; background: rgba(255,255,255,0.92);
        color: #dc2626; font-family: "DocMont", sans-serif; font-size: 30px; font-weight: 800; letter-spacing: 0.08em;
        box-shadow: 0 6px 24px rgba(0,0,0,0.7); z-index: 4;
      }}
      #billion44-box {{
        position: absolute; top: 370px; left: 54px; right: 54px; height: 575px; border-radius: 18px;
        background: #0d0507; border: 3px solid #ff2436;
        box-shadow: 0 0 85px rgba(255,36,54,0.48), inset 0 0 70px rgba(255,20,36,0.25), 0 32px 95px rgba(0,0,0,0.94);
        overflow: hidden; display: flex; flex-direction: column; align-items: center; justify-content: center; z-index: 32; opacity: 0;
      }}
      #b44-bg-img {{ position: absolute; inset: -20px; width: 1020px; height: 630px; object-fit: cover; filter: blur(4px) brightness(0.36) contrast(1.25) saturate(0.35); opacity: 0.85; }}
      #b44-red-tint {{ position: absolute; inset: 0; background: radial-gradient(ellipse at 50% 48%, rgba(220,14,30,0.34) 0%, rgba(40,4,8,0.74) 75%), linear-gradient(180deg, rgba(255,36,54,0.26) 0%, transparent 25%, transparent 78%, rgba(255,36,54,0.3) 100%); }}
      #b44-sheen {{ position: absolute; top: -100px; left: -340px; width: 260px; height: 860px; background: linear-gradient(90deg, transparent, rgba(255,90,105,0.34), transparent); transform: rotate(18deg); pointer-events: none; }}
      .b44-content {{ position: relative; z-index: 3; display: flex; flex-direction: column; align-items: center; text-align: center; padding: 20px 30px; }}
      .b44-kicker {{ font-family: "DocBarlow", sans-serif; font-size: 28px; letter-spacing: 0.16em; color: #f8fafc; text-transform: uppercase; text-shadow: 0 2px 10px rgba(0,0,0,0.9); }}
      .b44-num {{ font-family: "DocBarlow", sans-serif; font-size: 235px; font-weight: 700; line-height: 0.84; margin-top: 10px; color: #ff1e30; text-shadow: 0 0 42px rgba(255,30,48,0.92), 0 0 96px rgba(255,20,38,0.55), 0 8px 26px rgba(0,0,0,0.9); }}
      .b44-unit {{ font-family: "DocBarlow", sans-serif; font-size: 118px; font-weight: 700; letter-spacing: 0.06em; line-height: 0.88; color: #ff2a3c; text-shadow: 0 0 34px rgba(255,30,48,0.82), 0 6px 20px rgba(0,0,0,0.9); }}
      .b44-divider-row {{ margin-top: 22px; display: flex; align-items: center; gap: 14px; font-family: "DocBarlow", sans-serif; font-size: 26px; letter-spacing: 0.12em; color: #f1f5f9; }}
      .b44-line {{ width: 48px; height: 2px; background: rgba(255,255,255,0.55); }}
      .b44-year {{ margin-top: 12px; padding: 6px 32px; background: #dc2626; border-radius: 5px; font-family: "DocBarlow", sans-serif; font-size: 29px; letter-spacing: 0.16em; color: #ffffff; box-shadow: 0 0 24px rgba(220,38,38,0.7); }}

      #who-hud-clip {{ position: absolute; top: 185px; left: 48px; width: 984px; z-index: 38; opacity: 0; overflow: hidden; }}
      #who-hud {{ width: 984px; display: flex; flex-direction: column; background: linear-gradient(180deg, rgba(16,20,26,0.95) 0%, rgba(8,10,14,0.97) 100%); border: 2px solid rgba(255,255,255,0.55); border-radius: 16px; box-shadow: 0 26px 70px rgba(0,0,0,0.92), 0 0 32px rgba(255,36,54,0.25); overflow: hidden; }}
      .who-top-row {{ display: flex; align-items: center; justify-content: space-between; padding: 14px 26px; }}
      .who-brand {{ display: flex; align-items: center; gap: 14px; }}
      .who-text-col {{ display: flex; flex-direction: column; line-height: 0.95; }}
      .who-word {{ font-family: "DocMont", sans-serif; font-size: 36px; font-weight: 800; color: #ffffff; }}
      .who-est {{ font-family: "DocBarlow", sans-serif; font-size: 22px; letter-spacing: 0.16em; color: #cbd5e1; }}
      .who-stat-box {{ display: flex; align-items: baseline; gap: 14px; padding: 6px 30px; background: rgba(255,24,40,0.14); border-left: 3.5px solid #ff2436; border-right: 3.5px solid #ff2436; border-radius: 8px; }}
      .who-one, .who-ten {{ font-family: "DocBarlow", sans-serif; font-size: 84px; font-weight: 700; line-height: 0.88; color: #ff2436; text-shadow: 0 0 28px rgba(255,36,54,0.88); }}
      .who-in {{ font-family: "DocBarlow", sans-serif; font-size: 52px; font-weight: 700; color: #ffffff; }}
      .who-bot-row {{ display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 12px 26px; background: rgba(220,38,38,0.22); border-top: 1.5px solid rgba(255,255,255,0.18); }}
      .who-desc-main {{ font-family: "DocBarlow", sans-serif; font-size: 26px; font-weight: 700; letter-spacing: 0.06em; color: #ffffff; }}
      .who-hazard {{ flex-shrink: 0; width: 145px; height: 22px; background: repeating-linear-gradient(-55deg, rgba(255,255,255,0.88) 0 8px, transparent 8px 17px); opacity: 0.9; border-radius: 2px; }}

      #promise-frame {{
        position: absolute; top: 610px; left: 70px; width: 940px; height: 575px;
        border-radius: 18px; border: 3px solid rgba(235,240,244,0.74);
        box-shadow: 0 40px 105px rgba(0,0,0,0.95), 0 0 40px rgba(255,255,255,0.15), inset 0 0 38px rgba(0,0,0,0.85);
        overflow: hidden; z-index: 32; opacity: 0; background: #06080b;
      }}
      .pf-slide {{ position: absolute; inset: -16px; width: 972px; height: 607px; object-fit: cover; opacity: 0; filter: contrast(1.12) saturate(0.8) brightness(0.92); }}
      #promise-vignette {{ position: absolute; inset: 0; pointer-events: none; z-index: 5; box-shadow: inset 0 0 58px rgba(0,0,0,0.8); border: 4px dashed rgba(255,255,255,0.18); border-radius: 15px; }}

      #caption-bar {{ position: absolute; bottom: 325px; left: 56px; right: 115px; z-index: 55; display: flex; justify-content: center; pointer-events: none; }}
      #caption-pill {{
        padding: 12px 26px; border-radius: 10px; background: rgba(6,9,12,0.84);
        border: 1.5px solid rgba(255,255,255,0.24); box-shadow: 0 12px 32px rgba(0,0,0,0.88);
        font-family: "DocMont", sans-serif; font-size: 34px; font-weight: 800;
        color: #ffffff; text-align: center; line-height: 1.22; letter-spacing: 0.02em;
        text-shadow: 0 3px 12px rgba(0,0,0,0.95); opacity: 0;
      }}
      #fade-end {{ position: absolute; inset: 0; background: #000000; z-index: 60; opacity: 0; pointer-events: none; }}
    </style>
  </head>
  <body>
    <div id="root" data-composition-id="{esc(ep['slug'])}" data-start="0" data-duration="{total_dur:.2f}" data-width="1080" data-height="1920">
      <div class="solid-bg"></div>
      <audio id="bg-audio" src="assets/audio/audio.mp3" data-start="0" data-duration="{total_dur:.2f}" data-track-index="10"></audio>
      <img id="sat-map-img" src="assets/map/world_sat_doc.jpg" alt="" style="position: absolute; width: 1px; height: 1px; opacity: 0; pointer-events: none" />

      <div id="stage">
        <div id="map-tilt-wrap"><canvas id="map-canvas" width="1420" height="2320"></canvas></div>
        <div id="vignette"></div>
        <div id="film-grain"></div>

        <div class="chapter-hdr" id="h-1"><div class="ch-title-wrap" id="h-1-w"><div class="ch-title">{esc(ep['title'])}</div></div><div class="ch-sub">{esc(ep['subtitle'])}</div></div>
        <div class="chapter-hdr" id="h-2"><div class="ch-title-wrap" id="h-2-w"><div class="ch-title">{esc(a2['title'])}</div></div><div class="ch-sub">{esc(a2['sub'])}</div></div>
        <div class="chapter-hdr" id="h-3"><div class="ch-title-wrap" id="h-3-w"><div class="ch-title">{esc(a3['title'])}</div></div><div class="ch-sub">{esc(a3['sub'])}</div></div>
        <div class="chapter-hdr" id="h-4"><div class="ch-title-wrap" id="h-4-w"><div class="ch-title">{esc(a4['title'])}</div></div><div class="ch-sub">{esc(a4['sub'])}</div></div>
        <div class="chapter-hdr" id="h-5"><div class="ch-title-wrap" id="h-5-w"><div class="ch-title">{esc(a7['title'])}</div></div><div class="ch-sub">{esc(a7['sub'])}</div></div>

        <!-- ACT 1: Topic-matched Real Photography! -->
        <div class="hud-card" id="cn-pop-1" style="top: 1090px; left: 75px; width: 430px; height: 270px; border-color: rgba(255,65,78,0.82)">
          <img src="assets/cards/shot_1.jpg" alt="" />
          <div class="hud-card-cap"><div class="hud-cap-title">{esc(o['card_title'])}</div><div class="hud-cap-sub">{esc(o['card_sub'])}</div></div>
        </div>
        <div class="hud-card" id="dest-card" style="top: 400px; left: 50%; margin-left: -275px; width: 550px; height: 315px; border-color: rgba(255,255,255,0.76)">
          <img src="assets/cards/shot_2.jpg" alt="" />
          <div class="hud-card-cap" style="border-bottom-color: #60a5fa"><div class="hud-cap-title" style="font-size: 28px">{esc(d['card_title'])}</div><div class="hud-cap-sub" style="font-size: 19px; color: #93c5fd">{esc(d['card_sub'])}</div></div>
        </div>

        <!-- ACT 2 -->
        <div id="act2-layer">
          <img id="act2-bg" src="assets/cards/shot_3.jpg" alt="" />
          <div id="act2-red-wash"></div>
          <div id="alert-hud">
            <svg width="58" height="52" viewBox="0 0 46 42" fill="none">
              <path d="M23 3L43 39H3L23 3Z" fill="rgba(255,36,54,0.22)" stroke="#ff2436" stroke-width="3.2" stroke-linejoin="round" />
              <rect x="21" y="15" width="4" height="12" rx="1" fill="#ffffff" />
              <circle cx="23" cy="33" r="2.4" fill="#ffffff" />
            </svg>
            <div><div class="cf-main">{esc(a2['badge_top'])}</div><div class="cf-sub">{esc(a2['badge_sub'])}</div></div>
          </div>
        </div>

        <!-- ACT 3 -->
        <div class="archival-clip" id="pol-1" style="top: 345px; right: 70px; width: 270px; height: 185px; transform: rotate(7deg)"><img src="assets/cards/shot_4.jpg" alt="" /></div>
        <div class="archival-clip" id="pol-2" style="top: 405px; left: 55px; width: 265px; height: 182px; transform: rotate(-7deg)"><img src="assets/cards/shot_5.jpg" alt="" /></div>
        <div id="customs-3d-wrap">
          <div id="customs-paper">
            <div class="cd-header">{esc(a3['doc_title'])}</div>
            <div class="cd-meta">{esc(a3['doc_meta'])}</div>
            <div class="cd-photo-box"><img src="assets/cards/shot_6.jpg" alt="" /><div class="cd-photo-tag">VERIFIED</div></div>
            <div class="cd-sec-label">{esc(a3['doc_sec'])}</div>
            <div class="cd-row"><span class="cd-country">{esc(a3['rows'][0]['left'])}</span><span class="cd-pill">{esc(a3['rows'][0]['right'])}</span></div>
            <div class="cd-row"><span class="cd-country">{esc(a3['rows'][1]['left'])}</span><span class="cd-pill">{esc(a3['rows'][1]['right'])}</span></div>
          </div>
        </div>

        <!-- ACT 4 -->
        <div id="crate-stage">
          <div class="crate-slide" id="crate-1"><img src="assets/cards/shot_1.jpg" alt="" /><div class="crate-label-box"><div class="crate-label-txt">{esc(a4['stamp1'])}</div></div></div>
          <div class="crate-slide" id="crate-2"><img src="assets/cards/shot_3.jpg" alt="" /><div class="crate-label-box"><div class="crate-label-txt">{esc(a4['stamp2'])}</div></div></div>
          <div class="crate-slide" id="crate-3"><img src="assets/cards/shot_4.jpg" alt="" /><div class="crate-label-box"><div class="crate-label-txt">{esc(a4['stamp3'])}</div></div></div>
          <div id="crate-red-flash"></div>
        </div>

        <!-- ACT 5 -->
        <div id="trade-ticker-wrap"><div id="trade-ticker"><div class="tt-red">{esc(a5['ticker_red'])}</div><div class="tt-main">{esc(a5['ticker_main'])}</div></div></div>
        <div id="billion44-box">
          <img id="b44-bg-img" src="assets/cards/shot_2.jpg" alt="" />
          <div id="b44-red-tint"></div>
          <div id="b44-sheen"></div>
          <div class="b44-content">
            <div class="b44-kicker">{esc(a5['kicker'])}</div>
            <div class="b44-num">{esc(a5['big_num'])}</div>
            <div class="b44-unit">{esc(a5['big_unit'])}</div>
            <div class="b44-divider-row"><span class="b44-line"></span><span>{esc(a5['divider'])}</span><span class="b44-line"></span></div>
            <div class="b44-year">{esc(a5['pill'])}</div>
          </div>
        </div>
        <div class="hud-card" id="ev-tr-1" style="top: 990px; left: 54px; width: 468px; height: 295px; border-color: rgba(255,255,255,0.6)">
          <img src="assets/cards/shot_5.jpg" alt="" />
          <div class="stamp-badge">{esc(a5['left_stamp'])}</div>
          <div class="hud-card-cap"><div class="hud-cap-title" style="font-size: 22px">{esc(a5['left_title'])}</div><div class="hud-cap-sub" style="font-size: 15px">{esc(a5['left_sub'])}</div></div>
        </div>
        <div class="hud-card" id="ev-tr-2" style="top: 990px; right: 54px; width: 468px; height: 295px; border-color: rgba(255,255,255,0.6)">
          <img src="assets/cards/shot_6.jpg" alt="" />
          <div class="hud-card-cap"><div class="hud-cap-title" style="font-size: 22px">{esc(a5['right_title'])}</div><div class="hud-cap-sub" style="font-size: 15px">{esc(a5['right_sub'])}</div></div>
        </div>

        <!-- ACT 6 -->
        <div id="who-hud-clip">
          <div id="who-hud">
            <div class="who-top-row">
              <div class="who-brand">
                <svg width="70" height="70" viewBox="0 0 64 64" fill="none">
                  <circle cx="32" cy="32" r="22" stroke="#ffffff" stroke-width="1.8" opacity="0.9" />
                  <ellipse cx="32" cy="32" rx="11" ry="22" stroke="#ffffff" stroke-width="1.3" opacity="0.7" />
                  <line x1="10" y1="32" x2="54" y2="32" stroke="#ffffff" stroke-width="1.3" opacity="0.7" />
                  <line x1="14" y1="21" x2="50" y2="21" stroke="#ffffff" stroke-width="1.2" opacity="0.6" />
                  <line x1="14" y1="43" x2="50" y2="43" stroke="#ffffff" stroke-width="1.2" opacity="0.6" />
                </svg>
                <div class="who-text-col"><span class="who-word">{esc(a6['org'])}</span><span class="who-est">{esc(a6['org_sub'])}</span></div>
              </div>
              <div class="who-stat-box"><span class="who-one">{esc(a6['stat_a'])}</span><span class="who-in">{esc(a6['stat_mid'])}</span><span class="who-ten">{esc(a6['stat_b'])}</span></div>
            </div>
            <div class="who-bot-row"><span class="who-desc-main">{esc(a6['desc'])}</span><div class="who-hazard"></div></div>
          </div>
        </div>
        <div class="hud-card" id="ev-who-1" style="top: 465px; left: 48px; width: 474px; height: 270px; border-color: rgba(255,255,255,0.68)">
          <img src="assets/cards/shot_1.jpg" alt="" />
          <div class="hud-card-cap"><div class="hud-cap-title" style="font-size: 21px">{esc(a6['cards'][0]['title'])}</div><div class="hud-cap-sub" style="font-size: 15px">{esc(a6['cards'][0]['sub'])}</div></div>
        </div>
        <div class="hud-card" id="ev-who-2" style="top: 465px; right: 48px; width: 474px; height: 270px; border-color: rgba(255,255,255,0.68)">
          <img src="assets/cards/shot_2.jpg" alt="" />
          <div class="hud-card-cap"><div class="hud-cap-title" style="font-size: 21px">{esc(a6['cards'][1]['title'])}</div><div class="hud-cap-sub" style="font-size: 15px">{esc(a6['cards'][1]['sub'])}</div></div>
        </div>
        <div class="hud-card" id="ev-who-3" style="top: 1030px; left: 50%; width: 560px; height: 300px; margin-left: -280px; border-color: rgba(255,255,255,0.68)">
          <img src="assets/cards/shot_4.jpg" alt="" />
          <div class="stamp-badge" style="font-size: 26px; top: 32%">{esc(a6['cards'][2].get('stamp', 'EXPOSED'))}</div>
          <div class="hud-card-cap"><div class="hud-cap-title" style="font-size: 22px">{esc(a6['cards'][2]['title'])}</div><div class="hud-cap-sub" style="font-size: 16px">{esc(a6['cards'][2]['sub'])}</div></div>
        </div>

        <!-- ACT 7 -->
        <div id="promise-frame">
          <img class="pf-slide" id="pf-1" src="assets/cards/shot_3.jpg" alt="" />
          <img class="pf-slide" id="pf-2" src="assets/cards/shot_5.jpg" alt="" />
          <img class="pf-slide" id="pf-3" src="assets/cards/shot_6.jpg" alt="" />
          <div id="promise-vignette"></div>
        </div>

        <div id="caption-bar"><div id="caption-pill"></div></div>
        <div id="fade-end"></div>
      </div>
    </div>

    <script>
      const EP = {ep_js};
      const mapCanvas = document.getElementById("map-canvas");
      const ctx = mapCanvas.getContext("2d");
      const satImg = document.getElementById("sat-map-img");
      const capPill = document.getElementById("caption-pill");
      const COUNTRIES = window.__COUNTRIES || {{}};

      const cam = {{
        lon: EP.origin.lon, lat: EP.origin.lat, zoom: EP.origin.zoom,
        tiltX: 14, rotZ: 0, hlOrigin: 1, hlDest: 0, hlA3Fire: 0, hlA3Pair: 0,
        hlHub0: 0, hlHub1: 0, hlHub2: 0, hlGroup: 0, beamMain: 0,
        pinOrigin: 0, pinDest: 0, pinA3: 0, pinHubs: 0, pinGroup: 0, radarPulse: 0,
      }};

      const CW = 1420, CH = 2320, WORLD_BASE_W = 2400;

      function project(lon, lat) {{
        const baseW = WORLD_BASE_W * cam.zoom, baseH = baseW * 0.5;
        const cx = ((cam.lon + 180) / 360) * baseW, cy = ((90 - cam.lat) / 180) * baseH;
        return [((lon + 180) / 360) * baseW - cx + CW * 0.5, ((90 - lat) / 180) * baseH - cy + CH * 0.5];
      }}

      function traceCountry(name) {{
        const geom = COUNTRIES[name];
        if (!geom) return false;
        ctx.beginPath();
        function walk(node) {{
          if (!Array.isArray(node) || node.length === 0) return;
          if (typeof node[0][0] === "number") {{
            for (let i = 0; i < node.length; i++) {{
              const [x, y] = project(node[i][0], node[i][1]);
              if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
            }}
            ctx.closePath();
          }} else {{ for (const child of node) walk(child); }}
        }}
        walk(geom);
        return true;
      }}

      function drawExtruded(name, opts) {{
        const alpha = opts.alpha ?? 1;
        if (alpha <= 0.01 || !COUNTRIES[name]) return;
        ctx.save(); ctx.globalAlpha = alpha;
        if (opts.extrude) {{
          ctx.save(); ctx.translate(0, 12); traceCountry(name);
          ctx.fillStyle = "rgba(0,0,0,0.72)"; ctx.shadowColor = opts.shadowColor || "rgba(0,0,0,0.9)"; ctx.shadowBlur = 28; ctx.fill(); ctx.restore();
        }}
        traceCountry(name);
        if (opts.gradCenter) {{
          const [gx, gy] = project(opts.gradCenter[0], opts.gradCenter[1]);
          const rad = (opts.gradRadius || 260) * Math.min(3.2, Math.max(0.65, cam.zoom * 0.45));
          const g = ctx.createRadialGradient(gx, gy, rad * 0.08, gx, gy, rad);
          g.addColorStop(0, opts.c0); g.addColorStop(0.55, opts.c1); g.addColorStop(1, opts.c2);
          ctx.fillStyle = g;
        }} else {{ ctx.fillStyle = opts.fill || "rgba(185,16,28,0.48)"; }}
        if (opts.shadowColor) {{ ctx.shadowColor = opts.shadowColor; ctx.shadowBlur = opts.shadowBlur || 36; }}
        ctx.fill();
        if (opts.stroke) {{
          traceCountry(name); ctx.strokeStyle = opts.stroke; ctx.lineWidth = opts.lineWidth || 2.8;
          ctx.shadowColor = opts.strokeGlow || opts.stroke; ctx.shadowBlur = 12;
          if (opts.dash) ctx.setLineDash(opts.dash); ctx.stroke(); ctx.setLineDash([]);
        }}
        ctx.restore();
      }}

      function drawPill(lon, lat, text, alpha, dx = 0, dy = 0, fontSize = 21) {{
        if (alpha <= 0.02) return;
        const [bx, by] = project(lon, lat); const x = bx + dx, y = by + dy;
        ctx.save(); ctx.globalAlpha = alpha; ctx.font = `800 ${{fontSize}}px DocMont, sans-serif`;
        const tw = ctx.measureText(text).width, pw = tw + 24, ph = fontSize + 15;
        ctx.fillStyle = "rgba(8,11,15,0.94)"; ctx.strokeStyle = "rgba(255,255,255,0.42)"; ctx.lineWidth = 1.5;
        ctx.beginPath(); ctx.roundRect(x - pw / 2, y - ph / 2, pw, ph, 5); ctx.fill(); ctx.stroke();
        ctx.fillStyle = "#ffffff"; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillText(text, x, y + 1);
        ctx.restore();
      }}

      function drawLeader(lon, lat, label, alpha, ox, oy) {{
        if (alpha <= 0.02) return;
        const [x1, y1] = project(lon, lat); const x2 = x1 + ox, y2 = y1 + oy;
        ctx.save(); ctx.globalAlpha = alpha;
        ctx.fillStyle = "#ffffff"; ctx.beginPath(); ctx.arc(x1, y1, 4, 0, Math.PI * 2); ctx.fill();
        ctx.strokeStyle = "rgba(255,255,255,0.78)"; ctx.lineWidth = 2;
        ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
        ctx.font = "700 25px DocBarlow, sans-serif"; ctx.fillStyle = "#ffffff";
        ctx.shadowColor = "rgba(0,0,0,0.95)"; ctx.shadowBlur = 12;
        ctx.textAlign = ox >= 0 ? "left" : "right"; ctx.textBaseline = "middle";
        ctx.fillText(label, x2 + (ox >= 0 ? 8 : -8), y2);
        ctx.restore();
      }}

      function drawComet(lon1, lat1, lon2, lat2, prog) {{
        if (prog <= 0.005) return;
        const [x1, y1] = project(lon1, lat1); const [x2, y2] = project(lon2, lat2);
        const mx = (x1 + x2) * 0.5, my = (y1 + y2) * 0.5 - Math.hypot(x2 - x1, y2 - y1) * 0.16;
        const steps = 64, maxI = Math.floor(steps * Math.min(1, prog));
        if (maxI < 1) return;
        ctx.save(); ctx.beginPath();
        for (let i = 0; i <= maxI; i++) {{
          const t = i / steps;
          const x = (1 - t) * (1 - t) * x1 + 2 * (1 - t) * t * mx + t * t * x2;
          const y = (1 - t) * (1 - t) * y1 + 2 * (1 - t) * t * my + t * t * y2;
          if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
        }}
        ctx.strokeStyle = "#ff5424"; ctx.lineWidth = 5; ctx.lineCap = "round"; ctx.shadowColor = "#ff5424"; ctx.shadowBlur = 24; ctx.stroke();
        const tt = Math.min(1, prog);
        const hx = (1 - tt) * (1 - tt) * x1 + 2 * (1 - tt) * tt * mx + tt * tt * x2;
        const hy = (1 - tt) * (1 - tt) * y1 + 2 * (1 - tt) * tt * my + tt * tt * y2;
        const g = ctx.createRadialGradient(hx, hy, 1, hx, hy, 24);
        g.addColorStop(0, "#ffffff"); g.addColorStop(0.35, "#ff7b29"); g.addColorStop(1, "rgba(255,36,54,0)");
        ctx.fillStyle = g; ctx.beginPath(); ctx.arc(hx, hy, 24, 0, Math.PI * 2); ctx.fill(); ctx.restore();
      }}

      function updateCaption(t) {{
        const caps = EP.captions || [];
        let active = null;
        for (let i = 0; i < caps.length; i++) {{
          if (t >= caps[i].start && t <= caps[i].end) {{ active = caps[i].text; break; }}
        }}
        if (active) {{ capPill.textContent = active; capPill.style.opacity = "1"; }}
        else {{ capPill.style.opacity = "0"; }}
      }}

      const HUB_PALETTES = {{
        mint: ["rgba(145,255,208,0.98)", "rgba(62,235,160,0.95)", "rgba(26,175,118,0.92)", "rgba(74,255,180,0.95)", "#ecfdf5"],
        blue: ["rgba(56,152,255,0.92)", "rgba(22,88,198,0.92)", "rgba(10,36,96,0.92)", "rgba(56,189,248,0.9)", "#93c5fd"],
        gold: ["rgba(248,205,98,0.94)", "rgba(186,134,42,0.92)", "rgba(102,68,20,0.94)", "rgba(250,204,21,0.78)", "#fef08a"],
      }};

      function renderMapAt(timeSec) {{
        updateCaption(timeSec);
        ctx.clearRect(0, 0, CW, CH);
        ctx.fillStyle = "#060b0d"; ctx.fillRect(0, 0, CW, CH);
        const baseW = WORLD_BASE_W * cam.zoom, baseH = baseW * 0.5;
        const cx = ((cam.lon + 180) / 360) * baseW, cy = ((90 - cam.lat) / 180) * baseH;
        const ox = CW * 0.5 - cx, oy = CH * 0.5 - cy;
        if (satImg.complete && satImg.naturalWidth > 0) {{
          ctx.save();
          if (cam.zoom > 14) ctx.globalAlpha = Math.max(0.28, 1 - (cam.zoom - 14) / 70);
          ctx.drawImage(satImg, ox - baseW, oy, baseW, baseH);
          ctx.drawImage(satImg, ox, oy, baseW, baseH);
          ctx.drawImage(satImg, ox + baseW, oy, baseW, baseH);
          ctx.restore();
        }}
        const drift = (timeSec * 18) % CW;
        for (const [fx, fy, rad, op] of [[0.2,0.24,380,0.09],[0.75,0.36,440,0.11],[0.35,0.68,420,0.09]]) {{
          const x = ((fx * CW + drift) % (CW + rad * 2)) - rad, y = fy * CH;
          const g = ctx.createRadialGradient(x, y, 20, x, y, rad);
          g.addColorStop(0, `rgba(215,228,232,${{op}})`); g.addColorStop(1, "rgba(0,0,0,0)");
          ctx.fillStyle = g; ctx.beginPath(); ctx.arc(x, y, rad, 0, Math.PI * 2); ctx.fill();
        }}
        drawExtruded(EP.origin.name, {{ alpha: cam.hlOrigin, extrude: true, gradCenter: [EP.origin.lon, EP.origin.lat], c0: "rgba(255,38,42,0.94)", c1: "rgba(196,6,18,0.92)", c2: "rgba(95,2,10,0.92)", shadowColor: "rgba(255,20,34,0.72)", shadowBlur: 44, stroke: "rgba(255,255,255,0.92)", dash: [4,7] }});
        if (cam.radarPulse > 0.02) {{
          const [rx, ry] = project(EP.origin.lon, EP.origin.lat);
          ctx.save(); ctx.globalAlpha = cam.radarPulse; ctx.strokeStyle = "rgba(255,255,255,0.78)"; ctx.lineWidth = 2.4;
          ctx.beginPath(); ctx.arc(rx, ry, 22 + ((timeSec * 45) % 44), 0, Math.PI * 2); ctx.stroke();
          ctx.fillStyle = "#ffffff"; ctx.beginPath(); ctx.arc(rx, ry, 11, 0, Math.PI * 2); ctx.fill(); ctx.restore();
        }}
        drawExtruded(EP.dest.name, {{ alpha: cam.hlDest, extrude: true, gradCenter: [EP.dest.lon, EP.dest.lat], c0: "rgba(56,152,255,0.48)", c1: "rgba(22,88,178,0.38)", c2: "rgba(10,44,96,0.30)", shadowColor: "rgba(56,178,255,0.7)", shadowBlur: 34, stroke: "rgba(220,240,255,0.94)", dash: [5,7] }});
        drawExtruded(EP.act3.country_a.name, {{ alpha: cam.hlA3Fire, extrude: true, gradCenter: [EP.act3.country_a.lon, EP.act3.country_a.lat], c0: "rgba(255,138,76,0.96)", c1: "rgba(235,36,36,0.92)", c2: "rgba(155,8,14,0.9)", shadowColor: "rgba(255,42,32,0.9)", shadowBlur: 55, stroke: "rgba(255,210,180,0.9)" }});
        drawExtruded(EP.act3.country_a.name, {{ alpha: cam.hlA3Pair, extrude: true, gradCenter: [EP.act3.country_a.lon, EP.act3.country_a.lat], c0: "rgba(250,238,214,0.95)", c1: "rgba(232,210,172,0.93)", c2: "rgba(196,166,126,0.92)", shadowColor: "rgba(255,238,200,0.55)", shadowBlur: 30, stroke: "rgba(255,255,255,0.95)", dash: [4,6] }});
        drawExtruded(EP.act3.country_b.name, {{ alpha: cam.hlA3Pair, extrude: true, gradCenter: [EP.act3.country_b.lon, EP.act3.country_b.lat], c0: "rgba(255,38,42,0.94)", c1: "rgba(196,6,18,0.92)", c2: "rgba(95,2,10,0.92)", shadowColor: "rgba(255,20,34,0.72)", shadowBlur: 44, stroke: "rgba(255,255,255,0.92)", dash: [4,7] }});
        const hAlphas = [cam.hlHub0, cam.hlHub1, cam.hlHub2];
        EP.act4.hubs.forEach((h, idx) => {{
          const pal = HUB_PALETTES[h.color] || HUB_PALETTES.mint;
          drawExtruded(h.name, {{ alpha: hAlphas[idx], extrude: true, gradCenter: [h.lon, h.lat], c0: pal[0], c1: pal[1], c2: pal[2], shadowColor: pal[3], shadowBlur: 46, stroke: pal[4] }});
          if (hAlphas[idx] > 0.3) drawPill(h.lon, h.lat, h.label, hAlphas[idx], 0, 0, 22);
        }});
        if (cam.hlGroup > 0.01) {{
          for (const c of EP.act6.countries) {{
            drawExtruded(c.name, {{ alpha: cam.hlGroup, extrude: false, fill: "rgba(175,14,24,0.45)", shadowColor: "rgba(255,36,52,0.88)", shadowBlur: 24, stroke: "#ff2e3f", lineWidth: 2.8 }});
          }}
        }}
        drawComet(EP.origin.lon, EP.origin.lat, EP.dest.lon, EP.dest.lat, cam.beamMain);
        drawPill(EP.origin.lon, EP.origin.lat, EP.origin.label, cam.pinOrigin, 0, -14, 22);
        drawPill(EP.dest.lon, EP.dest.lat, EP.dest.label, cam.pinDest, 0, 0, 22);
        drawPill(EP.act3.country_a.lon, EP.act3.country_a.lat, EP.act3.country_a.label, cam.pinA3, 0, 0, 20);
        drawPill(EP.act3.country_b.lon, EP.act3.country_b.lat, EP.act3.country_b.label, cam.pinA3, 0, 0, 20);
        if (cam.pinHubs > 0.02) {{
          drawPill(EP.act4.hubs[0].lon, EP.act4.hubs[0].lat, EP.act4.hubs[0].label, cam.pinHubs, -50, -255, 20);
          drawPill(EP.act4.hubs[1].lon, EP.act4.hubs[1].lat, EP.act4.hubs[1].label, cam.pinHubs, 60, -255, 20);
          drawPill(EP.act4.hubs[2].lon, EP.act4.hubs[2].lat, EP.act4.hubs[2].label, cam.pinHubs, 0, 255, 20);
        }}
        if (cam.pinGroup > 0.02) {{
          for (const c of EP.act6.countries) drawLeader(c.lon, c.lat, c.label, cam.pinGroup, c.ox, c.oy);
        }}
        document.getElementById("map-tilt-wrap").style.transform =
          `rotateX(${{cam.tiltX.toFixed(2)}}deg) rotateZ(${{cam.rotZ.toFixed(2)}}deg)`;
      }}

      window.__timelines = window.__timelines || {{}};
      const tl = gsap.timeline({{ paused: true, onUpdate: () => renderMapAt(tl.time()) }});

      function typeHeader(id, start, end) {{
        tl.set(id, {{ opacity: 1 }}, start);
        tl.fromTo(id + "-w", {{ clipPath: "inset(0 100% 0 0)" }}, {{ clipPath: "inset(0 0% 0 0)", duration: 0.72, ease: "steps(22)" }}, start);
        tl.fromTo(id + " .ch-sub", {{ opacity: 0, x: -10 }}, {{ opacity: 1, x: 0, duration: 0.4, ease: "power2.out" }}, start + 0.55);
        if (end !== null) tl.to(id, {{ opacity: 0, duration: 0.28, ease: "power2.in" }}, end);
      }}

      // ACT 1 ({s1:.2f} -> {e1:.2f}s): Origin -> Swoop -> Destination
      typeHeader("#h-1", {s1:.2f}, {e1 - 0.35:.2f});
      tl.to(cam, {{ zoom: EP.origin.zoom * 1.15, tiltX: 18, rotZ: -2, pinOrigin: 1, radarPulse: 1, duration: 1.4, ease: "power2.inOut" }}, {s1 + 0.15:.2f});
      tl.fromTo("#cn-pop-1", {{ y: 45, scale: 0.8, opacity: 0 }}, {{ y: 0, scale: 1, opacity: 1, duration: 0.38, ease: "expo.out" }}, {s1 + 1.0:.2f});
      tl.to("#cn-pop-1", {{ opacity: 0, duration: 0.28 }}, {s1 + d1 * 0.48:.2f});
      tl.to(cam, {{ lon: (EP.origin.lon + EP.dest.lon) * 0.5, lat: (EP.origin.lat + EP.dest.lat) * 0.5, zoom: 1.55, tiltX: 30, rotZ: -8, pinOrigin: 0, radarPulse: 0, beamMain: 0.6, duration: 1.0, ease: "power2.in" }}, {s1 + d1 * 0.50:.2f});
      tl.to(cam, {{ lon: EP.dest.lon, lat: EP.dest.lat, zoom: EP.dest.zoom, tiltX: 16, rotZ: 2, hlOrigin: 0, hlDest: 1, pinDest: 1, beamMain: 1, duration: 1.1, ease: "power2.out" }}, {s1 + d1 * 0.50 + 1.05:.2f});
      tl.fromTo("#dest-card", {{ scale: 0.76, y: 35, opacity: 0 }}, {{ scale: 1, y: 0, opacity: 1, duration: 0.42, ease: "expo.out" }}, {s1 + d1 * 0.50 + 1.6:.2f});
      tl.to("#dest-card", {{ opacity: 0, duration: 0.3 }}, {e1 - 0.35:.2f});

      // ACT 2 ({s2:.2f} -> {e2:.2f}s): Alert Beat
      typeHeader("#h-2", {s2:.2f}, {e2 - 0.35:.2f});
      tl.fromTo("#act2-layer", {{ opacity: 0 }}, {{ opacity: 1, duration: 0.35 }}, {s2:.2f});
      tl.fromTo("#act2-bg", {{ scale: 1.0 }}, {{ scale: 1.08, duration: {e2 - s2:.2f}, ease: "sine.inOut" }}, {s2:.2f});
      tl.fromTo("#alert-hud", {{ scale: 0.78, opacity: 0 }}, {{ scale: 1, opacity: 1, duration: 0.45, ease: "back.out(1.4)" }}, {s2 + 0.55:.2f});
      tl.to("#act2-layer", {{ opacity: 0, duration: 0.35 }}, {e2 - 0.35:.2f});
      tl.to(cam, {{ hlDest: 0, pinDest: 0, beamMain: 0, duration: 0.3 }}, {e2 - 0.4:.2f});

      // ACT 3 ({s3:.2f} -> {e3:.2f}s): Fire Flash -> Pair + 3D Intelligence Sheet
      typeHeader("#h-3", {s3:.2f}, {e3 - 0.35:.2f});
      tl.to(cam, {{ lon: EP.act3.country_a.lon, lat: EP.act3.country_a.lat, zoom: 2.8, tiltX: 18, rotZ: -2, hlA3Fire: 1, duration: 0.7, ease: "power2.out" }}, {s3:.2f});
      tl.to(cam, {{ lon: EP.act3.cam.lon, lat: EP.act3.cam.lat, zoom: EP.act3.cam.zoom, tiltX: 12, rotZ: -1, hlA3Fire: 0, hlA3Pair: 1, pinA3: 1, duration: 0.9, ease: "power2.inOut" }}, {s3 + 1.4:.2f});
      tl.fromTo("#pol-1", {{ scale: 0.72, y: -35, opacity: 0 }}, {{ scale: 1, y: 0, opacity: 1, duration: 0.42, ease: "expo.out" }}, {s3 + 1.8:.2f});
      tl.fromTo("#pol-2", {{ scale: 0.72, y: -35, opacity: 0 }}, {{ scale: 1, y: 0, opacity: 1, duration: 0.42, ease: "expo.out" }}, {s3 + 2.1:.2f});
      tl.fromTo("#customs-3d-wrap", {{ y: 120, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.55, ease: "expo.out" }}, {s3 + 2.4:.2f});
      tl.fromTo("#customs-paper", {{ rotateX: 18, rotateZ: -5 }}, {{ rotateX: 2, rotateZ: 0, duration: 2.4, ease: "power2.out" }}, {s3 + 2.4:.2f});
      tl.to("#customs-3d-wrap, #pol-1, #pol-2", {{ opacity: 0, duration: 0.35 }}, {e3 - 0.35:.2f});

      // ACT 4 ({s4:.2f} -> {e4:.2f}s): 3 Hub Zooms + Evidence Swap
      tl.to(cam, {{ lon: EP.act4.hubs[0].lon, lat: EP.act4.hubs[0].lat, zoom: EP.act4.hubs[0].zoom, tiltX: 14, rotZ: -2, hlA3Pair: 0, pinA3: 0, hlHub0: 1, duration: 0.55, ease: "power3.out" }}, {s4:.2f});
      tl.to(cam, {{ lon: EP.act4.hubs[1].lon, lat: EP.act4.hubs[1].lat, zoom: EP.act4.hubs[1].zoom, tiltX: 16, rotZ: 2, hlHub0: 0, hlHub1: 1, duration: 0.55, ease: "power3.out" }}, {s4 + d4 * 0.16:.2f});
      tl.to(cam, {{ lon: EP.act4.hubs[2].lon, lat: EP.act4.hubs[2].lat, zoom: EP.act4.hubs[2].zoom, tiltX: 18, rotZ: -3, hlHub1: 0, hlHub2: 1, duration: 0.55, ease: "power3.out" }}, {s4 + d4 * 0.32:.2f});
      typeHeader("#h-4", {s4 + d4 * 0.45:.2f}, {e4 - 0.35:.2f});
      tl.to(cam, {{ lon: EP.act4.cam.lon, lat: EP.act4.cam.lat, zoom: EP.act4.cam.zoom, tiltX: 10, rotZ: 0, hlHub2: 0, pinHubs: 1, duration: 0.8, ease: "power2.inOut" }}, {s4 + d4 * 0.45:.2f});
      tl.fromTo("#crate-stage", {{ scale: 0.78, opacity: 0 }}, {{ scale: 1, opacity: 1, duration: 0.42, ease: "expo.out" }}, {s4 + d4 * 0.48:.2f});
      tl.fromTo("#crate-1", {{ opacity: 0 }}, {{ opacity: 1, duration: 0.25 }}, {s4 + d4 * 0.48:.2f});
      tl.to("#crate-1", {{ opacity: 0, duration: 0.25 }}, {s4 + d4 * 0.66:.2f});
      tl.fromTo("#crate-2", {{ opacity: 0 }}, {{ opacity: 1, duration: 0.25 }}, {s4 + d4 * 0.67:.2f});
      tl.to("#crate-2", {{ opacity: 0, duration: 0.25 }}, {s4 + d4 * 0.82:.2f});
      tl.fromTo("#crate-3", {{ opacity: 0 }}, {{ opacity: 1, duration: 0.25 }}, {s4 + d4 * 0.83:.2f});
      tl.to("#crate-red-flash", {{ opacity: 1, duration: 0.35 }}, {e4 - 0.75:.2f});
      tl.to("#crate-stage", {{ opacity: 0, duration: 0.35 }}, {e4 - 0.35:.2f});

      // ACT 5 ({s5:.2f} -> {e5:.2f}s): Hero Stat Panel
      tl.to(cam, {{ lon: 25.0, lat: 20.0, zoom: 1.85, tiltX: 6, rotZ: 0, pinHubs: 0, duration: 0.85 }}, {s5:.2f});
      tl.set("#trade-ticker-wrap", {{ opacity: 1 }}, {s5 + 0.1:.2f});
      tl.fromTo("#trade-ticker", {{ clipPath: "inset(0 100% 0 0)" }}, {{ clipPath: "inset(0 0% 0 0)", duration: 1.2, ease: "power2.out" }}, {s5 + 0.1:.2f});
      tl.fromTo("#billion44-box", {{ scale: 0.8, opacity: 0 }}, {{ scale: 1, opacity: 1, duration: 0.48, ease: "back.out(1.3)" }}, {s5 + 0.6:.2f});
      tl.fromTo("#b44-sheen", {{ x: 0 }}, {{ x: 1450, duration: 1.8, ease: "power1.inOut" }}, {s5 + 1.4:.2f});
      tl.fromTo("#ev-tr-1", {{ y: 55, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.42, ease: "expo.out" }}, {s5 + 1.4:.2f});
      tl.fromTo("#ev-tr-2", {{ y: 55, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.42, ease: "expo.out" }}, {s5 + 2.0:.2f});
      tl.to("#trade-ticker-wrap, #ev-tr-1, #ev-tr-2, #billion44-box", {{ opacity: 0, duration: 0.35 }}, {e5 - 0.35:.2f});

      // ACT 6 ({s6:.2f} -> {e6:.2f}s): Warning HUD + 6 Countries + 3 Evidence Cards
      tl.to(cam, {{ lon: EP.act6.cam.lon, lat: EP.act6.cam.lat, zoom: EP.act6.cam.zoom, tiltX: 10, rotZ: -1, duration: 0.9 }}, {s6:.2f});
      tl.set("#who-hud-clip", {{ opacity: 1 }}, {s6 + 0.1:.2f});
      tl.fromTo("#who-hud", {{ clipPath: "inset(0 82% 0 0)" }}, {{ clipPath: "inset(0 0% 0 0)", duration: 1.6, ease: "power2.out" }}, {s6 + 0.1:.2f});
      tl.to(cam, {{ hlGroup: 1, pinGroup: 1, duration: 0.85 }}, {s6 + 1.2:.2f});
      tl.fromTo("#ev-who-1", {{ scale: 0.78, y: 30, opacity: 0 }}, {{ scale: 1, y: 0, opacity: 1, duration: 0.42, ease: "expo.out" }}, {s6 + d6 * 0.36:.2f});
      tl.fromTo("#ev-who-2", {{ scale: 0.78, y: 30, opacity: 0 }}, {{ scale: 1, y: 0, opacity: 1, duration: 0.42, ease: "expo.out" }}, {s6 + d6 * 0.54:.2f});
      tl.fromTo("#ev-who-3", {{ scale: 0.78, y: 40, opacity: 0 }}, {{ scale: 1, y: 0, opacity: 1, duration: 0.42, ease: "expo.out" }}, {s6 + d6 * 0.72:.2f});
      tl.to("#who-hud-clip, #ev-who-1, #ev-who-2, #ev-who-3", {{ opacity: 0, duration: 0.38 }}, {e6 - 0.38:.2f});

      // ACT 7 ({s7:.2f} -> {total_dur:.2f}s): Closing Film Frame + Fade
      tl.to(cam, {{ lon: 45.0, lat: 24.0, zoom: 1.9, tiltX: 7, rotZ: 0, hlGroup: 0, pinGroup: 0, duration: 0.9 }}, {s7:.2f});
      typeHeader("#h-5", {s7 + 0.1:.2f}, {total_dur - 1.8:.2f});
      tl.fromTo("#promise-frame", {{ scale: 0.86, opacity: 0 }}, {{ scale: 1, opacity: 1, duration: 0.55, ease: "expo.out" }}, {s7 + 0.4:.2f});
      const pSlides = [
        ["#pf-1", {s7 + 0.45:.2f}, {s7 + d7 * 0.34:.2f}, 1.0, 1.07],
        ["#pf-2", {s7 + d7 * 0.35:.2f}, {s7 + d7 * 0.66:.2f}, 1.06, 1.0],
        ["#pf-3", {s7 + d7 * 0.67:.2f}, {total_dur - 0.2:.2f}, 1.0, 1.08],
      ];
      for (const [sel, s, e, sc0, sc1] of pSlides) {{
        tl.fromTo(sel, {{ opacity: 0 }}, {{ opacity: 1, duration: 0.3 }}, s);
        tl.fromTo(sel, {{ scale: sc0 }}, {{ scale: sc1, duration: e - s + 0.25, ease: "sine.inOut" }}, s);
        if (sel !== "#pf-3") tl.to(sel, {{ opacity: 0, duration: 0.3 }}, e - 0.15);
      }}
      tl.to("#promise-frame", {{ scale: 0.94, duration: 2.0, ease: "power1.inOut" }}, {total_dur - 3.2:.2f});
      tl.to("#fade-end", {{ opacity: 1, duration: 1.5, ease: "power2.inOut" }}, {total_dur - 1.65:.2f});

      tl.set({{}}, {{}}, {total_dur:.2f});
      window.__timelines["{esc(ep['slug'])}"] = tl;
      window.addEventListener("hf-seek", (e) => renderMapAt(e.detail.time));
      renderMapAt(0);
    </script>
  </body>
</html>
"""


def main():
    queue = json.loads(QUEUE_PATH.read_text(encoding="utf-8"))
    target_slug = sys.argv[sys.argv.index("--slug") + 1] if "--slug" in sys.argv else None

    ep = None
    for item in queue:
        if target_slug:
            if item["slug"] == target_slug:
                ep = item; break
        elif item.get("status") == "pending":
            ep = item; break

    if not ep:
        print(json.dumps({"error": "NO_PENDING_TOPICS"}))
        sys.exit(1)

    slug = ep["slug"]
    ep_dir = FACTORY_DIR / "episodes" / slug
    ep_dir.mkdir(parents=True, exist_ok=True)
    (ep_dir / "out").mkdir(exist_ok=True)

    # Copy map, fonts, sfx ONLY — NEVER reuse old unrelated cards!
    ep_assets = ep_dir / "assets"
    if ep_assets.exists():
        shutil.rmtree(ep_assets)
    for sub in ("map", "fonts", "sfx"):
        shutil.copytree(FACTORY_DIR / "assets" / sub, ep_assets / sub)
    (ep_assets / "audio").mkdir(exist_ok=True)
    (ep_assets / "cards").mkdir(exist_ok=True)
    shutil.copyfile(FACTORY_DIR / "package.json", ep_dir / "package.json")
    shutil.copyfile(FACTORY_DIR / "hyperframes.json", ep_dir / "hyperframes.json")

    # 1. Fetch 6 REAL topic-specific high-res photographs via Openverse!
    queries = ep.get("photo_queries") or [ep["title"], ep["origin"]["name"], ep["dest"]["name"]]
    fetched_photos = fetch_topic_photos(queries, ep_assets / "cards", count=6)

    # 2. Synthesize 7 act-aligned studio English voiceover segments with exact word timestamps!
    acts_text = split_into_7_acts(ep)
    act_mp3s = []
    act_times = []
    all_words = []
    cursor = 0.35
    for idx, txt in enumerate(acts_text):
        seg_mp3 = ep_assets / "audio" / f"_act_{idx+1}.mp3"
        words = asyncio.run(synth_segment(txt, seg_mp3))
        dur = probe_duration(seg_mp3)
        if not words:
            words = fallback_words(txt, dur)
        for w in words:
            all_words.append({"text": w["text"], "start": cursor + w["start"], "end": cursor + w["end"]})
        act_mp3s.append(seg_mp3)
        act_times.append((round(cursor, 2), round(cursor + dur + 0.30, 2)))
        cursor += dur + 0.35

    total_dur = max(62.0, round(cursor + 1.9, 2))
    captions = build_caption_chunks(all_words, max_words=4)

    # 3. Synthesize exact beat-synced documentary SFX (whooshes, radar pings, typewriter, paper flick, bass booms!)
    s1, e1 = act_times[0]
    s2, e2 = act_times[1]
    s3, e3 = act_times[2]
    s4, e4 = act_times[3]
    s5, e5 = act_times[4]
    s6, e6 = act_times[5]
    s7, e7 = act_times[6]
    d1, d4, d6 = e1 - s1, e4 - s4, e6 - s6
    sfx_cues = [
        ("type", s1), ("ping", s1 + 0.35), ("shutter", s1 + 1.0),
        ("whoosh", s1 + d1 * 0.48), ("ping", s1 + d1 * 0.50 + 1.05), ("shutter", s1 + d1 * 0.50 + 1.6),
        ("riser", max(0.0, s2 - 1.5)), ("whoosh", s2), ("type", s2), ("boom", s2 + 0.55), ("glitch", s2 + 0.6),
        ("type", s3), ("ping", s3 + 0.15), ("whoosh", s3 + 1.35),
        ("shutter", s3 + 1.8), ("shutter", s3 + 2.1), ("paper", s3 + 2.35),
        ("whoosh", s4), ("ping", s4 + 0.1), ("ping", s4 + d4 * 0.16), ("ping", s4 + d4 * 0.32),
        ("whoosh", s4 + d4 * 0.44), ("type", s4 + d4 * 0.45),
        ("shutter", s4 + d4 * 0.48), ("glitch", s4 + d4 * 0.67), ("shutter", s4 + d4 * 0.83), ("glitch", e4 - 0.75),
        ("riser", max(0.0, s5 - 1.4)), ("whoosh", s5), ("boom", s5 + 0.55), ("glitch", s5 + 0.6), ("shutter", s5 + 1.4), ("shutter", s5 + 2.0),
        ("riser", max(0.0, s6 - 1.4)), ("whoosh", s6), ("boom", s6 + 0.15), ("ping", s6 + 1.2),
        ("shutter", s6 + d6 * 0.36), ("shutter", s6 + d6 * 0.54), ("glitch", s6 + d6 * 0.72),
        ("whoosh", s7), ("type", s7 + 0.1), ("shutter", s7 + 0.45),
    ]
    sfx_wav = ep_assets / "audio" / "_sfx.wav"
    render_sfx_track(total_dur, sfx_cues, ep_assets / "sfx", sfx_wav)

    # 4. Assemble loud (-14 LUFS) broadcast master audio with ElevenLabs thriller score + real SFX!
    final_audio = ep_assets / "audio" / "audio.mp3"
    bg_score = ep_assets / "sfx" / "bg_score_loop.mp3"
    if not bg_score.exists():
        bg_score = ep_assets / "sfx" / "ambient_bed.mp3"
    assemble_master_audio(act_mp3s, [t[0] for t in act_times], bg_score, sfx_wav, final_audio, total_dur)
    for m in act_mp3s:
        m.unlink(missing_ok=True)
    sfx_wav.unlink(missing_ok=True)

    # 5. Write exact act-synced 9:16 composition HTML
    (ep_dir / "index.html").write_text(generate_html(ep, total_dur, act_times, captions), encoding="utf-8")

    # 6. Write post metadata & ready-to-post caption file
    date_tag = datetime.now().strftime("%Y-%m-%d_%H%M")
    ready_dir = FACTORY_DIR / "ready-to-post"
    ready_dir.mkdir(exist_ok=True)
    meta = {
        "slug": slug,
        "episode_dir": str(ep_dir),
        "output_mp4": str(ep_dir / "out" / f"{slug}_tiktok.mp4"),
        "ready_mp4": str(ready_dir / f"{date_tag}_{slug}.mp4"),
        "ready_caption": str(ready_dir / f"{date_tag}_{slug}_caption.txt"),
        "duration": total_dur,
        "act_times": act_times,
        "photos_fetched": fetched_photos,
        "tiktok_title": ep["tiktok_title"],
        "tiktok_caption": ep["tiktok_caption"],
        "voice": VOICE,
        "caption_count": len(captions),
    }
    (ep_dir / "post_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    Path(meta["ready_caption"]).write_text(
        f"TITLE:\n{ep['tiktok_title']}\n\nCAPTION & HASHTAGS:\n{ep['tiktok_caption']}\n",
        encoding="utf-8",
    )

    ep["status"] = "built"
    ep["last_built_at"] = datetime.now().isoformat(timespec="seconds")
    QUEUE_PATH.write_text(json.dumps(queue, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(meta, indent=2))


if __name__ == "__main__":
    main()
