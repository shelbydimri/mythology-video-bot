"""Create placeholder images for testing video_gen"""
from PIL import Image, ImageDraw
import os

os.makedirs('output/scenes', exist_ok=True)

# Create placeholder images for testing
scenes = ['scene_1', 'scene_2', 'scene_3']

for scene in scenes:
    # Create 1024x1792 image with gradient background
    img = Image.new('RGB', (1024, 1792), color=(20, 20, 40))
    draw = ImageDraw.Draw(img)

    # Add text label
    text = f"{scene}\nTest Image"
    draw.text((400, 800), text, fill=(255, 255, 255))

    # Save
    path = f"output/scenes/{scene}_image.png"
    img.save(path)
    print(f"✅ Created: {path}")

print("\n" + "=" * 60)
print("STEP 2 OUTPUT: IMAGE GENERATION (Mock)")
print("=" * 60)
print("✅ scene_1_image.png - created (1024x1792)")
print("✅ scene_2_image.png - created (1024x1792)")
print("✅ scene_3_image.png - created (1024x1792)")
print("\nImage IDs from progress.json:")
print("  scene_1 → test-image-id-001")
print("  scene_2 → test-image-id-002")
print("  scene_3 → test-image-id-003")
print("\n✅ Step 2 complete - Ready for video generation")
