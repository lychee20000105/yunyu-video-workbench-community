"""Supersampled transparent cards and synthesized sound cues."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import shutil
from typing import TYPE_CHECKING
import wave

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

if TYPE_CHECKING:
    from .indexer import AssetLibrary
    from .timeline import MotionWidget


SS = 2
SFX_DIR = Path(__file__).resolve().parents[2] / "assets" / "sfx"
FONT_PATHS = (
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
)


@lru_cache(maxsize=40)
def _font(size: int) -> ImageFont.FreeTypeFont:
    for path in FONT_PATHS:
        if Path(path).is_file():
            return ImageFont.truetype(path, size * SS)
    raise RuntimeError("无法找到用于中文图卡的系统字体")


def _surface(width: int, height: int) -> Image.Image:
    return Image.new("RGBA", (width * SS, height * SS))


def _box(x: int, y: int, width: int, height: int) -> tuple[int, int, int, int]:
    return tuple(value * SS for value in (x, y, x + width, y + height))


def _line(
    draw: ImageDraw.ImageDraw, position: tuple[int, int], text: str, *,
    size: int, width: int, color: str,
) -> None:
    clean = " ".join(text.split())
    if not clean:
        return
    font = _font(size)
    while font.getlength(clean) > width * SS and font.size > 20 * SS:
        font = _font(font.size // SS - 2)
    if font.getlength(clean) > width * SS:
        while clean and font.getlength(clean + "…") > width * SS:
            clean = clean[:-1]
        clean += "…"
    draw.text((position[0] * SS, position[1] * SS), clean, font=font, fill=color, anchor="lm")


def _panel(
    width: int, height: int, *, fill: str, border: str, radius: int,
) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    tile = _surface(width, height)
    shadow = _surface(width, height)
    ImageDraw.Draw(shadow).rounded_rectangle(
        _box(19, 24, width - 38, height - 39), radius=radius * SS, fill="#050b2c74",
    )
    tile.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(9 * SS)))
    face = _surface(width, height)
    draw = ImageDraw.Draw(face)
    draw.rounded_rectangle(
        _box(15, 12, width - 30, height - 36), radius=radius * SS,
        fill=fill, outline=border, width=2 * SS,
    )
    tile.alpha_composite(face)
    return tile, ImageDraw.Draw(tile)


def _text_tile(widget: MotionWidget) -> Image.Image:
    if widget.kind == "time_location_badge":
        tile, draw = _panel(690, 150, fill="#142538dd", border="#d9fbff8c", radius=56)
        draw.ellipse(_box(48, 57, 22, 22), fill="#7ceed8")
        draw.ellipse(_box(54, 63, 10, 10), fill="#20384a")
        _line(draw, (91, 68), widget.primary_text, size=69, width=260, color="#ffffff")
        if widget.secondary_text:
            draw.line(_box(369, 44, 0, 50), fill="#e6fbff88", width=2 * SS)
            _line(draw, (395, 69), widget.secondary_text, size=32, width=237, color="#e9fbff")
        return tile
    if widget.kind == "key_stat_callout":
        tile, draw = _panel(720, 257, fill="#ffde6c", border="#fff3bd", radius=35)
        draw.rounded_rectangle(_box(43, 51, 9, 128), radius=4 * SS, fill="#c3542d")
        _line(draw, (77, 95), widget.primary_text, size=88, width=582, color="#201d22")
        _line(draw, (80, 177), widget.secondary_text, size=36, width=560, color="#613c2d")
        return tile
    tile, draw = _panel(760, 238, fill="#142537f7", border="#9ce5e987", radius=32)
    draw.rounded_rectangle(_box(53, 47, 116, 8), radius=4 * SS, fill="#66e5cc")
    _line(draw, (53, 107), widget.primary_text, size=62, width=644, color="#ffffff")
    _line(draw, (55, 165), widget.secondary_text, size=32, width=641, color="#b8dfeb")
    return tile


def _sticker(image: Image.Image, max_width: int, max_height: int) -> Image.Image:
    fitted = ImageOps.contain(image.convert("RGBA"), (max_width * SS, max_height * SS), Image.Resampling.LANCZOS)
    width, height = (dimension // SS + 54 for dimension in fitted.size)
    tile, _ = _panel(width, height, fill="#fffdf9", border="#ffffff", radius=26)
    mask = Image.new("L", fitted.size)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, *fitted.size), radius=17 * SS, fill=255)
    fitted.putalpha(mask)
    tile.alpha_composite(fitted, (27 * SS, 18 * SS))
    return tile


def _sticker_tile(widget: MotionWidget, library: AssetLibrary) -> Image.Image:
    clip_ids = list(dict.fromkeys([clip for clip in (widget.clip_id, *widget.clip_ids) if clip]))
    if not clip_ids:
        raise ValueError("截图贴纸需要至少一个素材")
    if widget.animation != "fan_stack":
        clip_ids = clip_ids[:1]
    else:
        clip_ids = clip_ids[:3]
    tiles = []
    for clip_id in clip_ids:
        source = library.source_path(clip_id, normalized=True)
        with Image.open(source) as image:
            tiles.append(_sticker(ImageOps.exif_transpose(image), 680, 860))
    if len(tiles) == 1:
        return tiles[0]

    rotations = (11, -12, 0) if len(tiles) == 3 else (9, -8)
    rotated = [
        tile.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)
        for tile, angle in zip(tiles, rotations, strict=True)
    ]
    width = max(tile.width for tile in rotated)
    height = max(tile.height for tile in rotated)
    fan = Image.new("RGBA", (width + 104 * SS, height + 26 * SS))
    offsets = (-52, 52, 0) if len(tiles) == 3 else (-37, 37)
    for tile, offset in zip(rotated, offsets, strict=True):
        fan.alpha_composite(tile, ((fan.width - tile.width) // 2 + offset * SS, (fan.height - tile.height) // 2))
    return fan


def widget_png(widget: MotionWidget, library: AssetLibrary, path: Path) -> Path:
    tile = _sticker_tile(widget, library) if widget.kind == "sticker_image" else _text_tile(widget)
    if widget.tilt_deg:
        tile = tile.rotate(-widget.tilt_deg, resample=Image.Resampling.BICUBIC, expand=True)
    bounds = tile.getbbox()
    if bounds:
        tile = tile.crop(bounds)
    export_size = (max(1, tile.width // SS), max(1, tile.height // SS))
    path.parent.mkdir(parents=True, exist_ok=True)
    tile.resize(export_size, Image.Resampling.LANCZOS).save(path, format="PNG", optimize=True)
    return path


def effect_wav(name: str, path: Path) -> Path:
    """Prefer a packaged normalized 48 kHz recording. Keep the original synthesized fallback."""
    durations = {"pop": 0.16, "ding": 0.40, "whoosh": 0.30, "shutter": 0.12, "none": 0.03}
    if name not in durations:
        raise ValueError("未知音效")
    source = SFX_DIR / f"{name}.wav"
    if name != "none" and not source.is_symlink() and source.is_file():
        try:
            with wave.open(str(source), "rb") as recording:
                frames = recording.getnframes()
                valid = (recording.getframerate() == 48_000 and recording.getnchannels() in (1, 2)
                         and recording.getsampwidth() in (2, 3, 4) and 0 < frames <= 480_000
                         and len(recording.readframes(frames)) == frames * recording.getsampwidth() * recording.getnchannels())
            if valid:
                path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, path)
                return path
        except (OSError, wave.Error, EOFError):
            pass
    rate = 24_000
    t = np.arange(round(rate * durations[name]), dtype=np.float64) / rate
    noise = np.random.default_rng(39).uniform(-1, 1, len(t))
    if name == "pop":
        signal = 0.38 * np.sin(2 * np.pi * (570 * t - 1320 * t**2)) * np.exp(-28 * t)
    elif name == "ding":
        signal = (
            0.25 * np.sin(2 * np.pi * 1046.5 * t) + 0.08 * np.sin(2 * np.pi * 1568 * t)
        ) * np.exp(-10 * t)
    elif name == "whoosh":
        kernel = np.array([1, 2, 3, 2, 1]) / 9
        signal = 0.30 * np.convolve(noise, kernel, mode="same") * np.sin(np.pi * t / durations[name])**2
    elif name == "shutter":
        signal = 0.30 * noise * (np.exp(-85 * t) + 0.6 * np.exp(-150 * np.abs(t - 0.045)))
    else:
        signal = np.zeros_like(t)
    attack = np.minimum(1, t / 0.006)
    fade = np.clip((durations[name] - t) / 0.02, 0, 1)
    samples = (np.clip(signal * attack * fade, -1, 1) * 32767).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as stream:
        stream.setparams((1, 2, rate, len(samples), "NONE", "not compressed"))
        stream.writeframes(samples.tobytes())
    return path
