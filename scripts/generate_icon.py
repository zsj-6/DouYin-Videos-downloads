"""Generate a crisp multi-size Windows .ico and .png icon for the Desktop GUI."""

from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"


def generate_icons() -> tuple[Path, Path]:
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded square gradient-like layered badge
    margin = 12
    radius = 54
    draw.rounded_rectangle(
        [margin, margin, size - margin, size - margin],
        radius=radius,
        fill=(37, 99, 235, 255),
    )
    draw.rounded_rectangle(
        [margin + 6, margin + 6, size - margin - 6, size - margin - 6],
        radius=radius - 4,
        outline=(147, 197, 253, 110),
        width=4,
    )

    # White play triangle on upper-center
    play_points = [(96, 68), (96, 148), (170, 108)]
    draw.polygon(play_points, fill=(255, 255, 255, 245))

    # White download tray/arrow bar at bottom
    draw.rounded_rectangle([72, 174, 184, 192], radius=8, fill=(255, 255, 255, 245))
    draw.rounded_rectangle([118, 138, 138, 172], radius=4, fill=(191, 219, 254, 255))

    STATIC_DIR.mkdir(parents=True, exist_ok=True)
    png_path = STATIC_DIR / "app.png"
    ico_path = STATIC_DIR / "app.ico"
    img.save(png_path, format="PNG")
    img.save(ico_path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return ico_path, png_path


if __name__ == "__main__":
    ico, png = generate_icons()
    print(f"Generated: {ico} & {png}")
