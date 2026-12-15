"""Build the desktop app icon (PNG + multi-size ICO) from the generated artwork."""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "vibe_images" / "lexresearch-app-icon_1797154782189_a5c8729a.png"
OUT_DIR = ROOT / "desktop"
SIZES = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)]


def main() -> int:
    if not SOURCE.is_file():
        print(f"source artwork missing: {SOURCE}", file=sys.stderr)
        return 2
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    image = Image.open(SOURCE).convert("RGBA")
    if image.width != image.height:
        side = min(image.width, image.height)
        left = (image.width - side) // 2
        top = (image.height - side) // 2
        image = image.crop((left, top, left + side, top + side))
    preview = image.resize((512, 512), Image.LANCZOS)
    preview.save(OUT_DIR / "lexresearch-icon.png")
    image.save(OUT_DIR / "lexresearch.ico", format="ICO", sizes=SIZES)
    print(f"wrote {OUT_DIR / 'lexresearch.ico'} ({', '.join(f'{w}x{h}' for w, h in SIZES)})")
    print(f"wrote {OUT_DIR / 'lexresearch-icon.png'} (512x512 preview)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
