#!/usr/bin/env python3
"""Test video generation for scene_1 only"""
import asyncio
import json
from pathlib import Path
from modules.video_gen import generate_videos
from config import load_progress

progress = load_progress()
script = progress['script']
images = progress['images']

# Create a test script with only scene_1
test_script = {
    'title': script['title'],
    'scenes': [script['scenes'][0]],
    'ending_reveal': script['ending_reveal']
}

print("Testing scene_1 video generation...")
print("Scene:", test_script['scenes'][0]['scene_title'])
print("Generating...")
print("")

paths = asyncio.run(generate_videos(test_script, images))
for sid, p in sorted(paths.items()):
    if p.exists():
        size_mb = p.stat().st_size / (1024*1024)
        print("SUCCESS:", sid, "->", p.name, f"({size_mb:.2f} MB)")
    else:
        print("MISSING:", sid)
