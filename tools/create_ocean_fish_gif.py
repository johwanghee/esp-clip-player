#!/usr/bin/env python3
"""
Generate a 100% photorealistic, mathematically seamless looping Underwater Tropical
Reef & Swimming Fish GIF optimized for ESP32-C3 SuperMini + ST7735 128x160 SPI LCD.

Pipeline:
  1. Crops an HD underwater coral reef photograph cleanly to 4:5 portrait.
  2. Extracts 4 photorealistic tropical fish (Ocellaris Clownfish, Regal Blue Tang,
     Yellow Tang, Moorish Idol) from a solid-magenta (#FF00FF) studio macro sheet
     using precision chroma-keying + edge despill (zero pink halo).
  3. Animates the underwater environment with mathematically periodic loops:
       - Subtle rippling water-surface refraction wave (top 24%)
       - Radiating diagonal volumetric sunbeam shimmer matched to the photo's rays
       - Dancing underwater caustic light shimmer on the sandy seabed
       - Gentle subtle swaying displacement on foreground seagrass/corals
  4. Composites multi-depth photorealistic swimming fish:
       - Distant hazy school of 7 reef fish gliding in the deep blue background
       - Midground hero fish (Moorish Idol, Regal Blue Tang, Yellow Tang, Clownfish pair)
         with smooth S-curve body/tail swimming undulation, underwater cyan-blue ambient
         color grading, and dynamic sunbeam highlight catchlight
       - Delicate translucent rising micro-bubbles & sunlit marine snow motes
  5. Renders at 2x supersampling (256x320 -> 128x160 Lanczos) and encodes via
     2-pass ffmpeg palettegen/paletteuse into a compact <1.2MB GIF89a.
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


def extract_fish_from_magenta(quadrant: Image.Image, target_w: int) -> Image.Image:
    """
    Extract a photorealistic fish cleanly from a solid #FF00FF magenta studio sheet
    with accurate edge despill so zero magenta fringe survives downscaling.
    """
    rgb = quadrant.convert("RGB")
    w, h = rgb.size
    px = rgb.load()

    rgba = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    opx = rgba.load()

    # Step 1: Compute magenta chroma score mag = min(R, B) - G and despill semi-transparent edges
    for y in range(h):
        for x in range(w):
            r, g, b = px[x, y]
            mag = min(r, b) - g
            if mag >= 72:
                continue  # pure magenta background
            elif mag <= 14:
                # Fully opaque fish pixel (still softly clamp any tiny JPEG magenta leak)
                if mag > 4:
                    cap = g + 4
                    r = min(r, cap) if r > g else r
                    b = min(b, cap) if b > g else b
                opx[x, y] = (r, g, b, 255)
            else:
                # Smooth anti-aliased edge transition + full magenta spill removal
                a = 1.0 - (mag - 14.0) / (72.0 - 14.0)
                a = max(0.0, min(1.0, a))
                # Subtract background magenta contribution (255, 0, 255) * (1 - a)
                if a > 0.08:
                    dr = max(0, min(255, int(round((r - 255.0 * (1.0 - a)) / a))))
                    db = max(0, min(255, int(round((b - 255.0 * (1.0 - a)) / a))))
                    dg = g
                    # Clamp any residual pink spill so min(R, B) never exceeds G + 4
                    if min(dr, db) > dg + 4:
                        cap = dg + 4
                        if dr > cap and db > cap:
                            dr = min(dr, cap)
                            db = min(db, cap)
                    opx[x, y] = (dr, dg, db, int(round(a * 255)))

    # Step 2: Lightly tighten alpha by 1px at full HD resolution before downscaling
    # to completely eliminate JPEG compression ringing around fins
    r_ch, g_ch, b_ch, a_ch = rgba.split()
    a_eroded = a_ch.filter(ImageFilter.MinFilter(3))
    a_clean = Image.blend(a_ch, a_eroded, 0.55)
    rgba = Image.merge("RGBA", (r_ch, g_ch, b_ch, a_clean))

    # Step 3: Crop tightly to the fish bounding box with generous padding for tail wiggle
    bbox = rgba.getbbox()
    if bbox is None:
        return Image.new("RGBA", (target_w, max(16, target_w // 2)), (0, 0, 0, 0))
    cropped = rgba.crop(bbox)
    cw, ch = cropped.size
    target_h = max(8, int(round(ch * (target_w / float(cw)))))
    resized = cropped.resize((target_w, target_h), Image.Resampling.LANCZOS)

    # Pad vertically so S-curve swimming undulation never clips dorsal/ventral fins
    pad_y = max(6, int(round(target_h * 0.25)))
    pad_x = 4
    padded = Image.new("RGBA", (target_w + pad_x * 2, target_h + pad_y * 2), (0, 0, 0, 0))
    padded.paste(resized, (pad_x, pad_y), resized)
    return padded


def grade_fish_underwater(
    sprite: Image.Image,
    water_col: tuple[int, int, int],
    depth_haze: float = 0.14,
    contrast: float = 1.04,
    blur_radius: float = 0.0,
) -> Image.Image:
    """
    Color-grade a studio-lit fish photograph into realistic underwater reef lighting
    (ambient water absorption tint + distance haze + optional distance softness).
    """
    r, g, b, a = sprite.split()
    rgb = Image.merge("RGB", (r, g, b))

    # Subtle natural underwater red-channel attenuation (water absorbs red faster than blue!)
    px = rgb.load()
    w, h = rgb.size
    red_atten = 1.0 - depth_haze * 0.45
    green_boost = 1.0 + depth_haze * 0.04
    blue_boost = 1.0 + depth_haze * 0.10
    for y in range(h):
        for x in range(w):
            cr, cg, cb = px[x, y]
            px[x, y] = (
                min(255, int(cr * red_atten)),
                min(255, int(cg * green_boost)),
                min(255, int(cb * blue_boost)),
            )

    if contrast != 1.0:
        rgb = ImageEnhance.Contrast(rgb).enhance(contrast)

    if depth_haze > 0.01:
        tint = Image.new("RGB", rgb.size, water_col)
        rgb = Image.blend(rgb, tint, depth_haze)

    r2, g2, b2 = rgb.split()
    out = Image.merge("RGBA", (r2, g2, b2, a))
    if blur_radius > 0.05:
        out = out.filter(ImageFilter.GaussianBlur(radius=blur_radius))
    return out


def animate_fish_sway(
    sprite: Image.Image,
    swim_phase: float,
    amp: float = 2.4,
    facing_left: bool = False,
    sunbeam_boost: float = 1.0,
) -> Image.Image:
    """
    Apply realistic S-wave swimming undulation along the fish body (head steady,
    posterior body & caudal fin sweeping smoothly with traveling phase lag)
    plus subtle dynamic sunbeam catchlight as the fish passes through sunlit water.
    """
    sw, sh = sprite.size
    out = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    for x in range(sw):
        # u = 0 at snout (right), u = 1 at tail tip (left)
        u = max(0.0, min(1.0, (sw - 1 - x) / float(max(1, sw - 1))))
        dy = amp * (u ** 1.55) * math.sin(2.0 * math.pi * (swim_phase - u * 0.52))
        iy = int(round(dy))
        col = sprite.crop((x, 0, x + 1, sh))
        out.paste(col, (x, iy), col)

    if facing_left:
        out = out.transpose(Image.Transpose.FLIP_LEFT_RIGHT)

    if abs(sunbeam_boost - 1.0) > 0.01:
        r, g, b, a = out.split()
        rgb = ImageEnhance.Brightness(Image.merge("RGB", (r, g, b))).enhance(sunbeam_boost)
        r2, g2, b2 = rgb.split()
        out = Image.merge("RGBA", (r2, g2, b2, a))

    return out


def precompute_water_caustic_masks(bg: Image.Image) -> tuple[Image.Image, Image.Image]:
    """
    Analyze the real reef photo to build:
      - sand_mask: highlights the sunlit white sandy seabed in the bottom half
      - sunbeam_template: natural volumetric light shafts matching the photo's top-left sun
    """
    w, h = bg.size
    px = bg.load()
    sand_mask = Image.new("L", (w, h), 0)
    spx = sand_mask.load()
    for y in range(int(h * 0.62), h):
        depth_w = min(1.0, (y - h * 0.62) / (h * 0.14))
        for x in range(w):
            r, g, b = px[x, y]
            lum = (0.30 * r + 0.59 * g + 0.11 * b) / 255.0
            # Bright sandy bottom pixels get dancing caustic shimmer
            if lum > 0.36:
                v = min(1.0, (lum - 0.36) / 0.42) * depth_w
                spx[x, y] = int(round(255 * v))
    sand_mask = sand_mask.filter(ImageFilter.GaussianBlur(radius=3.0))
    return sand_mask


def apply_living_water_bg(
    base_bg: Image.Image,
    sand_mask: Image.Image,
    t: float,
) -> Image.Image:
    """
    Bring the real underwater photograph to life with mathematically periodic motion:
      1. Subtle organic wave-refraction ripple on the water surface (top 24%)
         and very gentle current sway on bottom-edge seagrass
      2. Breathing volumetric sunbeams radiating from the real top-left sun spot
      3. Dancing sunlit caustic shimmer gliding over the sandy ocean floor
    """
    w, h = base_bg.size

    # 1. Gentle row-based periodic wave ripple (strongest on shimmering surface, near-zero in mid water,
    #    very delicate current sway on foreground seagrass at very bottom)
    warped = Image.new("RGB", (w, h))
    surf_limit = int(h * 0.27)
    grass_start = int(h * 0.84)

    # Copy static middle band in one C blit for speed & razor sharpness
    warped.paste(base_bg.crop((0, surf_limit, w, grass_start)), (0, surf_limit))

    for y in range(surf_limit):
        # Smoothly tapers from surface down into calm mid-water
        env = ((surf_limit - y) / float(surf_limit)) ** 1.65
        dx = 3.2 * env * math.sin(2.0 * math.pi * (t * 2.0 - y * 0.032))
        row = base_bg.crop((0, y, w, y + 1))
        ix = int(round(dx))
        warped.paste(row, (ix, y))
        if ix > 0:
            warped.paste(base_bg.crop((0, y, ix, y + 1)), (0, y))
        elif ix < 0:
            warped.paste(base_bg.crop((w + ix, y, w, y + 1)), (w + ix, y))

    for y in range(grass_start, h):
        # Very subtle bottom-edge seagrass current sway (max ~1.2px)
        env = ((y - grass_start) / float(max(1, h - grass_start))) ** 1.4
        dx = 1.15 * env * math.sin(2.0 * math.pi * (t * 2.0 + y * 0.025))
        row = base_bg.crop((0, y, w, y + 1))
        ix = int(round(dx))
        warped.paste(row, (ix, y))
        if ix > 0:
            warped.paste(base_bg.crop((0, y, ix, y + 1)), (0, y))
        elif ix < 0:
            warped.paste(base_bg.crop((w + ix, y, w, y + 1)), (w + ix, y))

    # 2. Breathing diagonal volumetric sunbeams aligned to the photo's real top-left sun (x ~ 0.28w)
    rays = Image.new("RGB", (w, h), (0, 0, 0))
    rdraw = ImageDraw.Draw(rays)
    sun_x = w * 0.27
    sun_y = -h * 0.06
    beam_angles = [
        (0.14, 18, 0.78, 1, 0.00),
        (0.28, 22, 0.84, 2, 0.25),
        (0.42, 20, 0.86, 1, 0.52),
        (0.58, 24, 0.82, 2, 0.74),
        (0.74, 18, 0.74, 1, 0.90),
    ]
    for ang, bw, reach, cyc, ph in beam_angles:
        sway = 0.045 * math.sin(2.0 * math.pi * (t + ph))
        a = ang + sway
        pulse = 0.45 + 0.55 * (0.5 + 0.5 * math.sin(2.0 * math.pi * (cyc * t + ph)))
        length = h * reach
        ex = sun_x + length * math.sin(a)
        ey = sun_y + length * math.cos(a)
        for seg in range(4):
            u0 = seg / 4.0
            u1 = (seg + 1) / 4.0
            xa, ya = sun_x + (ex - sun_x) * u0, sun_y + (ey - sun_y) * u0
            xb, yb = sun_x + (ex - sun_x) * u1, sun_y + (ey - sun_y) * u1
            wa = bw * (0.30 + 1.10 * u0)
            wb = bw * (0.30 + 1.10 * u1)
            fade = ((1.0 - (u0 + u1) * 0.5) ** 1.3) * pulse
            col = (int(16 * fade), int(48 * fade), int(58 * fade))
            rdraw.polygon(
                [(xa - wa / 2, ya), (xa + wa / 2, ya), (xb + wb / 2, yb), (xb - wb / 2, yb)],
                fill=col,
            )
    rays = rays.filter(ImageFilter.GaussianBlur(radius=6.0))
    out = ImageChops.add(warped, rays)

    # 3. Dancing sunlit caustic shimmer on the sandy seabed
    caustic = Image.new("L", (w, h), 0)
    cdraw = ImageDraw.Draw(caustic)
    for i in range(10):
        cx = ((w * (i / 10.0)) + 28.0 * math.sin(2.0 * math.pi * (t + i * 0.19))) % w
        cy = h * (0.70 + 0.06 * (i % 4)) + 5.0 * math.cos(2.0 * math.pi * (2.0 * t + i * 0.31))
        rx = 16.0 + 6.0 * math.sin(2.0 * math.pi * (2.0 * t + i * 0.37))
        ry = 4.5
        val = int(round(36 + 38 * (0.5 + 0.5 * math.sin(2.0 * math.pi * (2.0 * t + i * 0.43)))))
        cdraw.ellipse((cx - rx, cy - ry, cx + rx, cy + ry), fill=val)
    caustic = caustic.filter(ImageFilter.GaussianBlur(radius=4.5))
    caustic_masked = ImageChops.multiply(caustic, sand_mask)
    caustic_rgb = ImageChops.multiply(
        Image.new("RGB", (w, h), (195, 245, 255)),
        caustic_masked.convert("RGB"),
    )
    out = ImageChops.add(out, ImageEnhance.Brightness(caustic_rgb).enhance(0.55))
    return out


def render_photoreal_ocean_gif(
    bg_path: Path,
    fish_sheet_path: Path,
    out_gif: Path,
    frames_count: int = 225,
    fps: float = 12.5,
    width: int = 128,
    height: int = 160,
    colors: int = 256,
    bayer_scale: int = 2,
    supersample: int = 2,
    contact_sheet: Path | None = None,
    cutout_qa: Path | None = None,
):
    rw = width * supersample
    rh = height * supersample

    # 1. Load & cleanly 4:5 crop the HD photorealistic underwater coral reef background
    bg_raw = Image.open(bg_path).convert("RGB")
    bw_src, bh_src = bg_raw.size
    target_h_src = int(round(bw_src * height / float(width)))  # 864 -> 1080
    top_crop = max(0, int((bh_src - target_h_src) * 0.35))
    bg_cropped = bg_raw.crop((0, top_crop, bw_src, top_crop + target_h_src))
    bg_base = bg_cropped.resize((rw, rh), Image.Resampling.LANCZOS)
    bg_base = ImageEnhance.Color(bg_base).enhance(1.08)
    bg_base = ImageEnhance.Contrast(bg_base).enhance(1.04)

    sand_mask = precompute_water_caustic_masks(bg_base)

    # 2. Extract the 4 real photographic tropical fish from the solid magenta studio sheet
    sheet = Image.open(fish_sheet_path).convert("RGB")
    sw, sh = sheet.size
    mx, my = sw // 2, sh // 2
    q_clown = sheet.crop((0, 0, mx, my))
    q_bluetang = sheet.crop((mx, 0, sw, my))
    q_yellowtang = sheet.crop((0, my, mx, sh))
    q_moorish = sheet.crop((mx, my, sw, sh))

    # Build multi-depth graded photorealistic fish sprites (at 2x supersampled 256x320 coords)
    water_mid = (16, 114, 156)
    water_far = (12, 104, 148)

    sprites = {
        "moorish": grade_fish_underwater(extract_fish_from_magenta(q_moorish, 52), water_mid, depth_haze=0.14),
        "bluetang": grade_fish_underwater(extract_fish_from_magenta(q_bluetang, 48), water_mid, depth_haze=0.13),
        "yellowtang": grade_fish_underwater(extract_fish_from_magenta(q_yellowtang, 44), water_mid, depth_haze=0.12),
        "clown_lg": grade_fish_underwater(extract_fish_from_magenta(q_clown, 38), water_mid, depth_haze=0.08),
        "clown_sm": grade_fish_underwater(extract_fish_from_magenta(q_clown, 27), water_mid, depth_haze=0.09),
        # Distant hazy reef school fish (real photographic silhouette softened by deep blue water!)
        "far_yellow": grade_fish_underwater(
            extract_fish_from_magenta(q_yellowtang, 18), water_far, depth_haze=0.52, blur_radius=0.55
        ),
        "far_blue": grade_fish_underwater(
            extract_fish_from_magenta(q_bluetang, 20), water_far, depth_haze=0.54, blur_radius=0.55
        ),
    }

    if cutout_qa is not None:
        qa = Image.new("RGB", (340, 140), (14, 108, 152))
        x_cur = 12
        for key in ("clown_lg", "bluetang", "yellowtang", "moorish"):
            sp = sprites[key]
            qa.paste(sp, (x_cur, (140 - sp.height) // 2), sp)
            x_cur += sp.width + 18
        cutout_qa.parent.mkdir(parents=True, exist_ok=True)
        qa.save(cutout_qa)

    # Distant school of 7 small reef fish gliding smoothly right -> left above the far reef
    school_members = [
        ("far_blue", 0, 0),
        ("far_yellow", 18, -8),
        ("far_blue", 22, 9),
        ("far_yellow", 38, -3),
        ("far_blue", 44, 12),
        ("far_yellow", 58, -9),
        ("far_blue", 64, 4),
    ]

    # Midground hero photorealistic fish (exact integer laps -> 100% seamless loop!)
    # (sprite_key, dir_sign (+1=R, -1=L), x0_frac, y_base_frac, bob_amp, bob_cyc, laps, tail_cyc, phase)
    hero_fish = [
        # Majestic Moorish Idol gliding slowly left -> right through upper sunlit sunbeams
        ("moorish", +1, 0.14, 0.34, 11.0, 1, 1, 10, 0.08),
        # Regal Blue Tang gliding smoothly right -> left through mid-water
        ("bluetang", -1, 0.78, 0.48, 12.0, 2, 1, 13, 0.42),
        # Sunlit Yellow Tang gliding left -> right across lower-mid reef
        ("yellowtang", +1, 0.56, 0.56, 10.0, 2, 1, 12, 0.72),
        # Ocellaris Clownfish pair swimming gently near the coral reef & sandy floor
        ("clown_lg", -1, 0.32, 0.69, 8.0, 3, 1, 15, 0.15),
        ("clown_sm", -1, 0.44, 0.73, 7.0, 3, 1, 17, 0.32),
    ]

    # Delicate photorealistic rising micro-bubbles & sunlit marine snow motes
    rng = random.Random(2026)
    bubbles = []
    for i in range(14):
        bubbles.append({
            "x0": rng.uniform(rw * 0.08, rw * 0.92),
            "y0": rng.uniform(0.0, 1.0),
            "r": rng.uniform(0.85, 1.65),
            "laps": rng.choice([1, 1, 2]),
            "wobble_amp": rng.uniform(2.0, 5.0),
            "wobble_cyc": rng.choice([2, 3]),
            "phase": rng.uniform(0.0, 1.0),
        })

    motes = []
    for _ in range(28):
        motes.append({
            "x0": rng.uniform(0, rw),
            "y0": rng.uniform(rh * 0.14, rh * 0.78),
            "r": rng.uniform(0.45, 0.90),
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

            # 1. Living photorealistic reef background (surface ripple + sunbeams + sand caustics)
            bg_lit = apply_living_water_bg(bg_base, sand_mask, t)
            frame = bg_lit.convert("RGBA")

            # 2. Distant hazy school of 7 real reef fish gliding smoothly right -> left
            sch_span = rw + 150
            sch_lead_x = ((0.65 * sch_span - t * sch_span) % sch_span) - 65
            sch_base_y = rh * 0.44 + 10.0 * math.sin(2.0 * math.pi * (t * 2.0))
            far_blue_w = animate_fish_sway(sprites["far_blue"], (t * 14.0) % 1.0, amp=1.1, facing_left=True)
            far_yel_w = animate_fish_sway(sprites["far_yellow"], (t * 14.0 + 0.3) % 1.0, amp=1.1, facing_left=True)
            for si, (fkey, ox, oy) in enumerate(school_members):
                sp = far_blue_w if fkey == "far_blue" else far_yel_w
                fx = int(round(sch_lead_x + ox))
                fy = int(round(sch_base_y + oy + 2.8 * math.sin(2.0 * math.pi * (t * 2.0 + si * 0.21))))
                for wx in (fx, fx - sch_span, fx + sch_span):
                    if -sp.width < wx < rw:
                        frame.alpha_composite(sp, (int(wx), fy))

            # 3. Midground photorealistic hero fish with S-wave swimming & dynamic sunbeam lighting
            for sp_key, d_sign, x0f, ybf, bob_amp, bob_cyc, laps, tail_cyc, ph in hero_fish:
                base_sp = sprites[sp_key]
                margin = base_sp.width + 24
                span = rw + margin * 2
                raw_pos = (x0f * span + d_sign * laps * t * span) % span
                fx = int(round(raw_pos - margin))
                fy = int(round(rh * ybf + bob_amp * math.sin(2.0 * math.pi * (bob_cyc * t + ph)) - base_sp.height / 2.0))

                # Subtle realistic sunbeam catchlight as fish swims across sunlit diagonal shafts
                cx_norm = (fx + base_sp.width * 0.5) / float(rw)
                cy_norm = (fy + base_sp.height * 0.5) / float(rh)
                shaft_val = 0.5 + 0.5 * math.cos(2.0 * math.pi * (cx_norm * 2.2 - cy_norm * 0.9 - t * 0.5))
                sun_boost = 0.94 + 0.16 * shaft_val

                wiggled = animate_fish_sway(
                    base_sp,
                    swim_phase=(t * tail_cyc + ph) % 1.0,
                    amp=2.4 if base_sp.width > 40 else 1.7,
                    facing_left=(d_sign < 0),
                    sunbeam_boost=sun_boost,
                )
                if -wiggled.width < fx < rw:
                    frame.alpha_composite(wiggled, (fx, fy))

            # 4. Subtle sunlit plankton motes & translucent micro-bubbles
            fx_layer = Image.new("RGBA", (rw, rh), (0, 0, 0, 0))
            fdraw = ImageDraw.Draw(fx_layer)

            for m in motes:
                mx = (m["x0"] + 14.0 * math.sin(2.0 * math.pi * (t + m["phase"]))) % rw
                my = m["y0"] + 5.0 * math.cos(2.0 * math.pi * (m["freq"] * t + m["phase"]))
                alpha = int(round(28 + 44 * (0.5 + 0.5 * math.sin(2.0 * math.pi * (2.0 * t + m["phase"])))))
                mr = m["r"]
                fdraw.ellipse((mx - mr, my - mr, mx + mr, my + mr), fill=(210, 246, 255, alpha))

            b_span = rh * 0.84
            for b in bubbles:
                u = (b["y0"] + b["laps"] * t) % 1.0
                by = rh * 0.88 - u * b_span
                bx = b["x0"] + b["wobble_amp"] * math.sin(2.0 * math.pi * (b["wobble_cyc"] * t + b["phase"]))
                env = min(1.0, u / 0.14) * min(1.0, (1.0 - u) / 0.12)
                br = b["r"]
                fdraw.ellipse(
                    (bx - br, by - br, bx + br, by + br),
                    fill=(195, 242, 255, int(round(36 * env))),
                    outline=(225, 250, 255, int(round(145 * env))),
                    width=1,
                )
                sr = max(0.6, br * 0.30)
                fdraw.ellipse(
                    (bx - br * 0.42, by - br * 0.45, bx - br * 0.42 + sr * 2, by - br * 0.45 + sr * 2),
                    fill=(255, 255, 255, int(round(195 * env))),
                )

            frame.alpha_composite(fx_layer)

            out_img = frame.convert("RGB").resize((width, height), Image.Resampling.LANCZOS)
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
    print(f"  Frames     : {frames_count} @ {fps:.2f} fps ({frames_count/fps:.2f}s exact seamless photoreal ocean)")
    print(f"  File size  : {size_kb:.1f} KB ({out_gif.stat().st_size:,} bytes)")


def main():
    parser = argparse.ArgumentParser(description="Create photorealistic seamless ocean reef & fish GIF.")
    parser.add_argument("bg", type=Path, help="Photorealistic underwater reef background image")
    parser.add_argument("fish_sheet", type=Path, help="2x2 tropical fish studio macro sheet on #FF00FF magenta")
    parser.add_argument("output", type=Path, help="Output GIF path")
    parser.add_argument("--frames", type=int, default=225, help="Total frames (default: 225)")
    parser.add_argument("--fps", type=float, default=12.5, help="Frames per second (default: 12.5 -> 80ms, 18.0s loop)")
    parser.add_argument("--width", type=int, default=128, help="Output width (default: 128)")
    parser.add_argument("--height", type=int, default=160, help="Output height (default: 160)")
    parser.add_argument("--colors", type=int, default=256, help="Max GIF palette colors (default: 256)")
    parser.add_argument("--bayer-scale", type=int, default=2, help="Bayer dither scale 0-5 (default: 2)")
    parser.add_argument("--supersample", type=int, default=2, help="Supersample factor (default: 2)")
    parser.add_argument("--contact-sheet", type=Path, default=None, help="Optional contact sheet PNG")
    parser.add_argument("--cutout-qa", type=Path, default=None, help="Optional extracted fish cutout QA PNG")
    args = parser.parse_args()

    if shutil.which("ffmpeg") is None:
        sys.exit("Error: ffmpeg is required.")

    render_photoreal_ocean_gif(
        bg_path=args.bg,
        fish_sheet_path=args.fish_sheet,
        out_gif=args.output,
        frames_count=args.frames,
        fps=args.fps,
        width=args.width,
        height=args.height,
        colors=args.colors,
        bayer_scale=args.bayer_scale,
        supersample=args.supersample,
        contact_sheet=args.contact_sheet,
        cutout_qa=args.cutout_qa,
    )


if __name__ == "__main__":
    main()
