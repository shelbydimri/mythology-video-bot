#!/usr/bin/env python3
"""
MythologyVideoBot — Full Pipeline Orchestrator
Generates a YouTube Shorts / Instagram Reels video from a mythology topic.

Usage:
    python main.py --topic "Eklavya aur Dronacharya ki kahani"
    python main.py --topic "..." --reset    # clear progress and run fresh
"""

import argparse
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from config import (
    ANTHROPIC_API_KEY,
    LEONARDO_API_KEY,
    ELEVENLABS_API_KEY,
    PROGRESS_FILE,
    BGM_PATH,
    load_progress,
    get_logger,
)
from modules.script_gen import generate_script
from modules.image_gen  import generate_images
from modules.video_gen  import generate_videos
from modules.voice_gen  import generate_voice_and_music
from modules.assembler  import assemble_video
from modules.publisher  import publish

log    = get_logger("main")
TOTAL  = 6

# ── Terminal helpers ──────────────────────────────────────────────────────────

def _utf8() -> bool:
    try:
        enc = getattr(sys.stdout, "encoding", "") or ""
        return enc.lower().replace("-", "") in ("utf8", "utf16", "utf32")
    except Exception:
        return False

if _utf8():
    _TL, _TR, _BL, _BR, _H, _V = "╔", "╗", "╚", "╝", "═", "║"
else:
    _TL, _TR, _BL, _BR, _H, _V = "+", "+", "+", "+", "-", "|"


def _flush(msg: str = "") -> None:
    print(msg, flush=True)


def _banner() -> None:
    W = 42
    _flush()
    _flush(f"{_TL}{_H*W}{_TR}")
    _flush(f"{_V}   {'MythologyVideoBot':<{W-3}}{_V}")
    _flush(f"{_V}   {'ChooChoo Tales  |  Video Pipeline':<{W-3}}{_V}")
    _flush(f"{_BL}{_H*W}{_BR}")
    _flush()


def _step(n: int, emoji: str, msg: str) -> None:
    _flush(f"\n{emoji}  Step {n}/{TOTAL} — {msg}")


def _done(msg: str) -> None:
    _flush(f"   ✅  {msg}")


def _skip(n: int, emoji: str, label: str) -> None:
    _flush(f"\n{emoji}  Step {n}/{TOTAL} — {label}  [skipping — already done]")


def _elapsed(t0: float) -> str:
    s = int(time.time() - t0)
    return f"{s//60}m {s%60}s" if s >= 60 else f"{s}s"


# ── API key guard ─────────────────────────────────────────────────────────────

def _check_keys() -> None:
    missing = []
    if not ANTHROPIC_API_KEY:   missing.append("ANTHROPIC_API_KEY")
    if not LEONARDO_API_KEY:    missing.append("LEONARDO_API_KEY")
    if not ELEVENLABS_API_KEY:  missing.append("ELEVENLABS_API_KEY")
    if missing:
        _flush(f"\n❌  Missing API keys in .env: {', '.join(missing)}")
        _flush("   Copy .env.template → .env and fill in the keys.")
        sys.exit(1)


# ── Pipeline ──────────────────────────────────────────────────────────────────

async def run_pipeline(topic: str) -> None:
    progress = load_progress()
    t_total  = time.time()

    # ── Step 1 — Script ───────────────────────────────────────────────────────
    if "script" in progress:
        _skip(1, "🎭", "Script generation")
        script = progress["script"]
        _flush(f"   ↳  {len(script['scenes'])} scenes loaded from progress.json")
    else:
        _step(1, "🎭", "Generating script...")
        t0     = time.time()
        script = await generate_script(topic)
        _done(f"{len(script['scenes'])} scenes generated  ({_elapsed(t0)})")

    n_total = len(script["scenes"]) + 1      # regular scenes + ending_reveal

    # ── Step 2 — Images ───────────────────────────────────────────────────────
    progress  = load_progress()
    imgs_done = progress.get("images", {})
    imgs_ok   = len(imgs_done) >= n_total and all(
        Path(v).exists() for v in imgs_done.values()
    )
    if imgs_ok:
        _skip(2, "🖼️ ", "Image generation")
        image_paths = {k: Path(v) for k, v in imgs_done.items()}
        _flush(f"   ↳  {len(image_paths)} images loaded from progress.json")
    else:
        _step(2, "🖼️ ", f"Generating {n_total} images in parallel...")
        t0          = time.time()
        image_paths = await generate_images(script)
        _done(f"{len(image_paths)}/{n_total} images ready  ({_elapsed(t0)})")

    # ── Step 3 — Videos (FFmpeg Ken Burns) ───────────────────────────────────
    progress  = load_progress()
    vids_done = progress.get("videos", {})
    vids_ok   = len(vids_done) >= n_total and all(
        Path(v).exists() for v in vids_done.values()
    )
    if vids_ok:
        _skip(3, "🎬", "Scene animation")
        video_paths = {k: Path(v) for k, v in vids_done.items()}
        _flush(f"   ↳  {len(video_paths)} clips loaded from progress.json")
    else:
        _step(3, "🎬", f"Animating {n_total} scenes with FFmpeg zoompan...")
        t0          = time.time()
        video_paths = await generate_videos(script, image_paths)   # image_paths from step 2
        _done(f"{len(video_paths)}/{n_total} clips ready  ({_elapsed(t0)})")

    # ── Step 4 — Voice + BGM ──────────────────────────────────────────────────
    progress     = load_progress()
    voices_done  = progress.get("voices", {})
    bgm_ready    = progress.get("bgm_done", False) and BGM_PATH.exists()
    audio_ok     = len(voices_done) >= n_total and bgm_ready
    if audio_ok:
        _skip(4, "🎙️ ", "Voiceover + BGM generation")
        voice_paths = {k: Path(v) for k, v in voices_done.items()}
        bgm_path    = BGM_PATH
        _flush(f"   ↳  {len(voice_paths)} voiceovers + bgm.mp3 loaded")
    else:
        _step(4, "🎙️ ", f"Generating {n_total} voiceovers + BGM in parallel...")
        t0                    = time.time()
        voice_paths, bgm_path = await generate_voice_and_music(script)
        _done(f"{len(voice_paths)} voiceovers + BGM ready  ({_elapsed(t0)})")

    # ── Step 5 — Assembly ─────────────────────────────────────────────────────
    progress    = load_progress()
    saved_final = progress.get("final_video", "")
    if saved_final and Path(saved_final).exists():
        _skip(5, "✂️ ", "Video assembly")
        final_video = Path(saved_final)
        _flush(f"   ↳  {final_video.name} loaded from progress.json")
    else:
        _step(5, "✂️ ", "Assembling final video (moviepy)...")
        t0          = time.time()
        final_video = assemble_video(script, video_paths, voice_paths, bgm_path)
        _done(f"{final_video.name}  ({_elapsed(t0)})")

    # ── Step 6 — Publish ──────────────────────────────────────────────────────
    _step(6, "📋", "Preparing upload card...")
    publish(final_video, script)

    _flush(f"\n⏱️   Total pipeline time: {_elapsed(t_total)}")
    _flush()


# ── Entry point ───────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(
        prog="MythologyVideoBot",
        description="Generate a mythology YouTube Short / Instagram Reel end-to-end",
    )
    parser.add_argument(
        "--topic", required=True,
        help='Story topic  e.g. "Eklavya aur Dronacharya ki kahani"',
    )
    parser.add_argument(
        "--reset", action="store_true",
        help="Delete progress.json and re-run every step from scratch",
    )
    args = parser.parse_args()

    _banner()
    _flush(f"   Topic  : {args.topic}")
    _flush(f"   Resume : {'disabled (--reset)' if args.reset else 'enabled (progress.json)'}")
    _flush()

    _check_keys()

    if args.reset and PROGRESS_FILE.exists():
        PROGRESS_FILE.unlink()
        _flush("   🔄  Progress cleared.\n")

    try:
        asyncio.run(run_pipeline(args.topic))
    except KeyboardInterrupt:
        _flush("\n\n⚠️   Interrupted. Progress saved — re-run to resume.\n")
        sys.exit(1)
    except Exception as exc:
        log.error("Pipeline failed: %s", exc, exc_info=True)
        _flush(f"\n❌  Pipeline failed: {exc}")
        _flush("   Check output/pipeline.log for the full traceback.\n")
        sys.exit(1)


if __name__ == "__main__":
    main()
