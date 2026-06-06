"""
STEP 1 — Script Generation
Calls Claude (claude-sonnet-4-6) to produce a structured JSON mythology script.
Uses the official Anthropic Python SDK with AsyncAnthropic for async compatibility.
"""

import json
import asyncio
import anthropic

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

from config import (
    ANTHROPIC_API_KEY,
    ANTHROPIC_MODEL,
    ANTHROPIC_MAX_TOKENS,
    RETRY_ATTEMPTS,
    RETRY_DELAY,
    save_progress,
    load_progress,
    get_logger,
)

log = get_logger("script_gen")

# ─── Prompts ──────────────────────────────────────────────────────────────────

SYSTEM_PROMPT = """You are an expert Indian mythology storyteller creating scripts for
YouTube Shorts and Instagram Reels for a channel called ChooChoo Tales.
Your narration style is dramatic, devotional, and cinematic.
You write in pure third-person narration — no dialogues, no character speech.
Always output valid JSON only. No extra text.

CRITICAL RULE FOR image_prompt — read carefully:
Each image_prompt MUST describe the EXACT ACTION happening in that specific scene moment.
It must NOT be a generic mythology illustration.

image_prompt FORMAT (follow this exactly):
1. START with the specific action: who is doing what RIGHT NOW in this scene
2. NAME every character visible in the frame
3. DESCRIBE exactly what each character is doing (gestures, posture, movement)
4. DESCRIBE the emotion visible on their face (eyes, expression)
5. DESCRIBE what is in the background (specific environment details)
6. END with the style tags

BAD image_prompt (NEVER write like this — too vague):
"Hindu mythology scene, forest, archer, dramatic lighting, 9:16"

GOOD image_prompt (ALWAYS write like this — scene specific):
"Young tribal boy Eklavya alone in dense jungle at dusk, kneeling reverently
before a hand-sculpted clay statue of guru Dronacharya, both hands folded in
prayer, eyes filled with tears of devotion and fierce determination, the clay
idol glowing with a faint golden divine light, ancient tall trees and fireflies
visible in background, no other people present, cinematic Indian mythology oil
painting style, ultra detailed, dramatic lighting, 9:16"

Every single scene must have this level of specificity.
If the scene shows a confrontation — show the exact expressions.
If the scene shows a sacrifice — show the exact moment.
If the scene shows a divine event — show exactly what the character sees."""

USER_PROMPT_TEMPLATE = """Create a complete mythology video script about: {topic}

Rules:
- Total scenes: 8 to 11 regular scenes + 1 ending_reveal scene
- Each scene's voiceover_hindi: maximum 2 short dramatic sentences, 6–8 seconds when spoken aloud
- Pure third-person narration only — absolutely no character dialogues or direct speech
- Build tension progressively — each scene must raise the stakes
- Ending reveal must contain a twist or identity revelation
- Camera motions must alternate — never repeat the same motion more than twice in a row
- image_prompt must always end with: "Hindu mythology cinematic art, dramatic lighting, ultra detailed, 9:16"
- CTA is always exactly: "🚩 ऐसी ही अद्भुत सनातन कथाओं के लिए ChooChoo Tales को फॉलो करें।"

Output this exact JSON structure and nothing else:
{{
  "title": "video title in Hindi + English",
  "description": "YouTube/Instagram description in Hindi, 2–3 lines",
  "hashtags": ["#Shorts", "#HinduMythology", "#ChooChooTales"],
  "scenes": [
    {{
      "scene_number": 1,
      "scene_title": "scene name in English",
      "image_prompt": "EXACT ACTION: [who] [doing what] [emotion on face] [what is visible in background], cinematic Indian mythology oil painting style, ultra detailed, dramatic lighting, 9:16",
      "video_prompt": "one sentence camera movement description in English",
      "voiceover_hindi": "1–2 dramatic Hindi sentences. Pure narration only.",
      "camera_motion": "dolly_in"
    }}
  ],
  "IMPORTANT — camera_motion STRICT RULE": "ONLY these 3 exact values are allowed for camera_motion: dolly_in, dolly_out, pan_right. Never use tilt_up, tilt_down, zoom, or any other value.",
  "ending_reveal": {{
    "scene_title": "Ending Reveal",
    "image_prompt": "final reveal image prompt in English … Hindu mythology cinematic art, dramatic lighting, ultra detailed, 9:16",
    "video_prompt": "cinematic transition description in English",
    "voiceover_hindi": "2 dramatic lines — first line cliffhanger, second line answer",
    "camera_motion": "dolly_in"
  }},
  "cta": "🚩 ऐसी ही अद्भुत सनातन कथाओं के लिए ChooChoo Tales को फॉलो करें।"
}}"""


# ─── Normalization & Validation ───────────────────────────────────────────────

# Maps any motion the model might hallucinate to our 3 allowed values
_MOTION_ALIASES: dict[str, str] = {
    "zoom_in":   "dolly_in",
    "zoom_out":  "dolly_out",
    "tilt_up":   "dolly_in",
    "tilt_down": "dolly_out",
    "pan_left":  "pan_right",
    "track_in":  "dolly_in",
    "track_out": "dolly_out",
    "crane_up":  "dolly_in",
    "crane_down":"dolly_out",
}

def _normalize_motions(script: dict) -> None:
    """Replace any unrecognised camera_motion with the closest valid value in-place."""
    valid = {"dolly_in", "dolly_out", "pan_right"}
    for scene in script.get("scenes", []):
        m = scene.get("camera_motion", "")
        if m not in valid:
            replacement = _MOTION_ALIASES.get(m, "pan_right")
            log.warning("Normalising camera_motion '%s' → '%s'", m, replacement)
            scene["camera_motion"] = replacement
    er = script.get("ending_reveal", {})
    m = er.get("camera_motion", "")
    if m not in valid:
        replacement = _MOTION_ALIASES.get(m, "dolly_in")
        log.warning("Normalising ending_reveal camera_motion '%s' → '%s'", m, replacement)
        er["camera_motion"] = replacement


def _validate_script(script: dict) -> None:
    """Raises ValueError with a clear message if the script structure is invalid."""
    required_top = {"title", "description", "hashtags", "scenes", "ending_reveal", "cta"}
    missing = required_top - script.keys()
    if missing:
        raise ValueError(f"Script missing top-level keys: {missing}")

    scenes = script["scenes"]
    if not (8 <= len(scenes) <= 11):
        raise ValueError(f"Expected 8–11 scenes, got {len(scenes)}")

    required_scene = {
        "scene_number", "scene_title", "image_prompt",
        "video_prompt", "voiceover_hindi", "camera_motion",
    }
    valid_motions = {"dolly_in", "dolly_out", "pan_right"}
    prev_motions: list[str] = []

    for i, scene in enumerate(scenes, 1):
        missing_s = required_scene - scene.keys()
        if missing_s:
            raise ValueError(f"Scene {i} missing keys: {missing_s}")

        motion = scene["camera_motion"]
        if motion not in valid_motions:
            raise ValueError(f"Scene {i} has invalid camera_motion '{motion}'")

        prev_motions.append(motion)
        if len(prev_motions) >= 3 and prev_motions[-3] == prev_motions[-2] == prev_motions[-1]:
            raise ValueError(
                f"Camera motion '{motion}' repeated 3× in a row at scene {i}"
            )
        if "9:16" not in scene["image_prompt"]:
            raise ValueError(f"Scene {i} image_prompt missing '9:16' aspect ratio marker")

    er = script["ending_reveal"]
    required_er = {"scene_title", "image_prompt", "video_prompt", "voiceover_hindi", "camera_motion"}
    missing_er = required_er - er.keys()
    if missing_er:
        raise ValueError(f"ending_reveal missing keys: {missing_er}")


# ─── API call ─────────────────────────────────────────────────────────────────

async def _call_claude(topic: str) -> dict:
    """
    Single Claude API call with application-level retry on top of the SDK's
    built-in retry (which already handles 429s and 5xx with exponential backoff).
    """
    client = anthropic.AsyncAnthropic(api_key=ANTHROPIC_API_KEY)

    last_exc: Exception | None = None
    for attempt in range(1, RETRY_ATTEMPTS + 1):
        try:
            log.debug("Claude API attempt %d/%d", attempt, RETRY_ATTEMPTS)
            response = await client.messages.create(
                model=ANTHROPIC_MODEL,
                max_tokens=ANTHROPIC_MAX_TOKENS,
                system=SYSTEM_PROMPT,
                messages=[
                    {"role": "user", "content": USER_PROMPT_TEMPLATE.format(topic=topic)}
                ],
            )
            # Extract the text block
            text = next(
                block.text for block in response.content if block.type == "text"
            )
            # Strip any accidental markdown fences the model may add
            text = text.strip()
            if text.startswith("```"):
                text = text.split("```", 2)[1]
                if text.startswith("json"):
                    text = text[4:]
                text = text.rsplit("```", 1)[0].strip()

            return json.loads(text)

        except anthropic.APIStatusError as exc:
            log.warning("Attempt %d — API error %s: %s", attempt, exc.status_code, exc.message)
            last_exc = exc
            if attempt < RETRY_ATTEMPTS:
                await asyncio.sleep(RETRY_DELAY)

        except (json.JSONDecodeError, StopIteration) as exc:
            log.warning("Attempt %d — response parse error: %s", attempt, exc)
            last_exc = exc
            if attempt < RETRY_ATTEMPTS:
                await asyncio.sleep(RETRY_DELAY)

    raise RuntimeError(f"All {RETRY_ATTEMPTS} Claude API attempts failed") from last_exc


# ─── Public entry point ───────────────────────────────────────────────────────

async def generate_script(topic: str) -> dict:
    """
    Generate and validate a mythology script. Returns the script dict.
    Saves to progress.json under key 'script' for pipeline resume support.
    """
    progress = load_progress()
    if "script" in progress:
        log.info("Resuming: script already in progress.json, skipping API call")
        return progress["script"]

    log.info("🎭 Generating script for: %s", topic)
    script = await _call_claude(topic)

    log.info("Normalising and validating script structure…")
    _normalize_motions(script)
    _validate_script(script)
    log.info("✅ Script OK — %d scenes + ending reveal", len(script["scenes"]))

    progress["script"] = script
    progress["topic"] = topic
    save_progress(progress)
    log.info("Script saved to progress.json")
    return script


# ─── CLI test helper ──────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys

    topic = " ".join(sys.argv[1:]) or "Eklavya aur Dronacharya ki kahani"
    result = asyncio.run(generate_script(topic))
    print(json.dumps(result, ensure_ascii=False, indent=2))
