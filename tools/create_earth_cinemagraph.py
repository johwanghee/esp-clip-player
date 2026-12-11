#!/usr/bin/env python3
"""
Generate a mathematically 100% seamless looping Earth-from-orbit cinemagraph GIF
optimized for ESP32-C3 SuperMini + ST7735 128x160 SPI LCD.

Features:
  - Clean 4:5 crop (removes bottom-right watermark, golden-ratio Earth horizon)
  - Counter-clockwise perspective-foreshortened typhoon vortex:
      * Dual-phase sin^2 seamless rotation of real cloud structure (inner core + outer bands)
      * Continuous 360-degree rotating sunlit spiral cloud wisps (exact 1-turn/loop)
  - Tight, photographic traveling orbital sunlight shimmer along the curved blue limb
  - Delicate, realistic multi-harmonic twinkling deep-space starfield
  - Two subtle shooting stars (meteors) + smooth orbiting ISS/satellite glint
  - Supersampled rendering (360x450 -> 128x160 Lanczos) + 2-pass 256-color ffmpeg palette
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


def build_horizon_profile(base_rgb: Image.Image) -> list[float]:
    """Fit a smooth quadratic curve y_h(x) to the Earth's glowing blue horizon."""
    w, h = base_rgb.size
    px = base_rgb.load()
    samples = []
    for x in range(8, w - 8, 8):
        for y in range(40, h - 40):
            r, g, b = px[x, y]
            if b > 95 and b > r + 25:
                samples.append((x, y))
                break

    if len(samples) < 5:
        return [184.0 + 0.00050 * ((x - w * 0.51) ** 2) for x in range(w)]

    n = float(len(samples))
    sx = sum(x for x, _ in samples)
    sx2 = sum(x * x for x, _ in samples)
    sx3 = sum(x ** 3 for x, _ in samples)
    sx4 = sum(x ** 4 for x, _ in samples)
    sy = sum(y for _, y in samples)
    sxy = sum(x * y for x, y in samples)
    sx2y = sum(x * x * y for x, y in samples)

    m = [
        [sx4, sx3, sx2],
        [sx3, sx2, sx],
        [sx2, sx, n],
    ]
    v = [sx2y, sxy, sy]

    def det3(a):
        return (
            a[0][0] * (a[1][1] * a[2][2] - a[1][2] * a[2][1])
            - a[0][1] * (a[1][0] * a[2][2] - a[1][2] * a[2][0])
            + a[0][2] * (a[1][0] * a[2][1] - a[1][1] * a[2][0])
        )

    d = det3(m)
    if abs(d) < 1e-9:
        return [184.0 + 0.00050 * ((x - w * 0.51) ** 2) for x in range(w)]

    def replace_col(mat, col_idx, vec):
        out = [row[:] for row in mat]
        for i in range(3):
            out[i][col_idx] = vec[i]
        return out

    a = det3(replace_col(m, 0, v)) / d
    b = det3(replace_col(m, 1, v)) / d
    c = det3(replace_col(m, 2, v)) / d
    return [a * x * x + b * x + c for x in range(w)]


def build_spiral_wisps_circle(sq: int, max_r: float) -> Image.Image:
    """
    Create delicate, sunlit logarithmic spiral cloud wisps on a circular canvas.
    Because it rotates a full 360 degrees (or 180 degrees for 2-fold symmetry)
    over the loop, it gives crisp, unmistakable continuous vortex motion with
    zero phase-fading.
    """
    canvas = Image.new("L", (sq, sq), 0)
    draw = ImageDraw.Draw(canvas)
    cx = sq / 2.0
    cy = sq / 2.0

    # 3 primary spiral arms + 3 secondary finer filaments (exact 3-fold rotational symmetry ->
    # 120 deg rotation is already a 100% seamless loop, giving gentle realistic angular speed!)
    for arm in range(3):
        base_theta = arm * (2.0 * math.pi / 3.0)
        # Primary bright cloud arm
        pts = []
        steps = 48
        for s in range(steps):
            u = s / float(steps - 1)  # 0 (near eye) -> 1 (outer band)
            r = max_r * (0.14 + 0.78 * u)
            # Counter-clockwise inflow spiral (Northern Hemisphere cyclone)
            theta = base_theta - u * 2.55
            x = cx + r * math.cos(theta)
            y = cy + r * math.sin(theta)
            pts.append((x, y, u))
        for s in range(len(pts) - 1):
            x0, y0, u0 = pts[s]
            x1, y1, _ = pts[s + 1]
            env = math.sin(math.pi * u0) ** 0.8
            val = int(round(88 * env))
            w = max(2, int(round(6.5 * (0.45 + 0.55 * env))))
            draw.line((x0, y0, x1, y1), fill=val, width=w)

        # Secondary delicate outer wisp offset by 45 deg
        pts2 = []
        for s in range(36):
            u = s / 35.0
            r = max_r * (0.28 + 0.66 * u)
            theta = base_theta + 0.85 - u * 2.1
            pts2.append((cx + r * math.cos(theta), cy + r * math.sin(theta), u))
        for s in range(len(pts2) - 1):
            x0, y0, u0 = pts2[s]
            x1, y1, _ = pts2[s + 1]
            env = math.sin(math.pi * u0) ** 1.1
            val = int(round(58 * env))
            w = max(1, int(round(4.0 * env)))
            draw.line((x0, y0, x1, y1), fill=val, width=w)

    return canvas.filter(ImageFilter.GaussianBlur(radius=3.5))


def prepare_typhoon_assets(
    base_rgb: Image.Image,
    cx: int,
    cy: int,
    rx: int,
    ry: int,
):
    """
    Extract the foreshortened elliptical typhoon region, stretch it into a true circle
    for perspective-accurate C-speed BICUBIC rotation, and build masks + spiral wisps.
    """
    aspect = rx / float(ry)
    pad_x = rx + 26
    pad_y = int(round(ry + 26 / aspect)) + 16
    x0, y0 = cx - pad_x, cy - pad_y
    x1, y1 = cx + pad_x, cy + pad_y

    patch = base_rgb.crop((x0, y0, x1, y1))
    pw, ph = patch.size

    circ_w = pw
    circ_h = int(round(ph * aspect))
    sq = max(circ_w, circ_h)
    if sq % 2 == 1:
        sq += 1

    stretched = patch.resize((circ_w, circ_h), Image.Resampling.BICUBIC)
    circle_canvas = Image.new("RGB", (sq, sq), (0, 0, 0))
    ox = (sq - circ_w) // 2
    oy = (sq - circ_h) // 2
    circle_canvas.paste(stretched, (ox, oy))

    wisps_circle = build_spiral_wisps_circle(sq, max_r=rx * 0.96)

    px_patch = patch.load()
    inner_mask = Image.new("L", (pw, ph), 0)
    outer_mask = Image.new("L", (pw, ph), 0)
    wisp_mask = Image.new("L", (pw, ph), 0)
    im_px = inner_mask.load()
    om_px = outer_mask.load()
    wm_px = wisp_mask.load()

    pcx = pw / 2.0
    pcy = ph / 2.0

    for y in range(ph):
        dy = (y - pcy) / float(ry)
        for x in range(pw):
            dx = (x - pcx) / float(rx)
            r = math.hypot(dx, dy)
            if r >= 1.05:
                continue

            red, grn, blu = px_patch[x, y]
            lum = (0.30 * red + 0.59 * grn + 0.11 * blu) / 255.0
            cloud_w = max(0.0, min(1.0, (lum - 0.32) / 0.42))
            cloud_w = 0.25 + 0.75 * (cloud_w ** 0.85)

            if r < 0.58:
                inner_r = 0.5 * (1.0 + math.cos(math.pi * min(1.0, r / 0.58)))
                im_px[x, y] = int(round(255 * inner_r * cloud_w * 0.94))

            if r < 1.02:
                outer_env = 0.5 * (1.0 + math.cos(math.pi * min(1.0, r / 1.02)))
                ring_w = max(0.0, min(1.0, (r - 0.16) / 0.28))
                om_px[x, y] = int(round(255 * outer_env * ring_w * cloud_w * 0.86))
                # Wisp mask: smooth annular fade leaving calm eye center
                eye_hole = max(0.0, min(1.0, (r - 0.08) / 0.16))
                wm_px[x, y] = int(round(255 * outer_env * eye_hole * (0.40 + 0.60 * cloud_w)))

    inner_mask = inner_mask.filter(ImageFilter.GaussianBlur(radius=2.0))
    outer_mask = outer_mask.filter(ImageFilter.GaussianBlur(radius=2.5))
    wisp_mask = wisp_mask.filter(ImageFilter.GaussianBlur(radius=2.0))

    return {
        "box": (x0, y0, x1, y1),
        "pw": pw,
        "ph": ph,
        "circ_w": circ_w,
        "circ_h": circ_h,
        "ox": ox,
        "oy": oy,
        "circle_canvas": circle_canvas,
        "wisps_circle": wisps_circle,
        "inner_mask": inner_mask,
        "outer_mask": outer_mask,
        "wisp_mask": wisp_mask,
    }


def rotate_circle_to_patch(circle_img: Image.Image, assets: dict, angle_deg: float) -> Image.Image:
    """Rotate circular asset counter-clockwise (+angle in Pillow) and squash back to ellipse."""
    rotated = circle_img.rotate(
        angle_deg,
        resample=Image.Resampling.BICUBIC,
        expand=False,
    )
    ox, oy = assets["ox"], assets["oy"]
    cropped = rotated.crop((ox, oy, ox + assets["circ_w"], oy + assets["circ_h"]))
    return cropped.resize((assets["pw"], assets["ph"]), Image.Resampling.BICUBIC)


def build_limb_glow_base(w: int, h: int, horizon_y: list[float]) -> Image.Image:
    """Precompute a tight, photographic curved atmospheric glow mask along the Earth's limb."""
    mask = Image.new("L", (w, h), 0)
    px = mask.load()
    for x in range(w):
        hy = horizon_y[x]
        y_min = max(0, int(hy - 24))
        y_max = min(h - 1, int(hy + 22))
        for y in range(y_min, y_max + 1):
            dy = y - hy
            sigma = 7.5 if dy < 0 else 11.0
            val = math.exp(-0.5 * (dy / sigma) ** 2)
            px[x, y] = int(round(255 * val))
    return mask


def generate_stars(w: int, horizon_y: list[float], seed: int = 2026):
    """Generate a fine, photographic deep-space starfield strictly above Earth's limb."""
    rng = random.Random(seed)
    stars = []

    palette = [
        (248, 250, 255),  # crisp star white
        (195, 224, 255),  # blue-white O/B star
        (180, 212, 255),  # pale cyan-white
        (255, 236, 206),  # warm K/G star
    ]

    for i in range(44):
        x = rng.uniform(10, w - 10)
        hy = horizon_y[min(w - 1, max(0, int(x)))]
        y = rng.uniform(10, hy - 22)
        is_hero = i < 5
        # Fine radii tuned so 360x450 -> 128x160 yields crisp 1px pinpoints, not blocky dots
        radius = rng.uniform(1.15, 1.50) if is_hero else rng.uniform(0.55, 0.95)
        base_b = rng.uniform(0.45, 0.68) if is_hero else rng.uniform(0.14, 0.42)
        amp = rng.uniform(0.22, 0.34) if is_hero else rng.uniform(0.14, 0.32)
        freq = rng.choice([1, 2, 2, 3, 3, 4])
        phase = rng.uniform(0.0, 1.0)
        color = rng.choice(palette)
        stars.append({
            "x": x,
            "y": y,
            "r": radius,
            "base": base_b,
            "amp": amp,
            "freq": freq,
            "phase": phase,
            "color": color,
            "hero": is_hero,
        })
    return stars


def draw_shooting_star(
    overlay: Image.Image,
    t: float,
    t_start: float,
    t_end: float,
    p0: tuple[float, float],
    p1: tuple[float, float],
    tail_frac: float = 0.28,
    color: tuple[int, int, int] = (225, 246, 255),
    width_scale: float = 1.0,
):
    """Draw a smooth fading meteor streak cleanly contained within [t_start, t_end]."""
    if t < t_start or t > t_end:
        return
    u = (t - t_start) / (t_end - t_start)
    env = math.sin(math.pi * u) ** 0.72

    head_u = 1.0 - (1.0 - u) ** 1.25
    tail_u = max(0.0, head_u - tail_frac * (0.4 + 0.6 * math.sin(math.pi * u)))

    x0, y0 = p0
    x1, y1 = p1
    hx = x0 + (x1 - x0) * head_u
    hy = y0 + (y1 - y0) * head_u
    tx = x0 + (x1 - x0) * tail_u
    ty = y0 + (y1 - y0) * tail_u

    draw = ImageDraw.Draw(overlay)
    segments = 16
    for s in range(segments):
        f0 = s / segments
        f1 = (s + 1) / segments
        sx0 = tx + (hx - tx) * f0
        sy0 = ty + (hy - ty) * f0
        sx1 = tx + (hx - tx) * f1
        sy1 = ty + (hy - ty) * f1
        b = env * (f1 ** 1.9)
        col = tuple(int(round(c * b)) for c in color)
        w = max(1, int(round((0.8 + 1.6 * f1) * width_scale)))
        draw.line((sx0, sy0, sx1, sy1), fill=col, width=w)

    hr = 1.85 * width_scale
    head_col = tuple(int(round(min(255, c * env * 1.15))) for c in (255, 255, 255))
    draw.ellipse((hx - hr, hy - hr, hx + hr, hy + hr), fill=head_col)


def draw_orbiting_satellite(overlay: Image.Image, t: float, w: int, horizon_y: list[float]):
    """Draw a subtle, realistic ISS/satellite glint gliding along a gentle orbital arc."""
    t_start, t_end = 0.32, 0.88
    if t < t_start or t > t_end:
        return
    u = (t - t_start) / (t_end - t_start)
    env = math.sin(math.pi * u) ** 1.35

    x = -12.0 + (w + 24.0) * u
    xi = min(w - 1, max(0, int(x)))
    y = horizon_y[xi] - 54.0 - 16.0 * math.sin(math.pi * u)

    glint = 0.78 + 0.22 * math.sin(2.0 * math.pi * (u * 3.0))
    b = env * glint

    draw = ImageDraw.Draw(overlay)
    r_halo = 2.6
    halo_col = (int(95 * b), int(155 * b), int(225 * b))
    draw.ellipse((x - r_halo, y - r_halo, x + r_halo, y + r_halo), fill=halo_col)
    r_core = 1.25
    core_col = (int(255 * b), int(248 * b), int(230 * b))
    draw.ellipse((x - r_core, y - r_core, x + r_core, y + r_core), fill=core_col)


def build_high_cloud_layer(w: int, h: int, horizon_y: list[float], seed: int = 11) -> Image.Image:
    """Create a horizontally tileable subtle high-altitude cirrus cloud texture."""
    rng = random.Random(seed)
    tex = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(tex)
    for _ in range(34):
        cx = rng.uniform(0, w)
        cy = rng.uniform(210, h - 15)
        rx = rng.uniform(22, 62)
        ry = rng.uniform(4, 11)
        alpha = rng.randint(12, 26)
        for shift in (-w, 0, w):
            draw.ellipse(
                (cx + shift - rx, cy - ry, cx + shift + rx, cy + ry),
                fill=alpha,
            )
    tex = tex.filter(ImageFilter.GaussianBlur(radius=7.5))

    mask = Image.new("L", (w, h), 0)
    mpx = mask.load()
    for x in range(w):
        hy = horizon_y[x] + 18
        for y in range(int(hy), h):
            fade = min(1.0, (y - hy) / 45.0)
            mpx[x, y] = int(round(255 * fade))
    return ImageChops.multiply(tex, mask)


def render_cinemagraph(
    src_path: Path,
    out_gif: Path,
    frames_count: int = 160,
    fps: float = 1000.0 / 60.0,
    width: int = 128,
    height: int = 160,
    colors: int = 256,
    contact_sheet: Path | None = None,
):
    raw = Image.open(src_path).convert("RGB")
    rw, rh = raw.size

    crop_w = rw
    crop_h = int(round(crop_w * height / float(width)))  # 360 -> 450
    crop_y0 = 85 if rh >= 535 else max(0, (rh - crop_h) // 2)
    base = raw.crop((0, crop_y0, crop_w, crop_y0 + crop_h))

    # Balanced ST7735 LCD polish (vivid Earth blues & crisp space blacks)
    base = ImageEnhance.Color(base).enhance(1.10)
    base = ImageEnhance.Contrast(base).enhance(1.05)

    bw, bh = base.size
    horizon_y = build_horizon_profile(base)

    typhoon = prepare_typhoon_assets(
        base,
        cx=int(round(198 * bw / 360.0)),
        cy=int(round(271 * bh / 450.0)),
        rx=int(round(74 * bw / 360.0)),
        ry=int(round(32 * bh / 450.0)),
    )
    wisp_tint = Image.new("RGB", (typhoon["pw"], typhoon["ph"]), (225, 240, 255))
    limb_mask = build_limb_glow_base(bw, bh, horizon_y)
    stars = generate_stars(bw, horizon_y, seed=2026)
    cirrus_tex = build_high_cloud_layer(bw, bh, horizon_y, seed=11)
    cirrus_rgb_tint = Image.new("RGB", (bw, bh), (210, 232, 255))

    lm_px = limb_mask.load()
    limb_rows = []
    for x in range(bw):
        hy = horizon_y[x]
        y_min = max(0, int(hy - 24))
        y_max = min(bh - 1, int(hy + 22))
        limb_rows.append((y_min, y_max))

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        frame_dir = tmp / "frames"
        frame_dir.mkdir()

        sheet_frames = []
        sheet_indices = {
            0,
            int(frames_count * 0.19),
            int(frames_count * 0.35),
            int(frames_count * 0.52),
            int(frames_count * 0.70),
            int(frames_count * 0.85),
            frames_count - 1,
        }

        for idx in range(frames_count):
            t = idx / float(frames_count)  # strictly [0, 1) -> exact loop!
            frame = base.copy()

            # ------------------------------------------------------------------
            # 1. Counter-clockwise typhoon vortex:
            #    (a) Dual-phase sin^2 seamless rotation of real cloud structure
            #    (b) Continuous 3-fold symmetric spiral wisps (+120 deg/loop -> exact!)
            # ------------------------------------------------------------------
            p_in_a = (3.0 * t) % 1.0
            p_in_b = (3.0 * t + 0.5) % 1.0
            w_in_b = math.sin(math.pi * p_in_b) ** 2
            ang_in_a = (p_in_a - 0.5) * 34.0
            ang_in_b = (p_in_b - 0.5) * 34.0

            rot_in_a = rotate_circle_to_patch(typhoon["circle_canvas"], typhoon, ang_in_a)
            rot_in_b = rotate_circle_to_patch(typhoon["circle_canvas"], typhoon, ang_in_b)
            blended_in = Image.blend(rot_in_a, rot_in_b, w_in_b)

            p_out_a = (2.0 * t) % 1.0
            p_out_b = (2.0 * t + 0.5) % 1.0
            w_out_b = math.sin(math.pi * p_out_b) ** 2
            ang_out_a = (p_out_a - 0.5) * 26.0
            ang_out_b = (p_out_b - 0.5) * 26.0

            rot_out_a = rotate_circle_to_patch(typhoon["circle_canvas"], typhoon, ang_out_a)
            rot_out_b = rotate_circle_to_patch(typhoon["circle_canvas"], typhoon, ang_out_b)
            blended_out = Image.blend(rot_out_a, rot_out_b, w_out_b)

            box = typhoon["box"]
            frame.paste(blended_out, box[:2], typhoon["outer_mask"])
            frame.paste(blended_in, box[:2], typhoon["inner_mask"])

            # Continuous 3-fold symmetric sunlit spiral wisps (120 deg = 100% seamless!)
            wisp_rot = rotate_circle_to_patch(typhoon["wisps_circle"], typhoon, 120.0 * t)
            wisp_masked = ImageChops.multiply(wisp_rot, typhoon["wisp_mask"])
            wisp_rgb = ImageChops.multiply(wisp_tint, wisp_masked.convert("RGB"))
            local_crop = frame.crop(box)
            local_with_wisps = ImageChops.screen(
                local_crop,
                ImageEnhance.Brightness(wisp_rgb).enhance(0.55),
            )
            frame.paste(local_with_wisps, box[:2])

            # ------------------------------------------------------------------
            # 2. Subtle high-altitude cirrus cloud drift (horizontally seamless)
            # ------------------------------------------------------------------
            shift_x = int(round(t * bw)) % bw
            shifted_cirrus = ImageChops.offset(cirrus_tex, shift_x, 0)
            cirrus_layer = ImageChops.multiply(cirrus_rgb_tint, shifted_cirrus.convert("RGB"))
            frame = ImageChops.screen(frame, ImageEnhance.Brightness(cirrus_layer).enhance(0.28))

            # ------------------------------------------------------------------
            # 3. Tight orbital sunlight shimmer gliding across the curved blue limb
            # ------------------------------------------------------------------
            glow = Image.new("RGB", (bw, bh), (0, 0, 0))
            gpx = glow.load()
            breath = 0.82 + 0.18 * math.sin(2.0 * math.pi * t)
            for x in range(bw):
                wave = 0.5 + 0.5 * math.cos(2.0 * math.pi * (t - x / float(bw)))
                crest = wave ** 2.2
                strength = (0.20 + 0.80 * crest) * breath
                y_min, y_max = limb_rows[x]
                for y in range(y_min, y_max + 1):
                    m = lm_px[x, y]
                    if m > 4:
                        k = (m / 255.0) * strength
                        # Subtle warm-white sunlit core at the traveling wave crest
                        warm = (m / 255.0) * (crest ** 2.5) * breath
                        gpx[x, y] = (
                            int(16 * k + 34 * warm),
                            int(60 * k + 38 * warm),
                            int(115 * k + 28 * warm),
                        )
            frame = ImageChops.add(frame, glow)

            # ------------------------------------------------------------------
            # 4. Fine twinkling starfield + shooting stars + orbiting satellite
            # ------------------------------------------------------------------
            sky = Image.new("RGB", (bw, bh), (0, 0, 0))
            sdraw = ImageDraw.Draw(sky)

            for st in stars:
                tw = st["base"] + st["amp"] * math.sin(
                    2.0 * math.pi * (st["freq"] * t + st["phase"])
                )
                tw = max(0.03, min(1.0, tw))
                col = tuple(int(round(c * tw)) for c in st["color"])
                sx, sy, sr = st["x"], st["y"], st["r"]
                if st["hero"]:
                    flare = tuple(int(round(c * tw * 0.35)) for c in st["color"])
                    arm = sr * 2.0
                    sdraw.line((sx - arm, sy, sx + arm, sy), fill=flare, width=1)
                    sdraw.line((sx, sy - arm, sx, sy + arm), fill=flare, width=1)
                sdraw.ellipse((sx - sr, sy - sr, sx + sr, sy + sr), fill=col)

            # Shooting Star #1 (upper-right sky)
            draw_shooting_star(
                sky,
                t,
                t_start=0.14,
                t_end=0.27,
                p0=(bw * 0.90, bh * 0.07),
                p1=(bw * 0.52, bh * 0.24),
                tail_frac=0.30,
                color=(220, 244, 255),
                width_scale=1.0,
            )

            # Shooting Star #2 (upper-left sky)
            draw_shooting_star(
                sky,
                t,
                t_start=0.66,
                t_end=0.77,
                p0=(bw * 0.14, bh * 0.10),
                p1=(bw * 0.38, bh * 0.23),
                tail_frac=0.24,
                color=(255, 244, 224),
                width_scale=0.82,
            )

            # Orbiting ISS / satellite glint
            draw_orbiting_satellite(sky, t, bw, horizon_y)

            sky_bloom = sky.filter(ImageFilter.GaussianBlur(radius=1.0))
            frame = ImageChops.add(frame, sky)
            frame = ImageChops.add(frame, ImageEnhance.Brightness(sky_bloom).enhance(0.40))

            out_img = frame.resize((width, height), Image.Resampling.LANCZOS)
            out_img.save(frame_dir / f"frame_{idx:04d}.png")

            if idx in sheet_indices:
                sheet_frames.append((idx, out_img.copy()))

        # Encode with 2-pass 256-color ffmpeg palettegen/paletteuse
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
                f"palettegen=max_colors={colors}:stats_mode=diff",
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
                "paletteuse=dither=bayer:bayer_scale=2:diff_mode=rectangle",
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
            tw, th = width * scale, height * scale
            sheet = Image.new("RGB", (n * tw + (n + 1) * pad, th + 2 * pad + 18), (18, 20, 26))
            sd = ImageDraw.Draw(sheet)
            for i, (fidx, fimg) in enumerate(sheet_frames):
                x = pad + i * (tw + pad)
                sheet.paste(fimg.resize((tw, th), Image.Resampling.NEAREST), (x, pad))
                sd.text((x + 4, th + pad + 3), f"f{fidx:03d} ({fidx/fps:.1f}s)", fill=(210, 220, 235))
            contact_sheet.parent.mkdir(parents=True, exist_ok=True)
            sheet.save(contact_sheet)

    size_kb = out_gif.stat().st_size / 1024.0
    print(f"Done: {out_gif}")
    print(f"  Resolution : {width}x{height}")
    print(f"  Frames     : {frames_count} @ {fps:.2f} fps ({frames_count/fps:.2f}s exact seamless loop)")
    print(f"  File size  : {size_kb:.1f} KB ({out_gif.stat().st_size:,} bytes)")


def main():
    parser = argparse.ArgumentParser(description="Create seamless Earth-from-orbit cinemagraph GIF.")
    parser.add_argument("input", type=Path, help="Source image path (e.g. Earth from space PNG/JPG)")
    parser.add_argument("output", type=Path, help="Output GIF path")
    parser.add_argument("--frames", type=int, default=160, help="Total frames (default: 160)")
    parser.add_argument(
        "--fps",
        type=float,
        default=1000.0 / 60.0,
        help="Frames per second (default: 16.67 -> exact 60ms GIF delay)",
    )
    parser.add_argument("--width", type=int, default=128, help="Output width (default: 128)")
    parser.add_argument("--height", type=int, default=160, help="Output height (default: 160)")
    parser.add_argument("--colors", type=int, default=256, help="Max GIF palette colors (default: 256)")
    parser.add_argument("--contact-sheet", type=Path, default=None, help="Optional contact sheet PNG for visual QA")
    args = parser.parse_args()

    if shutil.which("ffmpeg") is None:
        sys.exit("Error: ffmpeg is required.")

    render_cinemagraph(
        src_path=args.input,
        out_gif=args.output,
        frames_count=args.frames,
        fps=args.fps,
        width=args.width,
        height=args.height,
        colors=args.colors,
        contact_sheet=args.contact_sheet,
    )


if __name__ == "__main__":
    main()
