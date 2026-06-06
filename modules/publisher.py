"""
STEP 6 — Publisher (Manual Upload Mode)

For the demo, YouTube and Instagram upload is done manually.
This module:
  1. Opens the final video for immediate preview
  2. Prints a formatted terminal card with everything needed
     for manual upload — path, title, description, hashtags.
"""

import os
import sys
import platform
import subprocess
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from config import get_logger

log = get_logger("publisher")

# ── Terminal encoding detection ───────────────────────────────────────────────
# Use Unicode box-drawing chars when stdout supports them (VS Code terminal,
# Windows Terminal, Linux/macOS).  Fall back to plain ASCII (+, -, |) for
# legacy Windows cmd / PowerShell with cp1252 codepage.

def _stdout_supports_unicode() -> bool:
    try:
        enc = getattr(sys.stdout, "encoding", "") or ""
        return enc.lower().replace("-", "") in ("utf8", "utf16", "utf32")
    except Exception:
        return False

if _stdout_supports_unicode():
    _TL, _TR = "╔", "╗"
    _BL, _BR = "╚", "╝"
    _H,  _V  = "═", "║"
    _ML, _MR = "╠", "╣"
else:                           # ASCII fallback — works in any terminal
    _TL, _TR = "+", "+"
    _BL, _BR = "+", "+"
    _H,  _V  = "-", "|"
    _ML, _MR = "+", "+"

_W = 58          # inner width (between the side chars)


def _box_top()  -> str: return f"{_TL}{_H * _W}{_TR}"
def _box_mid()  -> str: return f"{_ML}{_H * _W}{_MR}"
def _box_bot()  -> str: return f"{_BL}{_H * _W}{_BR}"
def _box_blank()-> str: return f"{_V}{' ' * _W}{_V}"

def _box_line(text: str, pad: int = 2) -> str:
    """Left-padded line that fits inside the box, truncated if too long."""
    inner   = " " * pad + text
    # Clip to box width; pad the right side
    visible = inner[: _W]
    return f"{_V}{visible:<{_W}}{_V}"

def _box_wrap(label: str, text: str, pad: int = 2, indent: int = 4) -> list[str]:
    """
    Wrap a long string across multiple box lines.
    First line is prefixed with `label`; continuation lines are indented.
    """
    max_first = _W - pad - len(label)
    max_rest  = _W - indent

    lines: list[str] = []
    remaining = text

    # First chunk (with label)
    chunk, remaining = remaining[:max_first], remaining[max_first:]
    lines.append(_box_line(label + chunk, pad=pad))

    # Continuation chunks
    while remaining:
        chunk, remaining = remaining[:max_rest], remaining[max_rest:]
        lines.append(_box_line(" " * (indent - pad) + chunk, pad=pad))

    return lines


def _open_video(path: Path) -> None:
    """Open the exported video in the OS default player."""
    try:
        system = platform.system()
        if system == "Windows":
            os.startfile(str(path))
        elif system == "Darwin":
            subprocess.run(["open", str(path)], check=False)
        else:
            subprocess.run(["xdg-open", str(path)], check=False)
        log.info("Opened video for preview: %s", path.name)
    except Exception as e:
        log.warning("Could not auto-open video: %s", e)


def show_upload_card(video_path: Path, script: dict) -> None:
    """
    Print a formatted terminal card with the video path and all metadata
    ready to copy-paste into YouTube Studio and Instagram.
    """
    title       = script.get("title", "")
    description = script.get("description", "")
    hashtags    = script.get("hashtags", [])
    cta         = script.get("cta", "")

    # Format hashtag string — wrap at 55 chars to stay within box
    hashtag_str  = " ".join(hashtags)
    hashtag_line = hashtag_str if len(hashtag_str) <= _W - 6 else hashtag_str

    lines: list[str] = []

    lines.append(_box_top())
    lines.append(_box_line("🎬  ChooChoo Tales — Video Ready!", pad=2))
    lines.append(_box_mid())

    lines.append(_box_blank())
    lines.append(_box_line("✅  Your video has been saved to:", pad=2))
    lines.append(_box_line(f"    {video_path.name}", pad=2))
    lines.append(_box_line(f"    {video_path.parent}", pad=2))
    lines.append(_box_blank())

    lines.append(_box_mid())
    lines.append(_box_blank())
    lines.append(_box_line("📋  Copy these for manual upload:", pad=2))
    lines.append(_box_blank())

    # Title
    lines.append(_box_line("🔤  TITLE:", pad=2))
    for l in _box_wrap("", title, pad=4, indent=4):
        lines.append(l)
    lines.append(_box_blank())

    # Description
    lines.append(_box_line("📝  DESCRIPTION:", pad=2))
    for l in _box_wrap("", description, pad=4, indent=4):
        lines.append(l)
    if cta:
        for l in _box_wrap("", cta, pad=4, indent=4):
            lines.append(l)
    lines.append(_box_blank())

    # Hashtags
    lines.append(_box_line("🏷️   HASHTAGS:", pad=2))
    # Split hashtags across lines at ~50-char chunks
    chunk_size = _W - 4
    tag_buf    = ""
    for tag in hashtags:
        test = (tag_buf + " " + tag).strip()
        if len(test) <= chunk_size:
            tag_buf = test
        else:
            if tag_buf:
                lines.append(_box_line(tag_buf, pad=4))
            tag_buf = tag
    if tag_buf:
        lines.append(_box_line(tag_buf, pad=4))
    lines.append(_box_blank())

    # Platform notes
    lines.append(_box_mid())
    lines.append(_box_blank())
    lines.append(_box_line("📺  YouTube Shorts  →  Upload as Short (< 60s)", pad=2))
    lines.append(_box_line("                       Add #Shorts to title", pad=2))
    lines.append(_box_blank())
    lines.append(_box_line("📸  Instagram Reels →  Post as Reel", pad=2))
    lines.append(_box_line("                       Add audio: Original Audio", pad=2))
    lines.append(_box_blank())
    lines.append(_box_bot())

    # Print the card — encode safely for any terminal codepage
    print()
    for line in lines:
        try:
            print(line)
        except (UnicodeEncodeError, UnicodeDecodeError):
            safe = line.encode(sys.stdout.encoding or "ascii", errors="replace").decode(
                sys.stdout.encoding or "ascii"
            )
            print(safe)
    print()


def publish(video_path: Path, script: dict) -> None:
    """
    Main entry point called by main.py after assembly.
    Opens the video and prints the upload card.
    """
    _open_video(video_path)
    show_upload_card(video_path, script)


# ─── CLI helper ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    from config import load_progress, FINAL_DIR

    progress = load_progress()

    if "script" not in progress:
        print("❌  No script in progress.json — run the pipeline first.")
        raise SystemExit(1)

    final_video = progress.get("final_video")
    if not final_video or not Path(final_video).exists():
        # Fall back to most recent file in output/final/
        candidates = sorted(FINAL_DIR.glob("video_*.mp4"))
        if not candidates:
            print("❌  No final video found — run assembler.py first.")
            raise SystemExit(1)
        final_video = str(candidates[-1])

    publish(Path(final_video), progress["script"])
