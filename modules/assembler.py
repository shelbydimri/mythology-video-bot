"""
STEP 5 — Video Assembly
Uses moviepy 2.x + PIL to produce the final 1080×1920 vertical video.

Assembly pipeline (all synchronous / CPU-bound):
  1.  For each scene: load video + voiceover
        – voiceover longer than clip → freeze last frame to fill gap
        – voiceover shorter         → keep clip duration as-is
        – burn Hindi subtitle overlay (PIL → moviepy mask composite)
  2.  Load bgm.mp3, loop to full video length, set to 15 % volume
  3.  Mix looped BGM under the concatenated voiceover track
  4.  Append a 3-second CTA card (black bg + centred Hindi text)
  5.  Enforce MAX_DURATION_SEC = 90 s ceiling
  6.  Export to output/final/video_TIMESTAMP.mp4  (H.264 / AAC, 30 fps)
  7.  Auto-open the file in the system default video player
"""

import os
import sys
import platform
import subprocess
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

# ── moviepy 2.x imports ────────────────────────────────────────────────────────
from moviepy import (
    VideoFileClip,
    AudioFileClip,
    ImageClip,
    ColorClip,
    CompositeVideoClip,
    CompositeAudioClip,
    concatenate_videoclips,
)
from moviepy.audio.fx import AudioLoop, MultiplyVolume

sys.path.insert(0, str(Path(__file__).parent.parent))

from config import (
    VIDEO_WIDTH,
    VIDEO_HEIGHT,
    VIDEO_FPS,
    BGM_VOLUME,
    MAX_DURATION_SEC,
    CTA_TEXT,
    CTA_DURATION_SEC,
    SUBTITLE_FONT_SIZE,
    SUBTITLE_OUTLINE_PX,
    SUBTITLE_Y_FRACTION,
    SCENES_DIR,
    FINAL_DIR,
    BGM_PATH,
    load_progress,
    save_progress,
    get_logger,
)

log = get_logger("assembler")

# ─── Font search ──────────────────────────────────────────────────────────────

# Ordered list of candidate paths — first one that exists wins.
# User-fonts dir (no admin needed) comes first; C:\Windows\Fonts second.
_FONT_CANDIDATES: list[Path] = [
    # Downloaded by pipeline setup (no admin required)
    Path.home() / "AppData/Local/Microsoft/Windows/Fonts/NotoSansDevanagari-Regular.ttf",
    # System fonts
    Path("C:/Windows/Fonts/NotoSansDevanagari-Regular.ttf"),
    Path("C:/Windows/Fonts/NotoSansDevanagari.ttf"),
    Path("C:/Windows/Fonts/NotoSansDevanagari[wdth,wght].ttf"),
    Path.home() / "AppData/Local/Microsoft/Windows/Fonts/NotoSansDevanagari[wdth,wght].ttf",
    # Windows Hindi language pack fonts
    Path("C:/Windows/Fonts/Mangal.ttf"),
    Path("C:/Windows/Fonts/Kokila.ttf"),
    Path("C:/Windows/Fonts/Aparajita.ttf"),
    Path("C:/Windows/Fonts/Utsaah.ttf"),
    # macOS
    Path("/Library/Fonts/NotoSansDevanagari-Regular.ttf"),
    Path("/System/Library/Fonts/Supplemental/Devanagari MT.ttc"),
    # Linux
    Path("/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf"),
    Path("/usr/share/fonts/truetype/fonts-deva/Mangal.ttf"),
]


def _find_hindi_font() -> Path | None:
    for p in _FONT_CANDIDATES:
        if p.exists():
            log.info("Hindi font found: %s", p)
            return p
    log.warning(
        "No Devanagari font found. Hindi subtitles will render as boxes. "
        "Install Noto Sans Devanagari from fonts.google.com/noto"
    )
    return None


def _load_pil_font(
    font_path: Path | None, size: int
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if font_path:
        try:
            return ImageFont.truetype(str(font_path), size)
        except Exception as e:
            log.warning("Could not load font %s: %s — using default", font_path, e)
    return ImageFont.load_default()


# ─── Subtitle rendering ───────────────────────────────────────────────────────

def _wrap_lines(text: str, font, max_px: int) -> list[str]:
    """Word-wrap text so each line fits within max_px wide."""
    dummy = ImageDraw.Draw(Image.new("RGB", (1, 1)))

    def _w(t: str) -> int:
        try:
            bb = dummy.textbbox((0, 0), t, font=font)
            return bb[2] - bb[0]
        except Exception:
            return len(t) * (SUBTITLE_FONT_SIZE // 2)

    words, lines, current = text.split(), [], ""
    for word in words:
        test = (current + " " + word).strip()
        if _w(test) <= max_px:
            current = test
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines or [text]


def _make_subtitle_clip(
    text: str, duration: float, font_path: Path | None
) -> ImageClip:
    """
    Render Hindi subtitle text as a PIL RGBA image, split into RGB + alpha
    mask, and return a compositable moviepy ImageClip.

    Uses eight-directional black outline (8 draws, not outline_px² draws)
    for speed and a clean look.
    """
    W, H   = VIDEO_WIDTH, VIDEO_HEIGHT
    op     = SUBTITLE_OUTLINE_PX
    font   = _load_pil_font(font_path, SUBTITLE_FONT_SIZE)
    max_px = int(W * 0.88)
    lines  = _wrap_lines(text, font, max_px)
    gap    = max(8, SUBTITLE_FONT_SIZE // 6)

    # Measure each line
    dummy = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    def _dims(t: str) -> tuple[int, int]:
        try:
            bb = dummy.textbbox((0, 0), t, font=font)
            return bb[2] - bb[0], bb[3] - bb[1]
        except Exception:
            return len(t) * (SUBTITLE_FONT_SIZE // 2), SUBTITLE_FONT_SIZE

    sizes    = [_dims(ln) for ln in lines]
    total_h  = sum(s[1] for s in sizes) + gap * (len(lines) - 1)
    y_start  = min(int(H * SUBTITLE_Y_FRACTION), H - total_h - 30)

    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw   = ImageDraw.Draw(canvas)

    y = y_start
    for (line, (lw, lh)) in zip(lines, sizes):
        x = (W - lw) // 2
        # Eight-directional outline
        for dx, dy in [
            (-op, 0), (op, 0), (0, -op), (0, op),
            (-op, -op), (-op, op), (op, -op), (op, op),
        ]:
            draw.text((x + dx, y + dy), line, font=font, fill=(0, 0, 0, 255))
        draw.text((x, y), line, font=font, fill=(255, 255, 255, 255))
        y += lh + gap

    arr  = np.array(canvas)
    rgb  = arr[:, :, :3]
    mask = arr[:, :, 3].astype("float32") / 255.0

    return (
        ImageClip(rgb)
        .with_mask(ImageClip(mask, is_mask=True))
        .with_duration(duration)
    )


# ─── Per-scene clip builder ───────────────────────────────────────────────────

def _build_scene_clip(
    scene_id: str,
    video_path: Path,
    voice_path: Path | None,
    subtitle_text: str,
    font_path: Path | None,
) -> CompositeVideoClip:
    """
    Load one scene's video + optional voiceover, extend or trim to match
    voiceover duration, overlay Hindi subtitles, resize to 1080×1920.
    """
    # Load video (visual only; audio comes from voiceover)
    clip = (
        VideoFileClip(str(video_path), audio=False)
        .resized((VIDEO_WIDTH, VIDEO_HEIGHT))
        .with_fps(VIDEO_FPS)
    )

    # Load voiceover
    if voice_path and voice_path.exists():
        voice = AudioFileClip(str(voice_path))

        if voice.duration > clip.duration:
            # Voiceover is LONGER → freeze the last frame to fill the gap
            extra   = voice.duration - clip.duration
            t_last  = max(0.0, clip.duration - 1.0 / VIDEO_FPS)
            last_fr = clip.get_frame(t_last)       # (H, W, 3) numpy
            frozen  = (
                ImageClip(last_fr)
                .with_duration(extra)
                .with_fps(VIDEO_FPS)
            )
            clip = concatenate_videoclips([clip, frozen], method="chain")
            log.debug("%s: extended %.2fs (frozen last frame)", scene_id, extra)
        # else: voice ≤ clip duration — keep full clip, voice finishes early

        voice = voice.with_effects([MultiplyVolume(1.8)])
        clip = clip.with_audio(voice)
    else:
        log.warning("%s: no voiceover at %s — silent scene", scene_id, voice_path)

    # Subtitle overlay
    if subtitle_text.strip():
        sub  = _make_subtitle_clip(subtitle_text, clip.duration, font_path)
        clip = CompositeVideoClip([clip, sub], size=(VIDEO_WIDTH, VIDEO_HEIGHT))

    return clip


# ─── CTA card ─────────────────────────────────────────────────────────────────

def _make_cta_card(font_path: Path | None) -> CompositeVideoClip:
    """3-second black card with centred white CTA text."""
    W, H  = VIDEO_WIDTH, VIDEO_HEIGHT
    dur   = float(CTA_DURATION_SEC)
    op    = SUBTITLE_OUTLINE_PX + 1

    bg   = ColorClip(size=(W, H), color=[0, 0, 0], duration=dur).with_fps(VIDEO_FPS)
    font = _load_pil_font(font_path, 64)

    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw   = ImageDraw.Draw(canvas)

    text = CTA_TEXT
    # Gracefully strip the emoji if it causes a layout overrun or errors
    for candidate in (text, text.replace("🚩", "").strip()):
        try:
            bb = draw.textbbox((0, 0), candidate, font=font)
            tw, th = bb[2] - bb[0], bb[3] - bb[1]
            if tw <= W * 0.9:
                text = candidate
                break
        except Exception:
            tw, th = len(candidate) * 32, 64
            text = candidate
            break

    x = (W - tw) // 2
    y = (H - th) // 2

    for dx, dy in [
        (-op, 0), (op, 0), (0, -op), (0, op),
        (-op, -op), (-op, op), (op, -op), (op, op),
    ]:
        draw.text((x + dx, y + dy), text, font=font, fill=(0, 0, 0, 255))
    draw.text((x, y), text, font=font, fill=(255, 255, 255, 255))

    arr  = np.array(canvas)
    rgb  = arr[:, :, :3]
    mask = arr[:, :, 3].astype("float32") / 255.0

    txt_clip = (
        ImageClip(rgb)
        .with_mask(ImageClip(mask, is_mask=True))
        .with_duration(dur)
    )
    return CompositeVideoClip([bg, txt_clip], size=(W, H))


# ─── Auto-open helper ─────────────────────────────────────────────────────────

def _open_video(path: Path) -> None:
    log.info("👀  Opening video for preview: %s", path.name)
    try:
        system = platform.system()
        if system == "Windows":
            os.startfile(str(path))
        elif system == "Darwin":
            subprocess.run(["open", str(path)], check=False)
        else:
            subprocess.run(["xdg-open", str(path)], check=False)
    except Exception as e:
        log.warning("Could not auto-open video: %s", e)


# ─── Main assembly entry point ────────────────────────────────────────────────

def assemble_video(
    script: dict,
    video_paths: dict[str, Path],
    voice_paths: dict[str, Path],
    bgm_path: Path,
) -> Path:
    """
    Assemble the final video from all generated assets.

    Parameters
    ----------
    script      : validated script dict (from script_gen)
    video_paths : scene_id → animated .mp4 clip path
    voice_paths : scene_id → TTS voiceover .mp3 path
    bgm_path    : path to bgm.mp3

    Returns
    -------
    Path to the exported final .mp4
    """
    log.info("✂️  Assembling final video…")
    font_path = _find_hindi_font()

    # Ordered scene IDs
    scene_ids: list[str] = (
        [f"scene_{s['scene_number']}" for s in script["scenes"]]
        + ["scene_ending"]
    )

    # Subtitle text per scene
    sub_map: dict[str, str] = {
        f"scene_{s['scene_number']}": s["voiceover_hindi"]
        for s in script["scenes"]
    }
    sub_map["scene_ending"] = script["ending_reveal"]["voiceover_hindi"]

    # ── Build each scene clip ─────────────────────────────────────────────────
    scene_clips: list = []
    for sid in scene_ids:
        vp = video_paths.get(sid)
        if not vp or not vp.exists():
            log.warning("⚠️  Missing video for %s — skipping", sid)
            continue
        ap   = voice_paths.get(sid)
        text = sub_map.get(sid, "")
        log.info("✂️  Building clip for %s…", sid)
        try:
            scene_clips.append(_build_scene_clip(sid, vp, ap, text, font_path))
        except Exception as exc:
            log.error("❌  Failed to build %s: %s", sid, exc)

    if not scene_clips:
        raise RuntimeError("No scene clips built — cannot assemble video")

    # ── CTA card ──────────────────────────────────────────────────────────────
    log.info("✂️  Building CTA card…")
    scene_clips.append(_make_cta_card(font_path))

    # ── Concatenate ───────────────────────────────────────────────────────────
    log.info("✂️  Concatenating %d clips…", len(scene_clips))
    final = concatenate_videoclips(scene_clips, method="compose")

    # ── BGM: loop → quieten → mix ─────────────────────────────────────────────
    if bgm_path.exists():
        log.info(
            "🎵  Mixing BGM at %.0f%% volume, looped to %.1fs…",
            BGM_VOLUME * 100, final.duration,
        )
        bgm      = AudioFileClip(str(bgm_path))
        bgm_loop = bgm.with_effects([AudioLoop(duration=final.duration)])
        bgm_soft = bgm_loop.with_effects([MultiplyVolume(BGM_VOLUME)])

        final_audio = (
            CompositeAudioClip([final.audio, bgm_soft])
            if final.audio is not None
            else bgm_soft
        )
        final = final.with_audio(final_audio)
    else:
        log.warning("bgm.mp3 not found — exporting without background music")

    # ── 90-second ceiling ─────────────────────────────────────────────────────
    if final.duration > MAX_DURATION_SEC:
        log.warning(
            "⚠️  Video %.1fs exceeds %ds limit — truncating",
            final.duration, MAX_DURATION_SEC,
        )
        final = final.subclipped(0, MAX_DURATION_SEC)

    log.info(
        "📐  Final: %.1fs  |  %dx%d  |  %dfps",
        final.duration, VIDEO_WIDTH, VIDEO_HEIGHT, VIDEO_FPS,
    )

    # ── Export ────────────────────────────────────────────────────────────────
    timestamp   = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_path = FINAL_DIR / f"video_{timestamp}.mp4"
    temp_audio  = str(FINAL_DIR / "temp_audio.aac")

    log.info("🚀  Exporting → %s …", output_path.name)
    final.write_videofile(
        str(output_path),
        fps=VIDEO_FPS,
        codec="libx264",
        audio_codec="aac",
        temp_audiofile=temp_audio,
        remove_temp=True,
        preset="medium",
        ffmpeg_params=[
            "-crf",      "23",
            "-pix_fmt",  "yuv420p",   # required for Instagram / YouTube compat
        ],
        logger=None,                  # suppress moviepy per-chunk progress spam
    )

    # ── Save output path ──────────────────────────────────────────────────────
    progress = load_progress()
    progress["final_video"] = str(output_path)
    save_progress(progress)

    log.info(
        "✅  Export complete: %s  (%.1f MB)",
        output_path.name,
        output_path.stat().st_size / 1_048_576,
    )

    _open_video(output_path)
    return output_path


# ─── CLI helper ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    progress = load_progress()
    for key in ("script", "videos", "voices"):
        if key not in progress:
            print(f"❌  '{key}' missing from progress.json — run previous steps first.")
            raise SystemExit(1)

    vids   = {k: Path(v) for k, v in progress["videos"].items()}
    voices = {k: Path(v) for k, v in progress["voices"].items()}

    out = assemble_video(progress["script"], vids, voices, BGM_PATH)
    print(f"\n✅  Final video: {out}")
