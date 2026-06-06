"""
STEP 3 — Video Generation (Leonardo.ai Motion 2.0)

Converts static scene images to animated videos using Leonardo.ai's
Motion 2.0 API with the following settings:
  Model: Motion 2.0 Fast
  Motion Control: maps from script camera_motion field
  Motion Elements: Moody Realism
  Generation Mode: Quality 720p
  Vibe/Lighting/Color: Randomize

Polling timeout: 600 seconds, interval: 15 seconds
"""

import asyncio
import aiohttp
import time
import os
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

from config import (
    LEONARDO_API_KEY,
    LEONARDO_BASE_URL,
    LEONARDO_VIDEO_DURATION,
    LEONARDO_POLL_INTERVAL,
    LEONARDO_POLL_MAX_WAIT,
    RETRY_ATTEMPTS,
    RETRY_DELAY,
    SCENES_DIR,
    load_progress,
    save_progress,
    get_logger,
)

log = get_logger("video_gen")

# ─── API key validation ───────────────────────────────────────────────────────

if not LEONARDO_API_KEY:
    raise ValueError("LEONARDO_API_KEY missing from .env file")

# ─── Motion API constants ─────────────────────────────────────────────────────

RESOLUTION = "RESOLUTION_720"
MOTION_2_0_ELEMENT_ID = "ece8c6a9-3deb-430e-8c93-4d5061b6adbf"


# ─── Leonardo API helpers ─────────────────────────────────────────────────────

async def _create_motion_job(
    session: aiohttp.ClientSession,
    image_id: str,
    video_prompt: str,
) -> str:
    """
    Create a Motion 2.0 video generation job via image-to-video endpoint.
    Returns the generation ID.
    """
    payload = {
        "imageType": "GENERATED",
        "isPublic": False,
        "resolution": RESOLUTION,
        "imageId": image_id,
        "prompt": video_prompt,
        "frameInterpolation": True,
        "promptEnhance": False,
        "elements": [
            {
                "akUUID": MOTION_2_0_ELEMENT_ID,
                "weight": 1,
            }
        ],
    }

    headers = {
        "Authorization": f"Bearer {LEONARDO_API_KEY}",
        "Content-Type": "application/json",
    }

    url = f"{LEONARDO_BASE_URL}/generations-image-to-video"

    async with session.post(url, json=payload, headers=headers) as resp:
        if resp.status != 200:
            text = await resp.text()
            raise RuntimeError(f"Video job creation failed ({resp.status}): {text}")
        data = await resp.json()
        log.info("📋  API response: %s", data)

        # Extract generation ID from nested motionVideoGenerationJob structure
        motion_job = data.get("motionVideoGenerationJob", {})
        generation_id = motion_job.get("generationId") or data.get("generationId") or data.get("id")
        if not generation_id:
            raise RuntimeError("No generation ID returned from Leonardo API")
        return generation_id


async def _poll_motion_status(
    session: aiohttp.ClientSession,
    generation_id: str,
) -> dict:
    """
    Poll generation status until complete or timeout.
    Returns the completed generation data with video URL in generated_videos[0].url
    """
    headers = {
        "Authorization": f"Bearer {LEONARDO_API_KEY}",
    }

    url = f"{LEONARDO_BASE_URL}/generations/{generation_id}"
    start_time = time.time()

    while True:
        async with session.get(url, headers=headers) as resp:
            if resp.status != 200:
                text = await resp.text()
                raise RuntimeError(f"Status check failed ({resp.status}): {text}")

            data = await resp.json()
            elapsed = time.time() - start_time

            # Extract generation data from generations_by_pk
            gen_data = data.get("generations_by_pk", {})
            status = (gen_data.get("status") or "").upper()

            if status == "COMPLETE":
                return data
            elif status == "FAILED":
                raise RuntimeError(f"Video generation failed: {gen_data.get('failureReason', 'unknown')}")
            elif status in ("PENDING", "PROCESSING"):
                if elapsed > LEONARDO_POLL_MAX_WAIT:
                    raise TimeoutError(
                        f"Generation {generation_id} exceeded {LEONARDO_POLL_MAX_WAIT}s timeout"
                    )
                await asyncio.sleep(LEONARDO_POLL_INTERVAL)
            else:
                log.warning(
                    "⚠️   Generation %s status: %s (%ds elapsed)…",
                    generation_id, status if status else "missing", int(elapsed)
                )
                if elapsed > LEONARDO_POLL_MAX_WAIT:
                    raise TimeoutError(
                        f"Generation {generation_id} exceeded {LEONARDO_POLL_MAX_WAIT}s timeout (unknown status: {status})"
                    )
                await asyncio.sleep(LEONARDO_POLL_INTERVAL)


async def _download_video(
    session: aiohttp.ClientSession,
    video_url: str,
    dest: Path,
) -> None:
    """Download video from URL and save to dest using chunked streaming."""
    async with session.get(video_url) as resp:
        if resp.status != 200:
            raise RuntimeError(f"Video download failed ({resp.status})")
        with open(dest, "wb") as f:
            async for chunk in resp.content.iter_chunked(8192):
                f.write(chunk)


# ─── Per-scene async wrapper ──────────────────────────────────────────────────

async def _generate_one_scene(
    session: aiohttp.ClientSession,
    semaphore: asyncio.Semaphore,
    scene_id: str,
    image_id: str,
    video_prompt: str,
    dest: Path,
) -> Path:
    """
    Generate one scene video via Leonardo image-to-video API.
    Semaphore limits concurrency.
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
                    "🎬  Generating video %s (attempt %d/%d)…",
                    scene_id, attempt, RETRY_ATTEMPTS,
                )

                generation_id = await _create_motion_job(session, image_id, video_prompt)
                log.info("📝  Generation job %s created, polling…", generation_id)

                job_data = await _poll_motion_status(session, generation_id)

                # Extract video URL from response
                # For motion videos, Leonardo provides motionMP4URL (the actual video)
                gen_data = job_data.get("generations_by_pk", {})
                video_url = None

                # Check generated_images for motionMP4URL (the actual video file)
                generated_images = gen_data.get("generated_images", [])
                if generated_images:
                    # motionMP4URL is the actual video, url is just the thumbnail
                    video_url = generated_images[0].get("motionMP4URL")

                if not video_url:
                    raise RuntimeError("No motionMP4URL found in completed generation")

                log.info("📥  Downloading video from %s…", video_url[:50])
                await _download_video(session, video_url, dest)

            log.info("✅  Saved %s", dest.name)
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
        f"All {RETRY_ATTEMPTS} attempts failed for {scene_id}"
    ) from last_exc


# ─── Public entry point ───────────────────────────────────────────────────────

async def generate_videos(
    script: dict,
    image_paths: dict[str, Path],
) -> dict[str, Path]:
    """
    Generate videos for all scenes using Leonardo Motion 2.0 API.

    Parameters
    ----------
    script       : validated script dict (camera_motion per scene)
    image_paths  : scene_id → Path to the static PNG from image_gen

    Returns
    -------
    dict  scene_id → Path to .mp4 video

    Saves progress to progress.json["videos"] for resume support.
    Loads image_ids from progress.json["image_ids"] to match with images.
    """
    progress = load_progress()
    already = progress.get("videos", {})
    image_ids = progress.get("image_ids", {})

    # Video prompt lookup
    video_prompt_map: dict[str, str] = {
        f"scene_{s['scene_number']}": s["video_prompt"]
        for s in script["scenes"]
    }
    video_prompt_map["scene_ending"] = script["ending_reveal"]["video_prompt"]

    all_sids = [f"scene_{s['scene_number']}" for s in script["scenes"]] + ["scene_ending"]

    # Build work list
    work: list[tuple[str, str, str, Path]] = []  # (sid, image_id, video_prompt, dest)
    for sid in all_sids:
        dest = SCENES_DIR / f"{sid}_video.mp4"
        # Check if video exists in progress AND file actually exists on disk
        if sid in already and os.path.exists(str(dest)):
            log.info("⏭️  %s already done, skipping", sid)
            continue

        image_id = image_ids.get(sid)
        if not image_id:
            log.error("❌  No image_id for %s in progress.json — skipping animation", sid)
            continue

        img_path = image_paths.get(sid)
        if not img_path or not Path(img_path).exists():
            log.error("❌  No image for %s — skipping animation", sid)
            continue

        video_prompt = video_prompt_map.get(sid, "")
        work.append((sid, image_id, video_prompt, dest))

    if not work:
        log.info("All videos already generated.")
        return {k: Path(v) for k, v in already.items()}

    log.info("🎬  Generating %d videos with Leonardo Motion 2.0…", len(work))

    semaphore = asyncio.Semaphore(2)  # Leonardo API rate limits

    async with aiohttp.ClientSession() as session:
        tasks = [
            _generate_one_scene(session, semaphore, sid, img_id, video_prompt, dest)
            for sid, img_id, video_prompt, dest in work
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)

    video_paths: dict[str, Path] = {k: Path(v) for k, v in already.items()}
    success = 0
    for (sid, _, _, _), result in zip(work, results):
        if isinstance(result, Exception):
            log.error("❌  Video FAILED for %s: %s", sid, result)
        else:
            video_paths[sid] = result
            already[sid] = str(result)
            success += 1

    progress["videos"] = already
    save_progress(progress)
    log.info("🎬  Generation complete — %d/%d succeeded", success, len(work))
    return video_paths


# ─── CLI helper ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    progress = load_progress()
    for key in ("script", "images"):
        if key not in progress:
            print(f"❌  '{key}' not in progress.json — run previous steps first.")
            raise SystemExit(1)

    imgs = progress["images"]
    paths = asyncio.run(generate_videos(progress["script"], imgs))
    print("\nGenerated videos:")
    for sid, p in sorted(paths.items()):
        print(f"  {'✅' if p.exists() else '❌'}  {sid}: {p}")
