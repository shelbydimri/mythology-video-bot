"""
STEP 4 — Voice + Music Generation

Runs TWO top-level tasks in parallel inside a single aiohttp session:

  A) Hindi TTS voiceover — one call per scene
     POST /v1/text-to-speech/{voice_id}
     Model  : eleven_multilingual_v2
     Voice  : auto-selected — calls GET /v1/voices first and scores each
              voice for Hindi / Indian / male / deep attributes.
              Falls back to ELEVENLABS_VOICE_ID from config if none qualify.
     Output : output/scenes/scene_N_voice.mp3

  B) Background music — exactly ONE call for the full video
     POST /v1/sound-generation
     Output : output/bgm.mp3

Both tasks are launched with asyncio.gather() so TTS generation and BGM
generation run concurrently and do not wait on each other.
"""

import asyncio
import aiohttp
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

from config import (
    ELEVENLABS_API_KEY,
    ELEVENLABS_BASE_URL,
    ELEVENLABS_TTS_MODEL,
    ELEVENLABS_VOICE_ID,      # hard-coded fallback
    ELEVENLABS_BGM_DURATION,
    ELEVENLABS_BGM_INFLUENCE,
    ELEVENLABS_BGM_PROMPT,
    RETRY_ATTEMPTS,
    RETRY_DELAY,
    SCENES_DIR,
    BGM_PATH,
    load_progress,
    save_progress,
    get_logger,
)

log = get_logger("voice_gen")

# ─── Voice settings ───────────────────────────────────────────────────────────

# Tuned for dramatic third-person mythology narration:
#   stability    low-ish  → allows natural emotional variation between sentences
#   style        medium   → expressive without becoming theatrical/over-acted
#   speaker_boost True    → crisper consonants; important for Hindi clarity
VOICE_SETTINGS: dict = {
    "stability": 0.55,
    "similarity_boost": 0.85,
    "style": 0.65,
    "use_speaker_boost": True,
}

# Max concurrent TTS calls.  ElevenLabs free/starter tiers allow 2 concurrent;
# Creator+ tiers allow more.  3 is a safe middle ground.
TTS_MAX_CONCURRENT = 3


# ─── Voice selection ──────────────────────────────────────────────────────────

def _score_voice(voice: dict) -> int:
    """
    Score a voice entry from GET /v1/voices for suitability as a
    deep male Hindi narrator.

    Scoring rubric (additive):
      +5  "hindi"    anywhere in labels or name  ← strongest signal
      +3  "indian"   anywhere in labels or name
      +3  "male"     in labels
      +2  "deep"     in labels or description
      +2  "dramatic" in labels or description
      +1  "narration" / "narrator" in labels
      +1  "middle-aged" / "old" / "mature" in labels  (mature timbre)

    Any voice scoring > 0 beats the default.  The highest scorer wins.
    """
    labels = voice.get("labels", {})
    blob = " ".join([
        " ".join(str(v) for v in labels.values()),
        voice.get("name", ""),
        voice.get("description", "") or "",
    ]).lower()

    score = 0
    score += 5 if "hindi"    in blob else 0
    score += 3 if "indian"   in blob else 0
    score += 3 if "male"     in blob else 0
    score += 2 if "deep"     in blob else 0
    score += 2 if "dramatic" in blob else 0
    score += 1 if ("narration" in blob or "narrator" in blob) else 0
    score += 1 if ("middle-aged" in blob or "old" in blob or "mature" in blob) else 0
    return score


async def _select_best_hindi_voice(session: aiohttp.ClientSession) -> str:
    """
    Call GET /v1/voices, score every voice, and return the ID of the
    best-scoring deep male Hindi voice.

    Falls back to ELEVENLABS_VOICE_ID (config.py) if:
      - the API call fails, or
      - no voice scores > 0
    """
    try:
        async with session.get(
            f"{ELEVENLABS_BASE_URL}/voices",
            headers={"xi-api-key": ELEVENLABS_API_KEY},
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            resp.raise_for_status()
            data = await resp.json()

        voices = data.get("voices", [])
        if not voices:
            raise ValueError("Empty voices list returned")

        scored = [(voice, _score_voice(voice)) for voice in voices]
        scored.sort(key=lambda x: x[1], reverse=True)

        best_voice, best_score = scored[0]
        if best_score > 0:
            vid  = best_voice["voice_id"]
            name = best_voice.get("name", "unknown")
            log.info(
                "🎙️  Selected voice: '%s' (id=%s, score=%d)",
                name, vid, best_score,
            )
            return vid

        log.warning(
            "No Hindi/Indian/male voice found (top score=%d). "
            "Falling back to configured default: %s",
            best_score, ELEVENLABS_VOICE_ID,
        )

    except Exception as exc:
        log.warning(
            "Voice list API failed (%s). Using default voice_id: %s",
            exc, ELEVENLABS_VOICE_ID,
        )

    return ELEVENLABS_VOICE_ID


# ─── TTS helpers ──────────────────────────────────────────────────────────────

async def _call_tts(
    session: aiohttp.ClientSession,
    text: str,
    voice_id: str,
) -> bytes:
    """
    POST /v1/text-to-speech/{voice_id}
    Returns raw mp3 bytes.
    """
    payload = {
        "text": text,
        "model_id": ELEVENLABS_TTS_MODEL,
        "voice_settings": VOICE_SETTINGS,
    }
    async with session.post(
        f"{ELEVENLABS_BASE_URL}/text-to-speech/{voice_id}",
        headers={
            "xi-api-key": ELEVENLABS_API_KEY,
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
        },
        json=payload,
        timeout=aiohttp.ClientTimeout(total=60),
    ) as resp:
        resp.raise_for_status()
        return await resp.read()


async def _generate_scene_voice(
    session: aiohttp.ClientSession,
    semaphore: asyncio.Semaphore,
    scene_id: str,
    hindi_text: str,
    voice_id: str,
    dest: Path,
) -> Path:
    """
    Generate TTS for one scene's voiceover_hindi text.
    Semaphore limits concurrent ElevenLabs requests.
    Retries RETRY_ATTEMPTS times on failure.
    """
    if dest.exists():
        log.info("⏭️  %s already exists, skipping", dest.name)
        return dest

    last_exc: Exception | None = None
    for attempt in range(1, RETRY_ATTEMPTS + 1):
        try:
            async with semaphore:
                log.info(
                    "🎙️  Generating voiceover for %s (attempt %d/%d)…",
                    scene_id, attempt, RETRY_ATTEMPTS,
                )
                audio_bytes = await _call_tts(session, hindi_text, voice_id)

            dest.write_bytes(audio_bytes)
            log.info("✅  Saved %s  (%d KB)", dest.name, len(audio_bytes) // 1024)
            return dest

        except Exception as exc:
            log.warning(
                "Attempt %d/%d failed for %s: %s",
                attempt, RETRY_ATTEMPTS, scene_id, exc,
            )
            last_exc = exc
            if attempt < RETRY_ATTEMPTS:
                await asyncio.sleep(RETRY_DELAY)

    raise RuntimeError(
        f"All {RETRY_ATTEMPTS} TTS attempts failed for {scene_id}"
    ) from last_exc


async def _generate_all_voices(
    session: aiohttp.ClientSession,
    script: dict,
    voice_id: str,
    already_done: dict[str, str],
) -> dict[str, Path]:
    """
    Spin up one TTS task per scene (+ ending_reveal), run them in parallel
    under TTS_MAX_CONCURRENT semaphore.  Returns scene_id → Path mapping.
    """
    semaphore = asyncio.Semaphore(TTS_MAX_CONCURRENT)
    work: list[tuple[str, str, Path]] = []   # (scene_id, text, dest)

    for scene in script["scenes"]:
        n   = scene["scene_number"]
        sid = f"scene_{n}"
        dest = SCENES_DIR / f"{sid}_voice.mp3"
        if sid in already_done and dest.exists():
            log.info("⏭️  %s already done, skipping", sid)
            continue
        work.append((sid, scene["voiceover_hindi"], dest))

    # Ending reveal CTA voiceover
    er_sid  = "scene_ending"
    er_dest = SCENES_DIR / f"{er_sid}_voice.mp3"
    if er_sid not in already_done or not er_dest.exists():
        work.append((er_sid, script["ending_reveal"]["voiceover_hindi"], er_dest))
    else:
        log.info("⏭️  %s already done, skipping", er_sid)

    tasks = [
        _generate_scene_voice(session, semaphore, sid, text, voice_id, dest)
        for sid, text, dest in work
    ]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    voice_paths: dict[str, Path] = {
        k: Path(v) for k, v in already_done.items()
    }
    for (sid, _, _), result in zip(work, results):
        if isinstance(result, Exception):
            log.error("❌  TTS FAILED for %s: %s", sid, result)
        else:
            voice_paths[sid] = result

    return voice_paths


# ─── BGM helper ───────────────────────────────────────────────────────────────

async def _generate_bgm(
    session: aiohttp.ClientSession,
    dest: Path,
) -> Path:
    """
    POST /v1/sound-generation to produce one loopable BGM track.
    Returns the path to the saved mp3.
    """
    if dest.exists():
        log.info("⏭️  bgm.mp3 already exists, skipping")
        return dest

    last_exc: Exception | None = None
    for attempt in range(1, RETRY_ATTEMPTS + 1):
        try:
            log.info(
                "🎵  Generating background music (attempt %d/%d)…",
                attempt, RETRY_ATTEMPTS,
            )
            payload = {
                "text":             ELEVENLABS_BGM_PROMPT,
                "duration_seconds": ELEVENLABS_BGM_DURATION,
                "prompt_influence": ELEVENLABS_BGM_INFLUENCE,
            }
            async with session.post(
                f"{ELEVENLABS_BASE_URL}/sound-generation",
                headers={
                    "xi-api-key": ELEVENLABS_API_KEY,
                    "Content-Type": "application/json",
                    "Accept": "audio/mpeg",
                },
                json=payload,
                timeout=aiohttp.ClientTimeout(total=90),
            ) as resp:
                resp.raise_for_status()
                audio_bytes = await resp.read()

            dest.write_bytes(audio_bytes)
            log.info(
                "✅  Saved bgm.mp3  (%d KB)", len(audio_bytes) // 1024
            )
            return dest

        except Exception as exc:
            log.warning(
                "BGM attempt %d/%d failed: %s", attempt, RETRY_ATTEMPTS, exc
            )
            last_exc = exc
            if attempt < RETRY_ATTEMPTS:
                await asyncio.sleep(RETRY_DELAY)

    raise RuntimeError(
        f"All {RETRY_ATTEMPTS} BGM attempts failed"
    ) from last_exc


# ─── Public entry point ───────────────────────────────────────────────────────

async def generate_voice_and_music(
    script: dict,
) -> tuple[dict[str, Path], Path]:
    """
    Run TTS (all scenes) and BGM generation in parallel.

    Returns:
        (voice_paths, bgm_path)
        voice_paths : dict  scene_id → Path to scene_N_voice.mp3
        bgm_path    : Path  to output/bgm.mp3

    Saves progress to progress.json["voices"] and progress.json["bgm"].
    Partial TTS failures are tolerated — BGM failure raises immediately
    because the assembler requires it.
    """
    progress      = load_progress()
    already_voices: dict[str, str] = progress.get("voices", {})
    bgm_done: bool = progress.get("bgm_done", False) and BGM_PATH.exists()

    connector = aiohttp.TCPConnector(limit=10)
    async with aiohttp.ClientSession(connector=connector) as session:

        # ── Step 1: auto-select best Hindi voice (fast, single GET) ───────────
        cached_voice_id: str = progress.get("selected_voice_id", "")
        if cached_voice_id:
            log.info("🎙️  Using cached voice_id: %s", cached_voice_id)
            voice_id = cached_voice_id
        else:
            voice_id = await _select_best_hindi_voice(session)
            progress["selected_voice_id"] = voice_id
            save_progress(progress)

        # ── Step 2: TTS + BGM in parallel ─────────────────────────────────────
        log.info(
            "🎙️  Starting TTS for %d scenes + BGM generation in parallel…",
            len(script["scenes"]) + 1,
        )

        tts_coro = _generate_all_voices(session, script, voice_id, already_voices)
        bgm_coro = _generate_bgm(session, BGM_PATH) if not bgm_done else _noop(BGM_PATH)

        voice_paths, bgm_path = await asyncio.gather(tts_coro, bgm_coro)

    # ── Save progress ──────────────────────────────────────────────────────────
    progress["voices"]   = {sid: str(p) for sid, p in voice_paths.items()}
    progress["bgm_done"] = bgm_path.exists()
    save_progress(progress)

    total   = len(script["scenes"]) + 1   # scenes + ending
    success = sum(1 for p in voice_paths.values() if p.exists())
    log.info(
        "🎙️  Voice generation complete — %d/%d scenes succeeded",
        success, total,
    )
    log.info("🎵  BGM: %s", "✅ ready" if bgm_path.exists() else "❌ missing")

    return voice_paths, bgm_path


async def _noop(path: Path) -> Path:
    """Used when BGM already exists — skips generation and returns the path."""
    return path


# ─── CLI helper ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    progress = load_progress()

    if "script" not in progress:
        print("❌ No script in progress.json — run script_gen.py first.")
        raise SystemExit(1)

    voices, bgm = asyncio.run(generate_voice_and_music(progress["script"]))

    print("\nVoiceover files:")
    for sid, path in sorted(voices.items()):
        status = "✅" if path.exists() else "❌ (missing)"
        print(f"  {status}  {sid}: {path}")
    bgm_status = "✅" if bgm.exists() else "❌ (missing)"
    print(f"\nBGM: {bgm_status}  {bgm}")
