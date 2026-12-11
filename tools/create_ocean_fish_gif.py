#!/usr/bin/env python3
"""
Generate a mathematically 100% seamless looping Sunlit Tropical Ocean & Fish GIF
optimized for ESP32-C3 SuperMini + ST7735 128x160 SPI LCD.

Features:
  - Luminous multi-stop sunlit ocean depth gradient with rippling water surface
  - Animated volumetric diagonal sunbeams (god-rays) swaying through the water
  - Layered underwater parallax:
      * Far hazy coral silhouettes + distant synchronized school of 9 reef fish
      * Sunlit sandy seabed with dancing underwater caustic light ribbons
      * Vibrant tropical corals (sea fans, brain coral, sea anemone, staghorn)
      * Swaying foreground kelp & seagrass bending smoothly in the ocean current
      * Hero animated tropical fish with real S-wave body/tail swimming undulation:
          - Clownfish pair (orange / white / black bands)
          - Royal Blue Tang (cobalt blue / black / yellow tail)
          - Golden Butterflyfish / Yellow Tang
          - Moorish Idol / Angelfish (bold black / white / gold with trailing fin)
          - Small electric-cyan & coral-amber reef swimmers
      * Shimmering rising bubbles + drifting sunlit marine snow
  - Supersampled rendering (256x320 -> 128x160 Lanczos) + 2-pass ffmpeg palette
"""

import argparse
import math
import random
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def lerp_rgb(c0: tuple[int, int, int], c1: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (
        int(round(c0[0] + (c1[0] - c0[0]) * t)),
        int(round(c0[1] + (c1[1] - c0[1]) * t)),
        int(round(c0[2] + (c1[2] - c0[2]) * t)),
    )


def build_ocean_background(w: int, h: int) -> Image.Image:
    """Create a rich, sunlit tropical ocean vertical gradient."""
    stops = [
        (0.00, (132, 240, 255)),  # bright sunlit surface
        (0.06, (56, 206, 238)),   # shallow turquoise
        (0.18, (22, 152, 208)),   # crystal pelagic cyan-blue
        (0.42, (12, 102, 168)),   # vibrant tropical blue
        (0.72, (7, 64, 126)),     # deep reef cobalt
        (1.00, (4, 34, 78)),      # deep indigo seafloor
    ]
    img = Image.new("RGB", (w, h))
    px = img.load()
    for y in range(h):
        yf = y / float(h - 1)
        col = stops[-1][1]
        for i in range(len(stops) - 1):
            y0, c0 = stops[i]
            y1, c1 = stops[i + 1]
            if y0 <= yf <= y1:
                u = (yf - y0) / max(1e-6, y1 - y0)
                col = lerp_rgb(c0, c1, u)
                break
        for x in range(w):
            px[x, y] = col
    return img


def build_far_reef_layer(w: int, h: int) -> Image.Image:
    """Create soft, hazy background reef ridges & coral silhouettes for underwater depth."""
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)

    # Distant undulating reef hills
    pts = [(0, h)]
    for x in range(0, w + 4, 4):
        yf = h * 0.72 + 18 * math.sin(x * 0.025 + 0.6) + 9 * math.cos(x * 0.062)
        pts.append((x, yf))
    pts.append((w, h))
    draw.polygon(pts, fill=(6, 48, 96, 170))

    # Soft distant staghorn coral silhouettes
    def branch(x0, y0, length, angle, depth, width):
        if depth <= 0 or length < 5:
            return
        x1 = x0 + length * math.cos(angle)
        y1 = y0 + length * math.sin(angle)
        draw.line((x0, y0, x1, y1), fill=(7, 54, 104, 155), width=max(1, int(width)))
        branch(x1, y1, length * 0.72, angle - 0.42, depth - 1, width * 0.72)
        branch(x1, y1, length * 0.68, angle + 0.38, depth - 1, width * 0.72)

    branch(w * 0.22, h * 0.76, 22, -math.pi / 2 - 0.12, 3, 5)
    branch(w * 0.76, h * 0.74, 24, -math.pi / 2 + 0.15, 3, 5)
    branch(w * 0.50, h * 0.78, 16, -math.pi / 2, 2, 4)

    return layer.filter(ImageFilter.GaussianBlur(radius=2.2))


def build_seabed_and_corals(w: int, h: int) -> tuple[Image.Image, list[float]]:
    """
    Build sunlit sandy ocean floor + vibrant foreground reef rocks & static corals.
    Returns (RGBA layer, sand_top_y[x] profile for animated caustic placement).
    """
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)

    sand_y = []
    for x in range(w):
        sy = h * 0.835 + 10.0 * math.sin(x * 0.024 - 0.4) + 4.5 * math.cos(x * 0.055)
        sand_y.append(sy)

    # Shaded sandy seabed with warm sunlit underwater tones
    px = layer.load()
    for x in range(w):
        sy = int(sand_y[x])
        for y in range(max(0, sy), h):
            depth = (y - sy) / max(1.0, float(h - sy))
            # Subtle sandy ripples
            ripple = 0.5 + 0.5 * math.sin(x * 0.14 + y * 0.25)
            c_top = (126, 178, 176)
            c_bot = (34, 72, 98)
            base_c = lerp_rgb(c_top, c_bot, depth ** 0.85)
            boost = int(round((ripple - 0.5) * 14 * (1.0 - depth * 0.6)))
            px[x, y] = (
                max(0, min(255, base_c[0] + boost)),
                max(0, min(255, base_c[1] + boost)),
                max(0, min(255, base_c[2] + boost)),
                255,
            )

    # Organic multi-bump reef boulders on left, right, and center seabed
    def draw_boulder_cluster(blobs, col_dark, col_mid, col_lit):
        for cx, cy, rx, ry in blobs:
            draw.ellipse((cx - rx, cy - ry, cx + rx, cy + ry), fill=col_dark + (255,))
        for cx, cy, rx, ry in blobs:
            draw.ellipse((cx - rx * 0.84, cy - ry * 0.88, cx + rx * 0.72, cy + ry * 0.32), fill=col_mid + (225,))
        for cx, cy, rx, ry in blobs:
            draw.ellipse((cx - rx * 0.62, cy - ry * 0.85, cx + rx * 0.35, cy - ry * 0.15), fill=col_lit + (165,))

    draw_boulder_cluster(
        [(w * 0.06, h * 0.92, 42, 30), (w * 0.18, h * 0.94, 34, 24), (w * 0.12, h * 0.88, 28, 20)],
        (18, 42, 70), (34, 68, 98), (62, 112, 138),
    )
    draw_boulder_cluster(
        [(w * 0.92, h * 0.91, 46, 32), (w * 0.80, h * 0.94, 36, 24), (w * 0.86, h * 0.87, 30, 20)],
        (16, 38, 66), (32, 64, 94), (58, 108, 134),
    )
    draw_boulder_cluster(
        [(w * 0.48, h * 0.98, 34, 16), (w * 0.58, h * 0.99, 28, 14)],
        (22, 48, 76), (38, 76, 104), (66, 118, 142),
    )

    # Vibrant reef corals (coral-orange staghorn, magenta fan, golden brain coral, purple tubes)
    def draw_coral_branch(x0, y0, length, angle, depth, width, col_base, col_tip):
        if depth <= 0 or length < 4:
            return
        x1 = x0 + length * math.cos(angle)
        y1 = y0 + length * math.sin(angle)
        u = 1.0 - (depth / 4.0)
        c = lerp_rgb(col_base, col_tip, u)
        draw.line((x0, y0, x1, y1), fill=c + (255,), width=max(2, int(width)))
        r_tip = max(1.5, width * 0.55)
        draw.ellipse((x1 - r_tip, y1 - r_tip, x1 + r_tip, y1 + r_tip), fill=c + (255,))
        draw_coral_branch(x1, y1, length * 0.72, angle - 0.45, depth - 1, width * 0.72, col_base, col_tip)
        draw_coral_branch(x1, y1, length * 0.70, angle + 0.42, depth - 1, width * 0.72, col_base, col_tip)

    # Left warm coral-orange staghorn
    draw_coral_branch(w * 0.16, h * 0.85, 22, -math.pi / 2 + 0.18, 4, 6.0, (198, 72, 58), (255, 146, 98))
    # Right vivid magenta-pink sea fan coral
    draw_coral_branch(w * 0.83, h * 0.84, 24, -math.pi / 2 - 0.22, 4, 5.5, (165, 44, 112), (248, 118, 186))
    # Mid-left turquoise branching coral
    draw_coral_branch(w * 0.30, h * 0.88, 15, -math.pi / 2 + 0.08, 3, 4.5, (28, 128, 134), (92, 222, 206))

    # Golden brain coral dome on lower-right
    bx, by, brx, bry = w * 0.70, h * 0.89, 20, 14
    draw.ellipse((bx - brx, by - bry, bx + brx, by + bry), fill=(192, 134, 46, 255))
    draw.ellipse((bx - brx * 0.82, by - bry * 0.88, bx + brx * 0.68, by + bry * 0.25), fill=(242, 194, 86, 235))
    for k in range(-2, 3):
        draw.arc(
            (bx - brx * 0.75 + k * 3, by - bry * 0.65, bx + brx * 0.75 + k * 3, by + bry * 0.65),
            200,
            340,
            fill=(146, 94, 28, 180),
            width=1,
        )

    # Purple tube sponges on lower-left
    for dx, dy, tw, th in [(-10, -14, 7, 18), (-2, -20, 8, 24), (7, -11, 6, 15)]:
        tx, ty = w * 0.08 + dx, h * 0.87 + dy
        draw.rounded_rectangle((tx - tw / 2, ty - th, tx + tw / 2, ty + 6), radius=3, fill=(116, 62, 158, 255))
        draw.ellipse((tx - tw / 2, ty - th - 2, tx + tw / 2, ty - th + 3), fill=(182, 128, 228, 255))
        draw.ellipse((tx - tw / 4, ty - th - 1, tx + tw / 4, ty - th + 2), fill=(52, 24, 84, 255))

    return layer, sand_y


def draw_swaying_kelp_and_anemone(canvas: Image.Image, t: float, w: int, h: int):
    """Draw smoothly swaying underwater kelp fronds, seagrass blades, and sea anemone tentacles."""
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    # Kelp & seagrass definitions: (x_base, y_base, height, width, sway_amp, cycles, phase, col_bot, col_top)
    blades = [
        (w * 0.03, h * 0.96, 118, 7.5, 11.0, 2, 0.00, (14, 84, 72), (54, 184, 134)),
        (w * 0.08, h * 0.98, 92, 6.0, 9.5, 2, 0.25, (18, 96, 78), (68, 202, 146)),
        (w * 0.13, h * 0.96, 68, 5.0, 7.5, 2, 0.55, (16, 88, 74), (58, 178, 126)),
        (w * 0.96, h * 0.97, 126, 8.0, 12.0, 2, 0.40, (12, 78, 68), (52, 176, 132)),
        (w * 0.91, h * 0.98, 94, 6.2, 9.5, 2, 0.72, (16, 94, 78), (72, 206, 152)),
        (w * 0.86, h * 0.95, 62, 4.8, 7.0, 2, 0.12, (18, 86, 72), (62, 182, 130)),
        # Midground small seagrass cluster
        (w * 0.42, h * 0.92, 34, 3.5, 5.0, 2, 0.30, (24, 108, 86), (86, 212, 156)),
        (w * 0.45, h * 0.93, 42, 4.0, 5.8, 2, 0.62, (20, 98, 82), (76, 198, 148)),
        (w * 0.48, h * 0.92, 30, 3.2, 4.5, 2, 0.88, (24, 106, 86), (84, 208, 152)),
    ]

    for xb, yb, bh, bw, amp, cyc, ph, c0, c1 in blades:
        segs = 14
        pts = []
        for s in range(segs + 1):
            u = s / float(segs)
            wave = math.sin(2.0 * math.pi * (cyc * t - u * 0.65 + ph))
            x = xb + amp * (u ** 1.45) * wave
            y = yb - bh * u
            pts.append((x, y, u))
        for s in range(segs):
            x0, y0, u0 = pts[s]
            x1, y1, u1 = pts[s + 1]
            col = lerp_rgb(c0, c1, u1)
            thick = max(1, int(round(bw * (1.0 - 0.72 * u1))))
            draw.line((x0, y0, x1, y1), fill=col + (235,), width=thick)
            # Small alternating kelp leaves on tall fronds
            if bh > 80 and s in (3, 6, 9, 11):
                side = 1 if s % 2 == 0 else -1
                lx = x1 + side * (7.0 + 3.0 * (1 - u1))
                ly = y1 - 3.0
                draw.line((x1, y1, lx, ly), fill=col + (210,), width=max(2, thick - 1))

    # Glowing pink-tipped sea anemone swaying near bottom-center-left (home for clownfish!)
    ax, ay = w * 0.34, h * 0.89
    for i in range(11):
        ang_base = -math.pi * 0.85 + i * (math.pi * 0.70 / 10.0)
        sway = 0.22 * math.sin(2.0 * math.pi * (2.0 * t + i * 0.14))
        ang = ang_base + sway
        length = 16.0 + 5.0 * math.sin(i * 1.7)
        mx = ax + (length * 0.55) * math.cos(ang_base + sway * 0.5)
        my = ay + (length * 0.55) * math.sin(ang_base + sway * 0.5)
        tx = ax + length * math.cos(ang)
        ty = ay + length * math.sin(ang)
        draw.line((ax, ay, mx, my, tx, ty), fill=(214, 118, 178, 240), width=3)
        draw.ellipse((tx - 2.3, ty - 2.3, tx + 2.3, ty + 2.3), fill=(255, 198, 232, 255))

    canvas.alpha_composite(overlay)


def draw_sunbeams_and_caustics(canvas_rgb: Image.Image, t: float, w: int, h: int, sand_y: list[float]) -> Image.Image:
    """Add undulating turquoise surface shimmer, diagonal god-rays, and dancing seabed caustics."""
    # 1. Volumetric diagonal sunbeams (god-rays)
    rays = Image.new("RGB", (w, h), (0, 0, 0))
    rdraw = ImageDraw.Draw(rays)
    beam_specs = [
        (0.14, 28, 0.72, 1, 0.00, 0.85),
        (0.32, 38, 0.86, 2, 0.22, 1.00),
        (0.50, 32, 0.78, 1, 0.48, 0.90),
        (0.68, 42, 0.90, 2, 0.70, 0.95),
        (0.86, 26, 0.68, 1, 0.88, 0.80),
    ]
    for xf, bw, reach, cyc, ph, intensity in beam_specs:
        sway = 14.0 * math.sin(2.0 * math.pi * (t + ph))
        pulse = (0.58 + 0.42 * math.sin(2.0 * math.pi * (cyc * t + ph))) * intensity
        x_top = w * xf + sway
        y_bot = h * reach
        x_bot = x_top + y_bot * 0.26  # diagonal slant
        # Soft layered trapezoids for smooth fading shaft
        for layer_i in range(4):
            u0 = layer_i / 4.0
            u1 = (layer_i + 1) / 4.0
            ya = y_bot * u0
            yb = y_bot * u1
            xa = x_top + (x_bot - x_top) * u0
            xb = x_top + (x_bot - x_top) * u1
            wa = bw * (0.45 + 0.85 * u0)
            wb = bw * (0.45 + 0.85 * u1)
            fade = (1.0 - (u0 + u1) * 0.5) ** 1.35 * pulse
            col = (int(28 * fade), int(86 * fade), int(102 * fade))
            rdraw.polygon(
                [(xa - wa / 2, ya), (xa + wa / 2, ya), (xb + wb / 2, yb), (xb - wb / 2, yb)],
                fill=col,
            )

    # 2. Rippling sunlit surface crest along top (y = 0..22)
    for x in range(0, w, 4):
        wave_y = 7.0 + 3.2 * math.sin(2.0 * math.pi * (x / float(w) * 2.0 - t * 2.0)) + 1.8 * math.cos(2.0 * math.pi * (x / float(w) * 3.0 + t))
        bright = 0.65 + 0.35 * math.sin(2.0 * math.pi * (x / float(w) * 3.0 - t * 2.0))
        c = (int(110 * bright), int(175 * bright), int(185 * bright))
        rdraw.line((x, 0, x, wave_y), fill=c, width=4)

    rays = rays.filter(ImageFilter.GaussianBlur(radius=6.0))
    out = ImageChops.add(canvas_rgb, rays)

    # 3. Dancing underwater caustic light ribbons on the sandy seabed
    caustics = Image.new("RGB", (w, h), (0, 0, 0))
    cdraw = ImageDraw.Draw(caustics)
    for i in range(9):
        cx = ((w * (i / 9.0)) + 26.0 * math.sin(2.0 * math.pi * (t + i * 0.21))) % w
        xi = min(w - 1, max(0, int(cx)))
        cy = sand_y[xi] + 8.0 + (i % 3) * 11.0
        if cy < h - 4:
            rx = 13.0 + 5.0 * math.sin(2.0 * math.pi * (2.0 * t + i * 0.33))
            ry = 2.8
            b = 0.45 + 0.55 * (0.5 + 0.5 * math.sin(2.0 * math.pi * (2.0 * t + i * 0.41)))
            col = (int(44 * b), int(104 * b), int(112 * b))
            cdraw.ellipse((cx - rx, cy - ry, cx + rx, cy + ry), fill=col)
    caustics = caustics.filter(ImageFilter.GaussianBlur(radius=2.6))
    return ImageChops.add(out, caustics)


def make_fish_sprite(species: str, length: int, height: int) -> Image.Image:
    """
    Create a crisp, richly shaded tropical fish sprite facing RIGHT (+X)
    with realistic fins, markings, top-down sunlit shading, and glossy eye.
    """
    pad = 8
    sw = length + pad * 2
    sh = height + pad * 2
    img = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    cx = sw / 2.0
    cy = sh / 2.0
    x_tail = pad
    x_head = pad + length
    body_x0 = x_tail + length * 0.24
    body_x1 = x_head
    body_w = body_x1 - body_x0
    body_cx = (body_x0 + body_x1) / 2.0
    ry = height * 0.44

    if species == "clownfish":
        body_col = (255, 118, 28)
        top_col = (255, 168, 66)
        dark_col = (196, 62, 12)
        fin_col = (255, 134, 38)
        edge_col = (22, 18, 20)
    elif species == "bluetang":
        body_col = (28, 108, 238)
        top_col = (68, 158, 255)
        dark_col = (14, 58, 154)
        fin_col = (255, 214, 36)  # sunny yellow tail!
        edge_col = (14, 20, 38)
    elif species == "yellowtang":
        body_col = (255, 212, 34)
        top_col = (255, 242, 118)
        dark_col = (212, 148, 14)
        fin_col = (255, 224, 62)
        edge_col = (182, 122, 14)
    elif species == "moorish":
        body_col = (248, 248, 252)
        top_col = (255, 255, 255)
        dark_col = (196, 206, 218)
        fin_col = (252, 212, 54)
        edge_col = (18, 20, 26)
    elif species == "neon":
        body_col = (34, 216, 255)
        top_col = (132, 246, 255)
        dark_col = (22, 120, 196)
        fin_col = (255, 96, 78)
        edge_col = (18, 86, 140)
    else:  # reef school silver-cyan
        body_col = (148, 224, 246)
        top_col = (212, 248, 255)
        dark_col = (72, 148, 186)
        fin_col = (132, 208, 234)
        edge_col = (62, 128, 166)

    # 1. Forked / fan tail fin
    tail_h = ry * (1.15 if species in ("moorish", "yellowtang") else 0.92)
    tail_pts = [
        (body_x0 + body_w * 0.10, cy),
        (x_tail, cy - tail_h),
        (x_tail + length * 0.10, cy),
        (x_tail, cy + tail_h),
    ]
    draw.polygon(tail_pts, fill=fin_col + (245,))
    if species == "clownfish":
        draw.line([tail_pts[1], tail_pts[2], tail_pts[3]], fill=edge_col + (230,), width=2)

    # 2. Dorsal & ventral fins
    if species == "moorish":
        # Iconic long trailing white streamer dorsal fin!
        draw.polygon(
            [
                (body_cx + body_w * 0.14, cy - ry * 0.72),
                (x_tail - 4, cy - ry * 1.95),
                (body_cx - body_w * 0.18, cy - ry * 0.62),
            ],
            fill=(252, 252, 255, 240),
        )
        draw.polygon(
            [
                (body_cx + body_w * 0.04, cy + ry * 0.70),
                (x_tail + 4, cy + ry * 1.55),
                (body_cx - body_w * 0.24, cy + ry * 0.58),
            ],
            fill=(24, 26, 34, 240),
        )
    else:
        draw.polygon(
            [
                (body_cx + body_w * 0.12, cy - ry * 0.78),
                (body_cx - body_w * 0.28, cy - ry * 1.38),
                (body_x0 + body_w * 0.08, cy - ry * 0.45),
            ],
            fill=fin_col + (215,),
        )
        draw.polygon(
            [
                (body_cx + body_w * 0.05, cy + ry * 0.74),
                (body_cx - body_w * 0.24, cy + ry * 1.24),
                (body_x0 + body_w * 0.10, cy + ry * 0.45),
            ],
            fill=fin_col + (205,),
        )

    # 3. Main shaded fish body (smooth oval + subtle snout taper)
    body_mask = Image.new("L", (sw, sh), 0)
    bmd = ImageDraw.Draw(body_mask)
    bmd.ellipse((body_x0, cy - ry, body_x1, cy + ry), fill=255)
    # Taper smoothly into tail peduncle
    bmd.polygon(
        [
            (body_x0 + body_w * 0.25, cy - ry * 0.82),
            (body_x0 - 2, cy - ry * 0.24),
            (body_x0 - 2, cy + ry * 0.24),
            (body_x0 + body_w * 0.25, cy + ry * 0.82),
        ],
        fill=255,
    )

    body_layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    bpx = body_layer.load()
    mpx = body_mask.load()
    for y in range(sh):
        ny = (y - (cy - ry)) / max(1.0, 2.0 * ry)  # 0 at top -> 1 at belly
        if ny < 0.45:
            c = lerp_rgb(top_col, body_col, ny / 0.45)
        else:
            c = lerp_rgb(body_col, dark_col, (ny - 0.45) / 0.55)
        for x in range(sw):
            if mpx[x, y] > 0:
                bpx[x, y] = c + (mpx[x, y],)

    # 4. Species-specific tropical stripes & markings (clipped strictly inside body_mask!)
    mark = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    md = ImageDraw.Draw(mark)
    if species == "clownfish":
        # Classic 3 slim crisp white bands so vibrant Nemo-orange dominates the body
        for fx, bw_frac in [(0.73, 0.085), (0.45, 0.105), (0.16, 0.075)]:
            sx = body_x0 + body_w * fx
            bw_px = max(1.8, body_w * bw_frac)
            md.rectangle((sx - bw_px / 2 - 1.0, cy - ry - 2, sx + bw_px / 2 + 1.0, cy + ry + 2), fill=(24, 18, 20, 235))
            md.rectangle((sx - bw_px / 2, cy - ry - 2, sx + bw_px / 2, cy + ry + 2), fill=(252, 252, 255, 255))
    elif species == "bluetang":
        # Iconic Royal Blue Tang black palette sweep on upper back
        md.ellipse(
            (body_x0 + body_w * 0.18, cy - ry * 0.85, body_x0 + body_w * 0.86, cy + ry * 0.18),
            fill=(16, 22, 38, 245),
        )
        md.ellipse(
            (body_x0 + body_w * 0.34, cy - ry * 0.40, body_x0 + body_w * 0.72, cy + ry * 0.12),
            fill=body_col + (245,),
        )
    elif species == "yellowtang":
        # Subtle warm sunlit highlight + tiny white tail spine accent
        md.ellipse(
            (body_x0 + body_w * 0.15, cy - ry * 0.65, body_x0 + body_w * 0.82, cy - ry * 0.05),
            fill=(255, 248, 168, 120),
        )
        md.line(
            (body_x0 + 2, cy, body_x0 + body_w * 0.14, cy),
            fill=(255, 255, 255, 220),
            width=2,
        )
    elif species == "moorish":
        # Bold vertical black bands + golden-yellow mid saddle
        md.rectangle((body_x0 + body_w * 0.56, cy - ry - 2, body_x0 + body_w * 0.82, cy + ry + 2), fill=(22, 24, 30, 255))
        md.rectangle((body_x0 + body_w * 0.16, cy - ry - 2, body_x0 + body_w * 0.36, cy + ry + 2), fill=(22, 24, 30, 255))
        md.rectangle((body_x0 + body_w * 0.36, cy - ry - 2, body_x0 + body_w * 0.52, cy + ry + 2), fill=(252, 206, 42, 235))
        # Orange nose accent
        md.ellipse((body_x1 - body_w * 0.14, cy - ry * 0.25, body_x1 + 2, cy + ry * 0.25), fill=(255, 136, 36, 245))
    elif species == "neon":
        # Electric neon cyan upper stripe + coral-red lower tail stripe (Neon Tetra look!)
        md.rectangle((body_x0 + body_w * 0.12, cy - ry * 0.38, body_x1, cy + ry * 0.05), fill=(96, 250, 255, 250))
        md.rectangle((body_x0, cy + ry * 0.05, body_x0 + body_w * 0.55, cy + ry * 0.72), fill=(255, 76, 64, 245))

    # Clip markings cleanly to body_mask
    mark_alpha = ImageChops.multiply(mark.split()[3], body_mask)
    mark.putalpha(mark_alpha)
    body_layer.alpha_composite(mark)
    img.alpha_composite(body_layer)

    # 5. Subtle translucent pectoral fin
    px0 = body_x0 + body_w * 0.56
    py0 = cy + ry * 0.18
    draw.polygon(
        [(px0, py0), (px0 - body_w * 0.24, py0 + ry * 0.32), (px0 - body_w * 0.12, py0 - ry * 0.05)],
        fill=fin_col + (165,),
    )

    # 6. Sleek glossy eye with subtle specular catchlight
    ex = body_x0 + body_w * 0.78
    ey = cy - ry * 0.15
    er = max(1.4, min(2.6, height * 0.095))
    ring_col = (225, 236, 245, 210) if species != "moorish" else (200, 208, 216, 175)
    draw.ellipse((ex - er * 1.1, ey - er * 1.1, ex + er * 1.1, ey + er * 1.1), fill=ring_col)
    draw.ellipse((ex - er * 0.78, ey - er * 0.78, ex + er * 0.78, ey + er * 0.78), fill=(12, 16, 24, 255))
    draw.ellipse((ex - er * 0.25, ey - er * 0.50, ex + er * 0.30, ey + er * 0.05), fill=(255, 255, 255, 255))

    return img


def animate_fish_wiggle(sprite: Image.Image, swim_phase: float, amp: float = 2.6, facing_left: bool = False) -> Image.Image:
    """
    Apply realistic S-curve swimming undulation to a right-facing fish sprite:
    head stays steady while the rear body & tail wave organically with traveling phase lag.
    """
    sw, sh = sprite.size
    out = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    for x in range(sw):
        # u = 0 at head (right), u = 1 at tail tip (left)
        u = max(0.0, min(1.0, (sw - 1 - x) / float(max(1, sw - 1))))
        dy = amp * (u ** 1.55) * math.sin(2.0 * math.pi * (swim_phase - u * 0.55))
        iy = int(round(dy))
        col = sprite.crop((x, 0, x + 1, sh))
        out.paste(col, (x, iy), col)
    if facing_left:
        out = out.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    return out


def apply_underwater_depth_tint(sprite: Image.Image, water_col: tuple[int, int, int], haze: float) -> Image.Image:
    """Blend distant fish softly toward ocean water color for authentic underwater aerial perspective."""
    if haze <= 0.01:
        return sprite
    r, g, b, a = sprite.split()
    rgb = Image.merge("RGB", (r, g, b))
    tint = Image.new("RGB", sprite.size, water_col)
    blended = Image.blend(rgb, tint, haze)
    br, bg, bb = blended.split()
    return Image.merge("RGBA", (br, bg, bb, a))


def render_ocean_fish_gif(
    out_gif: Path,
    frames_count: int = 180,
    fps: float = 1000.0 / 90.0,
    width: int = 128,
    height: int = 160,
    colors: int = 128,
    bayer_scale: int = 3,
    supersample: int = 2,
    contact_sheet: Path | None = None,
):
    rw = width * supersample
    rh = height * supersample

    bg_ocean = build_ocean_background(rw, rh)
    far_reef = build_far_reef_layer(rw, rh)
    seabed_corals, sand_y = build_seabed_and_corals(rw, rh)

    # Pre-build crisp tropical fish sprites
    sprites = {
        "school": apply_underwater_depth_tint(make_fish_sprite("school", 15, 7), (16, 118, 178), 0.36),
        "bluetang": make_fish_sprite("bluetang", 42, 23),
        "yellowtang": make_fish_sprite("yellowtang", 38, 25),
        "moorish": make_fish_sprite("moorish", 40, 30),
        "clown_lg": make_fish_sprite("clownfish", 34, 18),
        "clown_sm": make_fish_sprite("clownfish", 24, 13),
        "neon": make_fish_sprite("neon", 20, 9),
    }

    # Synchronized distant school of 9 silvery-cyan reef fish (swimming left -> right)
    school_offsets = [
        (0, 0), (-14, -7), (-16, 8), (-29, -12), (-32, 2),
        (-28, 14), (-45, -5), (-48, 9), (-60, 1),
    ]

    # Midground & foreground hero fish definitions (all exact integer laps per loop -> 100% seamless!)
    # (sprite_key, dir_sign (+1=R, -1=L), x0_frac, y_base_frac, bob_amp, bob_cyc, laps, tail_cyc, phase, haze)
    hero_fish = [
        # Royal Blue Tang gliding majestically left -> right in upper-mid water
        ("bluetang", +1, 0.15, 0.33, 14.0, 2, 1, 14, 0.10, 0.08),
        # Golden Yellow Tang gliding right -> left across center
        ("yellowtang", -1, 0.82, 0.48, 12.0, 2, 1, 13, 0.35, 0.05),
        # Moorish Idol gliding gracefully left -> right in sunlit upper reef
        ("moorish", +1, 0.62, 0.24, 10.0, 1, 1, 10, 0.65, 0.12),
        # Clownfish pair swimming playfully right -> left near coral reef & anemone
        ("clown_lg", -1, 0.38, 0.69, 9.0, 3, 1, 16, 0.00, 0.00),
        ("clown_sm", -1, 0.49, 0.73, 8.0, 3, 1, 18, 0.18, 0.00),
        # Two crisp little Neon Tetras darting briskly (2 laps per loop) for lively foreground motion
        ("neon", +1, 0.05, 0.58, 7.0, 4, 2, 22, 0.22, 0.00),
        ("neon", +1, 0.12, 0.62, 6.5, 4, 2, 24, 0.40, 0.00),
        ("neon", -1, 0.72, 0.40, 7.0, 3, 2, 20, 0.75, 0.04),
    ]

    # Rising shimmering air bubbles (exact integer vertical wraps per loop!)
    rng = random.Random(2026)
    bubbles = []
    for i in range(22):
        # Cluster some bubbles rising from corals on left/right + scattered across reef
        if i < 7:
            bx = rng.uniform(rw * 0.10, rw * 0.26)
        elif i < 14:
            bx = rng.uniform(rw * 0.72, rw * 0.90)
        else:
            bx = rng.uniform(rw * 0.24, rw * 0.76)
        bubbles.append({
            "x0": bx,
            "y0": rng.uniform(0.0, 1.0),
            "r": rng.uniform(1.6, 3.8),
            "speed_laps": rng.choice([1, 1, 2, 2]),
            "wobble_amp": rng.uniform(3.0, 7.5),
            "wobble_cyc": rng.choice([2, 3, 4]),
            "phase": rng.uniform(0.0, 1.0),
        })

    # Tiny drifting sunlit marine snow motes
    motes = []
    for _ in range(28):
        motes.append({
            "x0": rng.uniform(0, rw),
            "y0": rng.uniform(rh * 0.08, rh * 0.82),
            "r": rng.uniform(0.6, 1.3),
            "phase": rng.uniform(0.0, 1.0),
            "freq": rng.choice([1, 2]),
        })

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        frame_dir = tmp / "frames"
        frame_dir.mkdir()

        sheet_frames = []
        sheet_indices = {
            0,
            int(frames_count * 0.16),
            int(frames_count * 0.33),
            int(frames_count * 0.50),
            int(frames_count * 0.67),
            int(frames_count * 0.84),
            frames_count - 1,
        }

        for idx in range(frames_count):
            t = idx / float(frames_count)  # strictly [0, 1) -> exact seamless loop!

            # 1. Sunlit ocean gradient + volumetric god-rays + dancing sand caustics
            lit_ocean = draw_sunbeams_and_caustics(bg_ocean, t, rw, rh, sand_y)
            frame = lit_ocean.convert("RGBA")

            # 2. Far hazy reef silhouette
            frame.alpha_composite(far_reef)

            # 3. Distant school of 9 reef fish gliding gracefully in formation
            school_span = rw + 140
            school_lead_x = ((0.10 * school_span + t * school_span) % school_span) - 55
            school_base_y = rh * 0.44 + 14.0 * math.sin(2.0 * math.pi * (t * 2.0))
            school_wiggled = animate_fish_wiggle(sprites["school"], swim_phase=(t * 16.0) % 1.0, amp=1.3, facing_left=False)
            for si, (ox, oy) in enumerate(school_offsets):
                fx = int(round(school_lead_x + ox))
                fy = int(round(school_base_y + oy + 3.0 * math.sin(2.0 * math.pi * (t * 3.0 + si * 0.18))))
                # Wrap cleanly across horizontal loop span
                for wrap_x in (fx, fx - school_span, fx + school_span):
                    if -school_wiggled.width < wrap_x < rw:
                        frame.alpha_composite(school_wiggled, (int(wrap_x), fy))

            # 4. Sunlit sandy seabed + vibrant corals
            frame.alpha_composite(seabed_corals)

            # 5. Midground & foreground hero tropical fish (organic S-wave swimming!)
            for sp_key, d_sign, x0f, ybf, bob_amp, bob_cyc, laps, tail_cyc, ph, haze in hero_fish:
                base_sp = sprites[sp_key]
                if haze > 0.0:
                    base_sp = apply_underwater_depth_tint(base_sp, (14, 112, 174), haze)
                wiggled = animate_fish_wiggle(
                    base_sp,
                    swim_phase=(t * tail_cyc + ph) % 1.0,
                    amp=2.6 if base_sp.width > 35 else 1.8,
                    facing_left=(d_sign < 0),
                )
                margin = wiggled.width + 24
                span = rw + margin * 2
                raw_pos = (x0f * span + d_sign * laps * t * span) % span
                fx = int(round(raw_pos - margin))
                fy = int(round(rh * ybf + bob_amp * math.sin(2.0 * math.pi * (bob_cyc * t + ph)) - wiggled.height / 2.0))
                if -wiggled.width < fx < rw:
                    frame.alpha_composite(wiggled, (fx, fy))

            # 6. Swaying foreground kelp, seagrass, and sea anemone
            draw_swaying_kelp_and_anemone(frame, t, rw, rh)

            # 7. Shimmering rising air bubbles + sunlit marine snow motes
            fx_layer = Image.new("RGBA", (rw, rh), (0, 0, 0, 0))
            fdraw = ImageDraw.Draw(fx_layer)

            for m in motes:
                mx = (m["x0"] + 16.0 * math.sin(2.0 * math.pi * (t + m["phase"]))) % rw
                my = m["y0"] + 6.0 * math.cos(2.0 * math.pi * (m["freq"] * t + m["phase"]))
                alpha = int(round(45 + 55 * (0.5 + 0.5 * math.sin(2.0 * math.pi * (2.0 * t + m["phase"])))))
                mr = m["r"]
                fdraw.ellipse((mx - mr, my - mr, mx + mr, my + mr), fill=(195, 244, 255, alpha))

            b_span = rh * 0.92
            for b in bubbles:
                u = (b["y0"] + b["speed_laps"] * t) % 1.0
                by = rh * 0.90 - u * b_span
                bx = b["x0"] + b["wobble_amp"] * math.sin(2.0 * math.pi * (b["wobble_cyc"] * t + b["phase"]))
                # Smooth fade in at bottom coral & fade out near surface
                env = min(1.0, u / 0.12) * min(1.0, (1.0 - u) / 0.10)
                br = b["r"]
                a_rim = int(round(195 * env))
                a_fill = int(round(58 * env))
                a_spec = int(round(235 * env))
                fdraw.ellipse((bx - br, by - br, bx + br, by + br), fill=(180, 240, 255, a_fill), outline=(215, 248, 255, a_rim), width=1)
                # Crisp white specular highlight dot
                sr = max(0.8, br * 0.32)
                fdraw.ellipse((bx - br * 0.45, by - br * 0.48, bx - br * 0.45 + sr * 2, by - br * 0.48 + sr * 2), fill=(255, 255, 255, a_spec))

            frame.alpha_composite(fx_layer)

            # Convert to RGB & gently enhance vibrancy for backlit ST7735 LCD
            rgb_frame = frame.convert("RGB")
            rgb_frame = ImageEnhance.Contrast(rgb_frame).enhance(1.04)
            out_img = rgb_frame.resize((width, height), Image.Resampling.LANCZOS)
            out_img.save(frame_dir / f"frame_{idx:04d}.png")

            if idx in sheet_indices:
                sheet_frames.append((idx, out_img.copy()))

        # Encode with 2-pass ffmpeg palettegen + paletteuse
        palette_path = tmp / "palette.png"
        pattern = str(frame_dir / "frame_%04d.png")

        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-framerate",
                f"{fps:.6f}",
                "-i",
                pattern,
                "-vf",
                f"palettegen=max_colors={colors}:stats_mode=full",
                str(palette_path),
            ],
            check=True,
        )

        out_gif.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-framerate",
                f"{fps:.6f}",
                "-i",
                pattern,
                "-i",
                str(palette_path),
                "-lavfi",
                f"paletteuse=dither=bayer:bayer_scale={bayer_scale}:diff_mode=rectangle",
                "-loop",
                "0",
                str(out_gif),
            ],
            check=True,
        )

        if contact_sheet is not None and sheet_frames:
            n = len(sheet_frames)
            pad = 8
            scale = 2
            tw_s, th_s = width * scale, height * scale
            sheet = Image.new("RGB", (n * tw_s + (n + 1) * pad, th_s + 2 * pad + 18), (18, 20, 26))
            sd = ImageDraw.Draw(sheet)
            for i, (fidx, fimg) in enumerate(sheet_frames):
                x = pad + i * (tw_s + pad)
                sheet.paste(fimg.resize((tw_s, th_s), Image.Resampling.NEAREST), (x, pad))
                sd.text((x + 4, th_s + pad + 3), f"f{fidx:03d} ({fidx/fps:.1f}s)", fill=(210, 220, 235))
            contact_sheet.parent.mkdir(parents=True, exist_ok=True)
            sheet.save(contact_sheet)

    size_kb = out_gif.stat().st_size / 1024.0
    print(f"Done: {out_gif}")
    print(f"  Resolution : {width}x{height}")
    print(f"  Frames     : {frames_count} @ {fps:.2f} fps ({frames_count/fps:.2f}s exact seamless ocean loop)")
    print(f"  File size  : {size_kb:.1f} KB ({out_gif.stat().st_size:,} bytes)")


def main():
    parser = argparse.ArgumentParser(description="Create seamless tropical ocean & fish GIF for ESP32 ST7735.")
    parser.add_argument("output", type=Path, help="Output GIF path")
    parser.add_argument("--frames", type=int, default=180, help="Total frames (default: 180)")
    parser.add_argument(
        "--fps",
        type=float,
        default=1000.0 / 90.0,
        help="Frames per second (default: 11.11 -> 90ms/frame, 16.2s loop)",
    )
    parser.add_argument("--width", type=int, default=128, help="Output width (default: 128)")
    parser.add_argument("--height", type=int, default=160, help="Output height (default: 160)")
    parser.add_argument("--colors", type=int, default=128, help="Max GIF palette colors (default: 128)")
    parser.add_argument("--bayer-scale", type=int, default=3, help="Bayer dither scale 0-5 (default: 3)")
    parser.add_argument("--supersample", type=int, default=2, help="Supersample factor (default: 2)")
    parser.add_argument("--contact-sheet", type=Path, default=None, help="Optional contact sheet PNG")
    args = parser.parse_args()

    if shutil.which("ffmpeg") is None:
        sys.exit("Error: ffmpeg is required.")

    render_ocean_fish_gif(
        out_gif=args.output,
        frames_count=args.frames,
        fps=args.fps,
        width=args.width,
        height=args.height,
        colors=args.colors,
        bayer_scale=args.bayer_scale,
        supersample=args.supersample,
        contact_sheet=args.contact_sheet,
    )


if __name__ == "__main__":
    main()
