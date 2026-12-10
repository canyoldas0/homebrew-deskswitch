"""Generate app icons (icon.ico for Windows, icon.png for macOS) into the given folder."""
import sys
from pathlib import Path

from PIL import Image, ImageDraw

out = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
out.mkdir(parents=True, exist_ok=True)
img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle((8, 8, 248, 248), radius=48, fill="#1f2937")
d.rounded_rectangle((44, 64, 212, 164), radius=12, outline="#2fbf71", width=16)
d.rectangle((112, 164, 144, 196), fill="#2fbf71")
d.rounded_rectangle((84, 192, 172, 206), radius=6, fill="#2fbf71")
img.save(out / "icon.ico", sizes=[(16, 16), (32, 32), (48, 48), (256, 256)])
img.save(out / "icon.png")
print("icons written to", out)
