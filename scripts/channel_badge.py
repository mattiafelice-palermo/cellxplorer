"""Shared Alpha/Beta badge artwork for Windows and the web frontend."""

from pathlib import Path

from PIL import Image, ImageDraw


LABELS = Path(__file__).with_name("icon-labels")


def build_labels() -> None:
    """Refresh the four coverage masks on Windows after a typography change.

    Check in the rendered labels so normal icon builds need no installed font
    and give identical results on different operating systems.
    """
    import os
    from PIL import ImageFont

    LABELS.mkdir(exist_ok=True)
    for text in ("ALPHA", "BETA", "A", "B"):
        font = ImageFont.truetype(str(Path(os.environ["WINDIR"]) / "Fonts" / "SegUIVar.ttf"), 160)
        # Match Classic's semibold label. Give the tiny initials extra weight.
        font.set_variation_by_axes([600 if len(text) > 1 else 680, 10])
        mask = Image.new("L", (800, 240))
        draw = ImageDraw.Draw(mask)
        x = 10.0
        for letter in text:
            draw.text((x, 0), letter, fill=255, font=font)
            x += font.getlength(letter) + 0.085 * font.size
        mask.crop(mask.getbbox()).save(LABELS / f"{text}.png")


def render_badge(base: Image.Image, size: int, label: str, color: tuple[int, int, int]) -> Image.Image:
    icon = base.resize((size, size), Image.Resampling.LANCZOS)
    compact = size < 48
    text = label[0] if compact else label
    with Image.open(LABELS / f"{text}.png") as mask:
        if compact:
            width, height, cap = {16: (9, 10, 7), 24: (12, 13, 9), 32: (15, 16, 11)}[size]
            margin = 0
        else:
            cap = max(7, round(size * .10))
            height = round(cap * 1.8)
            width = round(cap * (mask.width / mask.height + 1.1))
            margin = max(1, size // 32)
        ink_width = min(width - 2, round(cap * mask.width / mask.height))
        ink = mask.resize((ink_width, cap), Image.Resampling.LANCZOS)
    # Supersample the chip independently so its silhouette is smooth even
    # when the source X crosses behind the rounded corners.
    shape = Image.new("L", (width * 8, height * 8))
    ImageDraw.Draw(shape).rounded_rectangle(
        (0, 0, shape.width - 1, shape.height - 1), radius=height * 2, fill=255,
    )
    badge = Image.new("RGBA", (width, height), color)
    badge.putalpha(shape.resize(badge.size, Image.Resampling.LANCZOS))
    left, top = (width - ink_width) // 2, (height - cap) // 2
    badge.paste("white", (left, top, left + ink_width, top + cap), ink)
    icon.alpha_composite(badge, (size - margin - width, size - margin - height))
    return icon


if __name__ == "__main__":
    build_labels()
