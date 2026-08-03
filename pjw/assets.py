#!/usr/bin/env python3
"""
mkassets - turn artwork into C arrays for the MiniSlotMachine reels.

    python tools/mkassets.py [options]

      --size N      tile size, default 128
      --preview     also write a PNG showing exactly what the panel will show
      --contain     letterbox instead of crop-to-square (forced for artwork)
      --no-mask     no circular token mask (forced for artwork)
      --no-dither   quantise without dithering
      --no-wb       keep each photo's own colour cast
      --list        just report which files were found

Reads   assets/symbols/<name>.(png|jpg|webp|gif|bmp)
        where <name> is a symbol name (cherry, grape, bell, bar, seven)
        or its slot number (1..5)
Writes  firmware/STM32N6-FaceDetection/MiniSlotMachine/Src/msm_assets_data.c

WHY THIS FORMAT
---------------
The LCD overlay (LTDC layer 2) is ARGB4444: 4 bits each of alpha, red, green,
blue, little-endian uint16. Storing symbols in exactly that layout means the
firmware copies pixels straight into the framebuffer - no runtime conversion, no
palette, no decompression. It is also what ST's own `stlogo` asset uses, so the
format is proven on this display.

Alpha 0 means "leave the background alone", which is what gives a symbol a shape
instead of a rectangle. Partial alpha is blended in software by the firmware, so
anti-aliased edges survive.

PHOTOGRAPHS vs ARTWORK
----------------------
Four bits is 16 levels per channel. Flat-colour artwork survives that untouched;
a photograph does not - skin and out-of-focus backgrounds collapse into visible
bands. Photographs are therefore treated differently, and the mode is chosen
automatically from whether the source has any transparency:

  no alpha  -> PHOTO   : centre-crop square, circular token mask with a gold
                         ring, mild colour/contrast lift, ORDERED DITHERING
  has alpha -> ARTWORK : letterboxed, alpha preserved, no mask, no dithering

The dithering is what makes photographs work here. A Bayer matrix offsets each
pixel by up to half a quantisation step before rounding, so a gradient that
would become four flat bands becomes a fine texture instead. It costs nothing at
runtime - the dither is baked into the stored pixels.

BUDGET
------
Each symbol costs width*height*2 bytes of .rodata, and .rodata lives in
AXISRAM1_S together with the code - the region is 1023 KB and the application
without artwork uses about 410 KB of it. At the default 128x128 five symbols
cost 160 KB. This script refuses to go past MAX_TOTAL_KB so a careless --size
cannot produce a build that does not link.

MISSING FILES ARE FINE
----------------------
A symbol with no artwork gets a NULL entry and the firmware draws its original
vector shape instead, so images can be added one at a time.
"""
from __future__ import annotations

import sys
from pathlib import Path

try:
    import numpy as np
    from PIL import Image, ImageDraw, ImageEnhance
except ImportError as e:
    sys.exit(f"needs Pillow and numpy in the venv ({e})")

REPO = Path(__file__).resolve().parents[2]
SRC_DIR = REPO / "assets" / "symbols"
OUT = REPO / "firmware" / "STM32N6-FaceDetection" / "MiniSlotMachine" / "Src" / "msm_assets_data.c"

# reel order - must match the enum in msm_assets.h
SYMBOLS = ["cherry", "grape", "bell", "bar", "seven"]
EXTS = (".png", ".webp", ".gif", ".jpg", ".jpeg", ".bmp")

DEFAULT_SIZE = 128
MAX_TOTAL_KB = 400

RING_RGB = (212, 175, 55)      # COL_GOLD from msm_slot.c
WINDOW_RGB = (18, 18, 28)      # COL_WINDOW, for the preview only

# 8x8 Bayer matrix, normalised to [-0.5, +0.5)
BAYER = np.array([
    [0, 32, 8, 40, 2, 34, 10, 42], [48, 16, 56, 24, 50, 18, 58, 26],
    [12, 44, 4, 36, 14, 46, 6, 38], [60, 28, 52, 20, 62, 30, 54, 22],
    [3, 35, 11, 43, 1, 33, 9, 41], [51, 19, 59, 27, 49, 17, 57, 25],
    [15, 47, 7, 39, 13, 45, 5, 37], [63, 31, 55, 23, 61, 29, 53, 21],
], dtype=np.float32)
BAYER = (BAYER + 0.5) / 64.0 - 0.5


def find_source(slot: int, name: str) -> Path | None:
    for stem in (name, str(slot + 1)):
        for ext in EXTS:
            p = SRC_DIR / f"{stem}{ext}"
            if p.exists():
                return p
    return None


def is_photo(img: Image.Image) -> bool:
    """No usable transparency => treat it as a photograph."""
    if img.mode not in ("RGBA", "LA", "P"):
        return True
    a = img.convert("RGBA").getchannel("A")
    return a.getextrema()[0] == 255          # fully opaque everywhere


def fit(img: Image.Image, size: int, crop: bool) -> Image.Image:
    """Square `size` image: centre-crop (photos) or letterbox (artwork)."""
    img = img.convert("RGBA")
    if crop:
        w, h = img.size
        s = min(w, h)
        # bias the crop slightly upward - on a portrait the chin is closer to
        # the frame edge than the forehead, and cutting it looks worse
        top = max(0, int((h - s) * 0.40))
        return img.crop(((w - s) // 2, top, (w - s) // 2 + s, top + s)) \
                  .resize((size, size), Image.LANCZOS)

    img.thumbnail((size, size), Image.LANCZOS)
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    canvas.paste(img, ((size - img.width) // 2, (size - img.height) // 2))
    return canvas


def grey_world(img: Image.Image, strength: float = 0.5) -> Image.Image:
    """Pull a colour cast partway towards neutral.

    Snapshots taken under different lighting do not read as a matching set of
    tokens sitting side by side on the reels - one comes out orange, the next
    pink. Scaling each channel towards the frame's mean grey fixes that. Only
    partway: at full strength it also removes the warmth that makes the photos
    look like photos."""
    a = np.asarray(img.convert("RGBA"), dtype=np.float32)
    rgb, alpha = a[:, :, :3], a[:, :, 3:]
    mean = rgb.reshape(-1, 3).mean(axis=0)
    if mean.min() < 1.0:
        return img
    gain = 1.0 + strength * (mean.mean() / mean - 1.0)
    rgb = np.clip(rgb * gain, 0, 255)
    return Image.fromarray(np.concatenate([rgb, alpha], axis=2).astype(np.uint8), "RGBA")


def token_mask(img: Image.Image, size: int) -> Image.Image:
    """Circular alpha mask plus a gold ring, so a photo reads as a token rather
    than a photo stuck on a rectangle. Drawn at 4x and downsampled for smooth
    edges - the firmware blends partial alpha, so this costs nothing to show."""
    ss = 4
    m = Image.new("L", (size * ss, size * ss), 0)
    ImageDraw.Draw(m).ellipse([0, 0, size * ss - 1, size * ss - 1], fill=255)
    m = m.resize((size, size), Image.LANCZOS)

    out = img.copy()
    out.putalpha(m)

    ring = Image.new("RGBA", (size * ss, size * ss), (0, 0, 0, 0))
    ImageDraw.Draw(ring).ellipse(
        [ss, ss, size * ss - 1 - ss, size * ss - 1 - ss],
        outline=RING_RGB + (255,), width=3 * ss)
    out.alpha_composite(ring.resize((size, size), Image.LANCZOS))
    return out


def to_argb4444(img: Image.Image, dither: bool) -> list[int]:
    """Quantise RGBA8888 -> ARGB4444, optionally with ordered dithering."""
    a = np.asarray(img.convert("RGBA"), dtype=np.float32)
    h, w = a.shape[:2]

    if dither:
        thr = np.tile(BAYER, (h // 8 + 1, w // 8 + 1))[:h, :w][:, :, None]
        a[:, :, :3] += thr * 17.0            # one 4-bit step is 255/15 = 17

    # /17 maps 0..255 onto 0..15; alpha is never dithered so mask edges stay clean
    q = np.clip(np.rint(a / 17.0), 0, 15).astype(np.uint16)
    argb = (q[:, :, 3] << 12) | (q[:, :, 0] << 8) | (q[:, :, 1] << 4) | q[:, :, 2]
    return argb.reshape(-1).tolist()


def preview_tile(px: list[int], size: int) -> Image.Image:
    """Decode stored pixels back to RGB over the reel-window colour: what the
    panel will actually show, banding and all."""
    v = np.array(px, dtype=np.uint16).reshape(size, size)
    a = ((v >> 12) & 0xF).astype(np.float32) / 15.0
    rgb = np.stack([((v >> 8) & 0xF), ((v >> 4) & 0xF), (v & 0xF)], -1).astype(np.float32) * 17.0
    bg = np.array(WINDOW_RGB, dtype=np.float32)
    return Image.fromarray((rgb * a[..., None] + bg * (1 - a[..., None])).astype(np.uint8))


def emit_array(f, ident: str, px: list[int], per_line: int = 12):
    f.write(f"static const uint16_t {ident}[{len(px)}] = {{\n")
    for i in range(0, len(px), per_line):
        f.write("  " + ", ".join(f"0x{v:04X}" for v in px[i:i + per_line]) + ",\n")
    f.write("};\n\n")


def main(argv: list[str] | None = None, repo: Path | None = None) -> int:
    global SRC_DIR, OUT
    if repo is not None:
        SRC_DIR = repo / "assets" / "symbols"
        OUT = (repo / "firmware" / "STM32N6-FaceDetection" / "MiniSlotMachine"
               / "Src" / "msm_assets_data.c")
    argv = list(argv) if argv is not None else sys.argv
    size = int(argv[argv.index("--size") + 1]) if "--size" in argv else DEFAULT_SIZE
    want_mask = "--no-mask" not in argv
    want_dither = "--no-dither" not in argv
    want_wb = "--no-wb" not in argv
    force_contain = "--contain" in argv

    SRC_DIR.mkdir(parents=True, exist_ok=True)

    found = {}
    print(f"looking in {SRC_DIR}")
    for slot, name in enumerate(SYMBOLS):
        p = find_source(slot, name)
        if p:
            found[name] = p
        else:
            print(f"  [ -- ] {name:<7} no artwork - keeping the vector symbol")

    if "--list" in argv:
        for name, p in found.items():
            print(f"  [ OK ] {name:<7} {p.name}")
        return 0

    total = len(found) * size * size * 2
    if total / 1024 > MAX_TOTAL_KB:
        print(f"REFUSING: {total/1024:.0f} KB is over the {MAX_TOTAL_KB} KB budget "
              f"- use a smaller --size")
        return 1

    pixels, tiles = {}, []
    for name, path in found.items():
        with Image.open(path) as im:
            photo = is_photo(im)
            tile = fit(im, size, crop=photo and not force_contain)
            if photo:
                if want_wb:
                    tile = grey_world(tile)
                # contrast only - these sources are already saturated, and a
                # colour lift on top of that just pushes the skin orange
                tile = ImageEnhance.Contrast(tile).enhance(1.12)
                if want_mask:
                    tile = token_mask(tile, size)
            px = to_argb4444(tile, dither=want_dither and photo)
            pixels[name] = px
            tiles.append(preview_tile(px, size))
            print(f"  [ OK ] {name:<7} {path.name:<34} "
                  f"{'photo' if photo else 'artwork'}"
                  f"{', dithered' if want_dither and photo else ''}"
                  f"{', masked' if photo and want_mask else ''}")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="ascii", newline="\n") as f:
        f.write("/**\n"
                " * @file    msm_assets_data.c\n"
                " * @brief   GENERATED by tools/mkassets.py - DO NOT EDIT.\n"
                " *\n"
                " * Reel artwork as ARGB4444, the LCD overlay's own pixel format.\n"
                " * Regenerate after changing anything in assets/symbols/:\n"
                " *     python tools/mkassets.py\n"
                " */\n"
                '#include "msm_assets.h"\n\n')
        for name in SYMBOLS:
            if name in pixels:
                emit_array(f, f"sym_{name}", pixels[name])
        f.write("const msm_sprite_t msm_symbols[MSM_SYM_COUNT] = {\n")
        for name in SYMBOLS:
            if name in pixels:
                f.write(f"  {{ sym_{name}, {size}, {size} }},\n")
            else:
                f.write(f"  {{ 0, 0, 0 }},   /* {name}: no artwork, vector fallback */\n")
        f.write("};\n")

    print(f"\n{len(found)}/{len(SYMBOLS)} symbols, {size}x{size} ARGB4444 "
          f"= {total/1024:.0f} KB of .rodata")
    print(f"wrote {OUT.relative_to(REPO)} ({OUT.stat().st_size/1024:.0f} KB of C)")

    if "--preview" in argv and tiles:
        gap = 12
        strip = Image.new("RGB", (len(tiles) * size + (len(tiles) + 1) * gap,
                                  size + 2 * gap), WINDOW_RGB)
        for i, t in enumerate(tiles):
            strip.paste(t, (gap + i * (size + gap), gap))
        pv = REPO / "docs" / "data" / "symbols_preview.png"
        pv.parent.mkdir(parents=True, exist_ok=True)
        strip.save(pv)
        print(f"preview: {pv.relative_to(REPO)}  (exactly what the panel shows)")

    print("\nNEXT:  python tools/pjw.py sync && python tools/pjw.py build")
    return 0


if __name__ == "__main__":
    sys.exit(main())
