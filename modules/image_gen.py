"""
STEP 2 — Image Generation
Generates one 1024×1792 (9:16) cinematic image per scene using Leonardo.ai.
All scenes are submitted in parallel; each job is then polled until COMPLETE.

Leonardo flow per image:
  1. POST /generations          → get generationId
  2. GET  /generations/{id}     → poll until status == "COMPLETE"
  3. Download image URL         → save to output/scenes/scene_N_image.png
"""

import asyncio
import aiohttp
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

from config import (
    LEONARDO_API_KEY,
    LEONARDO_BASE_URL,
    LEONARDO_IMAGE_MODEL_ID,
    LEONARDO_IMAGE_WIDTH,
    LEONARDO_IMAGE_HEIGHT,
    LEONARDO_NUM_IMAGES,
    LEONARDO_GUIDANCE_SCALE,
    LEONARDO_INFERENCE_STEPS,
    LEONARDO_GENERATION_WAIT,
    LEONARDO_POLL_INTERVAL,
    LEONARDO_POLL_MAX_WAIT,
    RETRY_ATTEMPTS,
    RETRY_DELAY,
    SCENES_DIR,
    load_progress,
    save_progress,
    get_logger,
)

log = get_logger("image_gen")

# ─── Generation settings ──────────────────────────────────────────────────────

NEGATIVE_PROMPT = (
    "cartoon, anime, illustration, flat art, comic, 3d render, photorealistic, "
    "modern clothing, western, ugly, deformed, extra limbs, watermark, text, logo"
)

PRESET_STYLE = "CINEMATIC"   # Leonardo Kino XL cinematic style


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _auth_headers() -> dict:
    return {
        "Authorization": f"Bearer {LEONARDO_API_KEY}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


async def _start_generation(session: aiohttp.ClientSession, prompt: str) -> str:
    """
    Submit one generation job to Leonardo Kino XL.
    Returns the generationId string.
    If height is rejected (>1536 limit), auto-retries at 1024×1536.
    """
    for height in (LEONARDO_IMAGE_HEIGHT, 1536):
        payload = {
            "modelId":              LEONARDO_IMAGE_MODEL_ID,
            "prompt":               prompt,
            "negative_prompt":      NEGATIVE_PROMPT,
            "width":                LEONARDO_IMAGE_WIDTH,
            "height":               height,
            "num_images":           LEONARDO_NUM_IMAGES,
            "guidance_scale":       LEONARDO_GUIDANCE_SCALE,
            "num_inference_steps":  LEONARDO_INFERENCE_STEPS,
            "alchemy":              True,
            "presetStyle":          PRESET_STYLE,
            "photoReal":            False,
        }
        async with session.post(
            f"{LEONARDO_BASE_URL}/generations",
            headers=_auth_headers(),
            json=payload,
            timeout=aiohttp.ClientTimeout(total=30),
        ) as resp:
            body = await resp.text()
            if resp.ok:
                import json as _json
                data = _json.loads(body)
                return data["sdGenerationJob"]["generationId"]
            if resp.status == 400 and "height" in body and height > 1536:
                log.warning("Height %d rejected — retrying with 1536", height)
                continue
            raise RuntimeError(f"Leonardo {resp.status}: {body[:400]}")
    raise RuntimeError("Could not submit generation even at fallback height")


async def _poll_until_complete(
    session: aiohttp.ClientSession, generation_id: str, label: str
) -> str:
    """
    Poll GET /generations/{id} every LEONARDO_POLL_INTERVAL seconds until
    status == COMPLETE. Returns the first generated image URL.
    Raises TimeoutError if LEONARDO_POLL_MAX_WAIT seconds elapse.
    """
    headers = {
        "Authorization": f"Bearer {LEONARDO_API_KEY}",
        "Accept": "application/json",
    }
    elapsed = 0
    while elapsed < LEONARDO_POLL_MAX_WAIT:
        await asyncio.sleep(LEONARDO_POLL_INTERVAL)
        elapsed += LEONARDO_POLL_INTERVAL

        async with session.get(
            f"{LEONARDO_BASE_URL}/generations/{generation_id}",
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            resp.raise_for_status()
            data = await resp.json()

        gen = data["generations_by_pk"]
        status = gen.get("status", "PENDING")

        if status == "COMPLETE":
            images = gen.get("generated_images", [])
            if not images:
                raise RuntimeError(f"{label}: COMPLETE but no images returned")
            url      = images[0]["url"]
            image_id = images[0]["id"]          # Leonardo image ID — needed by video_gen
            log.debug("%s → image URL: %s", label, url[:60] + "…")
            return url, image_id

        if status == "FAILED":
            raise RuntimeError(f"{label}: generation FAILED (id={generation_id})")

        log.debug("%s → status=%s, waited %ds…", label, status, elapsed)

    raise TimeoutError(
        f"{label}: still PENDING after {LEONARDO_POLL_MAX_WAIT}s (id={generation_id})"
    )


async def _download_image(
    session: aiohttp.ClientSession, url: str, dest: Path
) -> None:
    """Stream-download an image URL and write to dest."""
    async with session.get(
        url, timeout=aiohttp.ClientTimeout(total=60)
    ) as resp:
        resp.raise_for_status()
        dest.write_bytes(await resp.read())


# ─── Per-scene pipeline ───────────────────────────────────────────────────────

async def _generate_one_image(
    session: aiohttp.ClientSession,
    semaphore: asyncio.Semaphore,
    scene_id: str,
    prompt: str,
    dest: Path,
) -> tuple[Path, str]:
    """
    Full pipeline for a single image (submit → poll → download → save).
    Returns (dest_path, leonardo_image_id).
    Wrapped in a semaphore to limit concurrent Leonardo requests.
    Retries up to RETRY_ATTEMPTS times on any error.
    """
    if dest.exists():
        log.info("⏭️  %s already exists, skipping", dest.name)
        # image_id unknown for already-existing files; caller handles gracefully
        return dest, ""

    last_exc: Exception | None = None
    for attempt in range(1, RETRY_ATTEMPTS + 1):
        try:
            async with semaphore:
                log.info("🖼️  Generating image for %s (attempt %d/%d)…",
                         scene_id, attempt, RETRY_ATTEMPTS)
                gen_id = await _start_generation(session, prompt)
                log.debug("%s → generationId: %s", scene_id, gen_id)

            # Polling runs outside the semaphore — only submission is rate-limited.
            image_url, image_id = await _poll_until_complete(session, gen_id, scene_id)
            await _download_image(session, image_url, dest)
            log.info("✅  Saved %s (image_id=%s)", dest.name, image_id)
            return dest, image_id

        except Exception as exc:
            log.warning(
                "Attempt %d/%d failed for %s: %s",
                attempt, RETRY_ATTEMPTS, scene_id, exc,
            )
            last_exc = exc
            if attempt < RETRY_ATTEMPTS:
                await asyncio.sleep(RETRY_DELAY)

    raise RuntimeError(
        f"All {RETRY_ATTEMPTS} attempts failed for {scene_id}"
    ) from last_exc


# ─── Public entry point ───────────────────────────────────────────────────────

async def generate_images(script: dict) -> dict[str, Path]:
    """
    Generate one image per scene (regular scenes + ending_reveal) in parallel.

    Returns:
        dict mapping scene_id → Path  e.g. {"scene_1": Path("output/scenes/scene_1_image.png"), ...}

    Saves progress to progress.json["images"] so interrupted runs can resume.
    Partial failures are logged but do not abort the whole batch — successful
    images are returned and saved even if some scenes fail.
    """
    progress = load_progress()
    already_done: dict[str, str] = progress.get("images", {})

    # ── Build work list ────────────────────────────────────────────────────────
    work: list[tuple[str, str, Path]] = []   # (scene_id, prompt, dest)

    for scene in script["scenes"]:
        n = scene["scene_number"]
        sid = f"scene_{n}"
        dest = SCENES_DIR / f"{sid}_image.png"
        if sid in already_done and dest.exists():
            log.info("⏭️  %s already done (progress.json), skipping", sid)
            continue
        work.append((sid, scene["image_prompt"], dest))

    # Ending reveal
    er_sid = "scene_ending"
    er_dest = SCENES_DIR / f"{er_sid}_image.png"
    if er_sid not in already_done or not er_dest.exists():
        work.append((er_sid, script["ending_reveal"]["image_prompt"], er_dest))
    else:
        log.info("⏭️  %s already done (progress.json), skipping", er_sid)

    if not work:
        log.info("All images already generated — loading from progress.json")
        return {k: Path(v) for k, v in already_done.items()}

    log.info(
        "🖼️  Generating %d images sequentially (%ds wait between each)…",
        len(work), LEONARDO_GENERATION_WAIT,
    )

    # ── Sequential: one at a time with 60s wait between submissions ───────────
    # Rate-limit safety: Leonardo rejects burst submissions.
    image_paths: dict[str, Path] = {k: Path(v) for k, v in already_done.items()}
    already_image_ids: dict[str, str] = progress.get("image_ids", {})
    success = 0

    connector = aiohttp.TCPConnector(limit=5)
    async with aiohttp.ClientSession(connector=connector) as session:
        # Shared semaphore of 1 keeps _generate_one_image sequential too
        semaphore = asyncio.Semaphore(1)

        for i, (sid, prompt, dest) in enumerate(work):
            if i > 0:
                log.info(
                    "⏳  Waiting %ds before next submission (%d/%d)…",
                    LEONARDO_GENERATION_WAIT, i + 1, len(work),
                )
                await asyncio.sleep(LEONARDO_GENERATION_WAIT)

            try:
                dest_path, image_id = await _generate_one_image(
                    session, semaphore, sid, prompt, dest
                )
                image_paths[sid]  = dest_path
                already_done[sid] = str(dest_path)
                if image_id:
                    already_image_ids[sid] = image_id
                success += 1

                # Save after every successful image so partial runs resume cleanly
                progress["images"]    = already_done
                progress["image_ids"] = already_image_ids
                save_progress(progress)

            except Exception as exc:
                log.error("❌  Image FAILED for %s: %s", sid, exc)

    log.info("🖼️  Image generation complete — %d/%d succeeded", success, len(work))
    return image_paths


# ─── CLI helper ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import json

    progress = load_progress()
    if "script" not in progress:
        print("❌ No script found in progress.json — run script_gen.py first.")
        raise SystemExit(1)

    paths = asyncio.run(generate_images(progress["script"]))
    print("\nGenerated images:")
    for sid, path in sorted(paths.items()):
        status = "✅" if path.exists() else "❌ (missing)"
        print(f"  {status}  {sid}: {path}")
