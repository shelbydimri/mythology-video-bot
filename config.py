import os
import json
import logging
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

# ─── Paths ────────────────────────────────────────────────────────────────────
BASE_DIR    = Path(__file__).parent
OUTPUT_DIR  = BASE_DIR / "output"
SCENES_DIR  = OUTPUT_DIR / "scenes"
FINAL_DIR   = OUTPUT_DIR / "final"
BGM_PATH    = OUTPUT_DIR / "bgm.mp3"
PROGRESS_FILE = OUTPUT_DIR / "progress.json"
LOG_FILE    = OUTPUT_DIR / "pipeline.log"

for _dir in (SCENES_DIR, FINAL_DIR):
    _dir.mkdir(parents=True, exist_ok=True)

# ─── API Keys ─────────────────────────────────────────────────────────────────
ANTHROPIC_API_KEY           = os.getenv("ANTHROPIC_API_KEY", "")
LEONARDO_API_KEY            = os.getenv("LEONARDO_API_KEY", "")
ELEVENLABS_API_KEY          = os.getenv("ELEVENLABS_API_KEY", "")
YOUTUBE_CLIENT_SECRET_JSON  = os.getenv("YOUTUBE_CLIENT_SECRET_JSON", "")
INSTAGRAM_ACCESS_TOKEN      = os.getenv("INSTAGRAM_ACCESS_TOKEN", "")
INSTAGRAM_ACCOUNT_ID        = os.getenv("INSTAGRAM_ACCOUNT_ID", "")

# ─── Anthropic / Claude ───────────────────────────────────────────────────────
# claude-sonnet-4-6 is the current alias for claude-sonnet-4-20250514
ANTHROPIC_MODEL      = "claude-sonnet-4-6"
ANTHROPIC_MAX_TOKENS = 8192

# ─── Leonardo.ai ──────────────────────────────────────────────────────────────
LEONARDO_BASE_URL        = "https://cloud.leonardo.ai/api/rest/v1"
LEONARDO_IMAGE_MODEL_ID  = "aa77f04e-3eec-4034-9c07-d0f619684628"  # Leonardo Kino XL
LEONARDO_IMAGE_WIDTH     = 1024
LEONARDO_IMAGE_HEIGHT    = 1792   # 9:16 portrait; falls back to 1536 if rejected
LEONARDO_NUM_IMAGES      = 1
LEONARDO_GUIDANCE_SCALE  = 10
LEONARDO_INFERENCE_STEPS = 40
LEONARDO_GENERATION_WAIT = 60   # seconds between sequential submissions (rate-limit safety)
LEONARDO_VIDEO_DURATION  = 5    # seconds per clip
LEONARDO_POLL_INTERVAL   = 15   # seconds between status polls
LEONARDO_POLL_MAX_WAIT   = 600  # seconds before giving up

# ─── ElevenLabs ───────────────────────────────────────────────────────────────
ELEVENLABS_BASE_URL      = "https://api.elevenlabs.io/v1"
ELEVENLABS_TTS_MODEL     = "eleven_multilingual_v2"
# Deep dramatic male Hindi voice — Mohan (multilingual deep male)
ELEVENLABS_VOICE_ID      = "TxGEqnHWrfWFTfGW9XjX"
ELEVENLABS_BGM_DURATION  = 22   # seconds
ELEVENLABS_BGM_INFLUENCE = 0.7
ELEVENLABS_BGM_PROMPT    = (
    "Atmospheric Indian classical background music, slow tabla rhythm, "
    "sitar melody, devotional mood, cinematic, no vocals, loopable"
)

# ─── Video Assembly ───────────────────────────────────────────────────────────
VIDEO_WIDTH      = 1080
VIDEO_HEIGHT     = 1920
VIDEO_FPS        = 30
BGM_VOLUME       = 0.08
MAX_DURATION_SEC = 90
CTA_TEXT         = "🚩 ChooChoo Tales को फॉलो करें"
CTA_DURATION_SEC = 3

SUBTITLE_FONT_SIZE  = 52
SUBTITLE_COLOR      = "white"
SUBTITLE_OUTLINE    = "black"
SUBTITLE_OUTLINE_PX = 3
# Bottom third: subtitle Y position as fraction from top
SUBTITLE_Y_FRACTION = 0.72

# ─── Pipeline ─────────────────────────────────────────────────────────────────
RETRY_ATTEMPTS = 3
RETRY_DELAY    = 5  # seconds

# ─── YouTube ──────────────────────────────────────────────────────────────────
YOUTUBE_SCOPES    = ["https://www.googleapis.com/auth/youtube.upload"]
YOUTUBE_TOKEN_FILE = BASE_DIR / "token.json"
YOUTUBE_CATEGORY_ENTERTAINMENT = "24"

# ─── Progress helpers ─────────────────────────────────────────────────────────
def load_progress() -> dict:
    if PROGRESS_FILE.exists():
        with open(PROGRESS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}

def save_progress(data: dict) -> None:
    with open(PROGRESS_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

# ─── Logging ──────────────────────────────────────────────────────────────────
def get_logger(name: str) -> logging.Logger:
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger
    logger.setLevel(logging.DEBUG)

    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s — %(message)s",
                             datefmt="%H:%M:%S")
    ch = logging.StreamHandler()
    ch.setLevel(logging.INFO)
    ch.setFormatter(fmt)

    fh = logging.FileHandler(LOG_FILE, encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(fmt)

    logger.addHandler(ch)
    logger.addHandler(fh)
    return logger
