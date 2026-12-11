#!/usr/bin/env python3
"""
Generate a mathematically 100% seamless looping Spacecraft-Orbit Earth GIF
optimized for ESP32-C3 SuperMini + ST7735 128x160 SPI LCD.

True 3D Spherical Orbital Projection:
  1. Aligns a 3D unit Earth sphere + Low Earth Orbit perspective camera
     (h_orb=0.16, FOV=42 deg) to the exact solid-Earth horizon of the source image.
  2. Inverse-projects the source Earth photo into spherical (lon, lat) map space,
     removing perspective foreshortening and cropping out the bottom-right watermark.
  3. Builds a razor-sharp, 100% seamless periodic (lon, lat) orbital panorama
     (24 deg longitude loop) combining the exact source East Asia + Typhoon scene
     with unblurred quilted real ocean & satellite cloud patches cloned from the
     source photo at matching latitudes (identical sharpness, lighting, and grain).
  4. Renders a continuous spacecraft orbital flyover where:
       - The entire 3D curved Earth glides smoothly right-to-left beneath the spacecraft
         with true 3D perspective parallax (foreground ~2.8x faster than horizon!)
       - The Typhoon continuously spins counter-clockwise while gliding across the globe
       - A crisp Rayleigh blue atmospheric halo glows & shimmers along the curved limb
       - Deep-space stars drift gently with orbital pitch + twinkle + shooting star
  5. Encodes with 2-pass ffmpeg palettegen/paletteuse into a compact 128x160 GIF89a.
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


# 3D Low Earth Orbit camera parameters calibrated to the solid Earth horizon of 360x450 crop
H_ORB = 0.16
FOV_DEG = 42.0
HORIZON_CENTER_FRAC = 196.0 / 450.0  # exact solid-Earth horizon rim (below outer blue halo)
LON_PERIOD_DEG = 24.0                # seamless orbital longitude wrap period
LAT_MIN_DEG = 5.3                    # matches bottom foreground pixel latitude cleanly
LAT_MAX_DEG = 30.45                  # horizon tangent dip = acos(1/1.16) = 30.45 deg


def make_camera(w: int, h: int):
    """Build 3D orbital camera constants for a given render resolution (w, h)."""
    dip = math.acos(1.0 / (1.0 + H_ORB))
    f = (w / 2.0) / math.tan(math.radians(FOV_DEG / 2.0))
    hy_center = h * HORIZON_CENTER_FRAC
    v_hor = (h / 2.0 - hy_center) / f
    pitch = dip + math.atan(v_hor)
    return {
        "w": w,
        "h": h,
        "f": f,
        "cp": math.cos(pitch),
        "sp": math.sin(pitch),
        "oz": 1.0 + H_ORB,
    }


def ray_sphere(x: float, y: float, cam: dict):
    """
    Cast a perspective ray through pixel (x, y) against the unit Earth sphere.
    Returns:
      - If hit:  (True, lon_deg, lat_deg, mu, 0.0)
      - If miss: (False, 0.0, 0.0, 0.0, closest_limb_dist)
    """
    ux = (x - cam["w"] / 2.0) / cam["f"]
    vy = (cam["h"] / 2.0 - y) / cam["f"]
    dx = ux
    dy = cam["cp"] + vy * cam["sp"]
    dz = -cam["sp"] + vy * cam["cp"]

    oz = cam["oz"]
    a = dx * dx + dy * dy + dz * dz
    b = oz * dz
    c = oz * oz - 1.0
    disc = b * b - a * c

    if disc >= 0.0:
        s = (-b - math.sqrt(disc)) / a
        if s > 0.0:
            px = s * dx
            py = s * dy
            pz = oz + s * dz
            lon_deg = math.degrees(math.atan2(px, pz))
            lat_deg = math.degrees(math.asin(max(-1.0, min(1.0, py))))
            inv_d = 1.0 / math.sqrt(a)
            mu = max(0.0, -(px * dx + py * dy + pz * dz) * inv_d)
            return True, lon_deg, lat_deg, mu, 0.0

    inv_a = 1.0 / a
    s_min = max(0.0, -b * inv_a)
    cx = s_min * dx
    cy = s_min * dy
    cz = oz + s_min * dz
    dist = math.sqrt(cx * cx + cy * cy + cz * cz) - 1.0
    return False, 0.0, 0.0, 0.0, max(0.0, dist)


def project_lonlat_to_src(lon_deg: float, lat_deg: float, cam_src: dict):
    """Project spherical (lon, lat) on unit Earth sphere back to source image (x, y)."""
    lon = math.radians(lon_deg)
    lat = math.radians(lat_deg)
    clat = math.cos(lat)
    px = clat * math.sin(lon)
    py = math.sin(lat)
    pz = clat * math.cos(lon)

    vx = px
    vy = py
    vz = pz - cam_src["oz"]

    if -(px * vx + py * vy + pz * vz) <= 0.0:
        return None

    cp, sp = cam_src["cp"], cam_src["sp"]
    z_cam = vy * cp - vz * sp
    if z_cam <= 1e-5:
        return None
    x_cam = vx
    y_cam = vy * sp + vz * cp

    f = cam_src["f"]
    sx = cam_src["w"] / 2.0 + f * (x_cam / z_cam)
    sy = cam_src["h"] / 2.0 - f * (y_cam / z_cam)
    return sx, sy


def make_radial_mask(w: int, h: int, edge_power: float = 1.15, max_alpha: int = 255) -> Image.Image:
    """Create a smooth cosine-feathered elliptical mask for seamless sharp patch quilting."""
    mask = Image.new("L", (w, h), 0)
    px = mask.load()
    hx = w / 2.0
    hy = h / 2.0
    for y in range(h):
        ny = (y - hy) / hy
        for x in range(w):
            nx = (x - hx) / hx
            r = math.hypot(nx, ny)
            if r < 1.0:
                if r < 0.45:
                    a = 1.0
                else:
                    u = (r - 0.45) / 0.55
                    a = (0.5 * (1.0 + math.cos(math.pi * u))) ** edge_power
                px[x, y] = int(round(max_alpha * a))
    return mask


def build_seamless_orbital_texture(
    src_crop: Image.Image,
    tex_w: int = 640,
    tex_h: int = 280,
):
    """
    Unwrap the source 360x450 Earth photo into a razor-sharp seamless periodic (lon, lat)
    panorama covering LON_PERIOD_DEG horizontally and [LAT_MIN_DEG, LAT_MAX_DEG] vertically.

    The ocean/cloud continuation outside the source photo footprint is quilted exclusively
    from UNBLURRED real satellite ocean & cloud patches of the source photo at matching
    latitudes so sharpness, color palette, and atmospheric haze match 100% identically.
    """
    sw, sh = src_crop.size
    cam_src = make_camera(sw, sh)
    src_px = src_crop.load()

    # Step 1: Unwrap exact source pixels + track valid footprint bounds per latitude row
    unwrap = Image.new("RGB", (tex_w, tex_h), (0, 0, 0))
    valid = Image.new("L", (tex_w, tex_h), 0)
    upx = unwrap.load()
    vpx = valid.load()

    row_bounds = []
    for v in range(tex_h):
        lat_deg = LAT_MAX_DEG - (v / float(tex_h - 1)) * (LAT_MAX_DEG - LAT_MIN_DEG)
        umin, umax = tex_w, -1
        for u in range(tex_w):
            lon_deg = ((u / float(tex_w)) - 0.5) * LON_PERIOD_DEG
            proj = project_lonlat_to_src(lon_deg, lat_deg, cam_src)
            if proj is None:
                continue
            sx, sy = proj
            if 1.0 <= sx <= sw - 2.0 and 1.0 <= sy <= sh - 2.0:
                ix, iy = int(sx), int(sy)
                fx, fy = sx - ix, sy - iy
                c00 = src_px[ix, iy]
                c10 = src_px[ix + 1, iy]
                c01 = src_px[ix, iy + 1]
                c11 = src_px[ix + 1, iy + 1]
                r = int((c00[0] * (1 - fx) + c10[0] * fx) * (1 - fy) + (c01[0] * (1 - fx) + c11[0] * fx) * fy)
                g = int((c00[1] * (1 - fx) + c10[1] * fx) * (1 - fy) + (c01[1] * (1 - fx) + c11[1] * fx) * fy)
                b = int((c00[2] * (1 - fx) + c10[2] * fx) * (1 - fy) + (c01[2] * (1 - fx) + c11[2] * fx) * fy)
                upx[u, v] = (r, g, b)
                vpx[u, v] = 255
                if u < umin:
                    umin = u
                if u > umax:
                    umax = u
        row_bounds.append((umin, umax))

    # Step 2: Build a CRISP, UNBLURRED ocean+cloud base across all 360 deg of the loop
    # by seamlessly tiling the real ocean+cloud columns of the source photo row-by-row
    # (zero Gaussian blur — retains exact satellite pixel crispness!).
    ocean_base = Image.new("RGB", (tex_w, tex_h), (20, 56, 98))
    opx = ocean_base.load()

    for v in range(tex_h):
        sample_v = v
        # Search downward first (for horizon rows), then upward (for bottom rows)
        while sample_v < tex_h - 1 and row_bounds[sample_v][0] >= row_bounds[sample_v][1]:
            sample_v += 1
        if row_bounds[sample_v][0] >= row_bounds[sample_v][1]:
            sample_v = v
            while sample_v > 0 and row_bounds[sample_v][0] >= row_bounds[sample_v][1]:
                sample_v -= 1
        umin, umax = row_bounds[sample_v]
        if umin >= umax:
            continue
        span = max(1, umax - umin)
        # Ocean & Pacific cloud columns (right ~46% of valid source strip)
        o0 = umin + int(span * 0.54)
        o1 = max(o0 + 10, umax - 3)
        ospan = max(1, o1 - o0)
        period = ospan * 2

        for u in range(tex_w):
            m = u % period
            idx = m if m < ospan else (period - 1 - m)
            su = min(umax, max(umin, o0 + idx))
            opx[u, v] = upx[su, sample_v]

    # Step 3: Break up any mirror symmetry in the continuation zone using dense,
    # CRISP, UNBLURRED real satellite patches quilted directly from the source unwrap
    # (ocean, cumulus puffs, cloud bands, distant islands) at their native latitude!
    rng = random.Random(77)

    # Collect verified crisp donor patches from different latitudes of the real photo
    donor_bands = [
        # (v_min_frac, v_max_frac, u_min_frac, u_max_frac, patch_w, patch_h, count)
        (0.02, 0.22, 0.25, 0.78, 90, 42, 18),   # horizon cloud decks
        (0.18, 0.44, 0.52, 0.76, 84, 52, 22),   # upper-mid Pacific clouds
        (0.38, 0.68, 0.54, 0.72, 74, 54, 26),   # mid Pacific ocean + cumulus streets
        (0.58, 0.88, 0.48, 0.68, 66, 52, 26),   # lower foreground ocean + scattered clouds
        (0.70, 0.99, 0.36, 0.66, 60, 44, 34),   # near-foreground islands/sea/clouds
    ]

    for vf0, vf1, uf0, uf1, pw, ph, count in donor_bands:
        v_lo = int(tex_h * vf0)
        v_hi = max(v_lo + 1, int(tex_h * vf1) - ph)
        for p_idx in range(count):
            sv = rng.randint(v_lo, min(tex_h - ph, v_hi))
            umin, umax = row_bounds[min(tex_h - 1, sv + ph // 2)]
            if umax - umin < pw + 8:
                continue
            span = umax - umin
            su_lo = umin + int(span * max(0.05, uf0 - 0.15))
            su_hi = min(umax - pw, umin + int(span * min(0.95, uf1 + 0.15)))
            if su_hi <= su_lo:
                su_lo = umin
                su_hi = max(umin, umax - pw)
            su = rng.randint(su_lo, su_hi)

            # Verify donor patch is fully inside valid source pixels
            if valid.crop((su, sv, su + pw, sv + ph)).getextrema()[0] < 220:
                continue

            patch = unwrap.crop((su, sv, su + pw, sv + ph))
            if rng.random() < 0.5:
                patch = patch.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            if rng.random() < 0.25:
                patch = patch.transpose(Image.Transpose.FLIP_TOP_BOTTOM)

            # Keep native resolution (scale 0.95..1.08) so pixel crispness stays identical!
            sc = rng.uniform(0.95, 1.08)
            nw, nh = max(20, int(pw * sc)), max(18, int(ph * sc))
            if (nw, nh) != (pw, ph):
                patch = patch.resize((nw, nh), Image.Resampling.LANCZOS)

            fmask = make_radial_mask(nw, nh, edge_power=1.15, max_alpha=245)

            # Guarantee strong quilt coverage directly across the u=0/tex_w seam as well!
            if p_idx % 3 == 0:
                tu = rng.randint(-nw // 2 - 20, 20)
            else:
                tu = rng.choice([
                    rng.randint(-nw // 2, int(tex_w * 0.36)),
                    rng.randint(int(tex_w * 0.64) - nw // 2, tex_w),
                ])
            # Keep target v close to source v (allow slight bottom overhang for clean edge)
            tv = max(0, min(tex_h - nh + 8, sv + rng.randint(-5, 5)))

            for shift in (-tex_w, 0, tex_w):
                px_pos = tu + shift
                if px_pos + nw > 0 and px_pos < tex_w:
                    ocean_base.paste(patch, (px_pos, tv), fmask)

    # Step 4: Composite the exact untouched source East Asia + Typhoon footprint cleanly
    # onto the quilted ocean panorama using a smooth cosine feather along its trapezoid edges.
    blend_mask = Image.new("L", (tex_w, tex_h), 0)
    bmpx = blend_mask.load()
    for v in range(tex_h):
        umin, umax = row_bounds[v]
        if umin >= umax:
            continue
        span = umax - umin
        feather = max(18, min(46, int(span * 0.16)))
        for u in range(umin, umax + 1):
            d_edge = min(u - umin, umax - u)
            if d_edge >= feather:
                bmpx[u, v] = 255
            else:
                k = 0.5 * (1.0 - math.cos(math.pi * (d_edge / float(feather))))
                bmpx[u, v] = int(round(255 * k))

    panorama = ocean_base.copy()
    panorama.paste(unwrap, (0, 0), blend_mask)

    # Locate the Typhoon center in (u, v) panorama coordinates (198, 271 in 360x450 source)
    hit, typ_lon, typ_lat, _, _ = ray_sphere(198.0, 271.0, cam_src)
    typ_u = int(round(((typ_lon / LON_PERIOD_DEG) + 0.5) * tex_w)) % tex_w
    typ_v = int(round(((LAT_MAX_DEG - typ_lat) / (LAT_MAX_DEG - LAT_MIN_DEG)) * (tex_h - 1)))

    return panorama, (typ_u, typ_v)


def prepare_map_typhoon(panorama: Image.Image, typ_u: int, typ_v: int, radius: int = 58):
    """Prepare circular typhoon patch in equirectangular (lon, lat) map space."""
    tw, th = panorama.size
    sq = radius * 2
    x0 = max(0, typ_u - radius)
    y0 = max(0, typ_v - radius)
    x1 = min(tw, x0 + sq)
    y1 = min(th, y0 + sq)
    patch = panorama.crop((x0, y0, x1, y1))
    pw, ph = patch.size

    # 3-fold symmetric sunlit spiral wisps (+120 deg/loop = exact seamless loop)
    wisps = Image.new("L", (pw, ph), 0)
    wd = ImageDraw.Draw(wisps)
    cx, cy = pw / 2.0, ph / 2.0
    max_r = min(cx, cy) * 0.92
    for arm in range(3):
        base_theta = arm * (2.0 * math.pi / 3.0)
        pts = []
        for s in range(44):
            u = s / 43.0
            r = max_r * (0.14 + 0.78 * u)
            theta = base_theta - u * 2.5
            pts.append((cx + r * math.cos(theta), cy + r * math.sin(theta), u))
        for s in range(len(pts) - 1):
            ax, ay, u0 = pts[s]
            bx, by, _ = pts[s + 1]
            env = math.sin(math.pi * u0) ** 0.85
            wd.line((ax, ay, bx, by), fill=int(round(80 * env)), width=max(2, int(round(4.5 * env))))
    wisps = wisps.filter(ImageFilter.GaussianBlur(radius=2.5))

    ppx = patch.load()
    core_mask = Image.new("L", (pw, ph), 0)
    wisp_mask = Image.new("L", (pw, ph), 0)
    cmpx = core_mask.load()
    wmpx = wisp_mask.load()
    for y in range(ph):
        dy = (y - cy) / float(max_r)
        for x in range(pw):
            dx = (x - cx) / float(max_r)
            r = math.hypot(dx, dy)
            if r >= 1.0:
                continue
            red, grn, blu = ppx[x, y]
            lum = (0.30 * red + 0.59 * grn + 0.11 * blu) / 255.0
            cw = max(0.0, min(1.0, (lum - 0.34) / 0.42))
            cw = 0.25 + 0.75 * (cw ** 0.85)
            env = 0.5 * (1.0 + math.cos(math.pi * r))
            cmpx[x, y] = int(round(255 * env * cw * 0.90))
            eye_hole = max(0.0, min(1.0, (r - 0.08) / 0.18))
            wmpx[x, y] = int(round(255 * env * eye_hole * (0.35 + 0.65 * cw)))

    core_mask = core_mask.filter(ImageFilter.GaussianBlur(radius=1.8))
    wisp_mask = wisp_mask.filter(ImageFilter.GaussianBlur(radius=1.8))

    return {
        "box": (x0, y0, x1, y1),
        "patch": patch,
        "wisps": wisps,
        "core_mask": core_mask,
        "wisp_mask": wisp_mask,
        "wisp_tint": Image.new("RGB", (pw, ph), (228, 242, 255)),
    }


def precompute_render_lut(rw: int, rh: int, tex_w: int, tex_h: int):
    """
    Precompute per-pixel 3D spherical projection lookup tables at render resolution (rw, rh):
      - For Earth pixels: base (u0, v0) in texture space + Rayleigh limb haze strength
      - For Space pixels: luminous cyan-blue Rayleigh atmospheric halo above the curved limb
    """
    cam = make_camera(rw, rh)
    earth_pixels = []
    space_halo = bytearray(rw * rh * 3)
    horizon_y = [rh] * rw

    for y in range(rh):
        row_off = y * rw
        for x in range(rw):
            hit, lon_deg, lat_deg, mu, limb_dist = ray_sphere(x + 0.5, y + 0.5, cam)
            if hit:
                if y < horizon_y[x]:
                    horizon_y[x] = y
                u0 = ((lon_deg / LON_PERIOD_DEG) + 0.5) * tex_w
                vf = ((LAT_MAX_DEG - lat_deg) / (LAT_MAX_DEG - LAT_MIN_DEG)) * (tex_h - 1)
                vi = max(0, min(tex_h - 1, int(round(vf))))
                # Authentic Rayleigh atmospheric scattering brightening right at the grazing Earth rim
                limb_haze = max(0.0, (1.0 - mu * 2.4)) ** 2.4 if mu < 0.417 else 0.0
                earth_pixels.append((row_off + x, u0, vi, limb_haze))
            else:
                if limb_dist < 0.048:
                    # Sharp bright cyan-white inner horizon rim + smooth cobalt-blue scatter into space
                    inner = math.exp(-((limb_dist / 0.0042) ** 1.35))
                    mid = math.exp(-((limb_dist / 0.0115) ** 1.25))
                    outer = math.exp(-((limb_dist / 0.0240) ** 1.20))
                    r = min(255, int(145 * inner + 28 * mid + 4 * outer))
                    g = min(255, int(225 * inner + 115 * mid + 24 * outer))
                    b = min(255, int(255 * inner + 210 * mid + 75 * outer))
                    p3 = (row_off + x) * 3
                    space_halo[p3] = r
                    space_halo[p3 + 1] = g
                    space_halo[p3 + 2] = b

    halo_img = Image.frombytes("RGB", (rw, rh), bytes(space_halo))
    return earth_pixels, halo_img, horizon_y


def generate_drifting_stars(rw: int, horizon_y: list[int], seed: int = 2026):
    """Generate delicate deep-space stars that drift gently with the spacecraft's orbit."""
    rng = random.Random(seed)
    palette = [
        (248, 250, 255),
        (195, 224, 255),
        (180, 214, 255),
        (255, 236, 206),
    ]
    min_hy = min(horizon_y)
    stars = []
    for i in range(42):
        x0 = rng.uniform(0, rw)
        y = rng.uniform(6, max(18, min_hy - 14))
        is_hero = i < 5
        stars.append({
            "x0": x0,
            "y": y,
            "r": rng.uniform(0.9, 1.25) if is_hero else rng.uniform(0.45, 0.8),
            "base": rng.uniform(0.45, 0.72) if is_hero else rng.uniform(0.18, 0.48),
            "amp": rng.uniform(0.18, 0.30) if is_hero else rng.uniform(0.14, 0.28),
            "freq": rng.choice([1, 2, 2, 3, 3]),
            "phase": rng.uniform(0.0, 1.0),
            "color": rng.choice(palette),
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
):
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
    for s in range(12):
        f0 = s / 12.0
        f1 = (s + 1) / 12.0
        b = env * (f1 ** 1.9)
        col = tuple(int(round(c * b)) for c in color)
        draw.line(
            (tx + (hx - tx) * f0, ty + (hy - ty) * f0, tx + (hx - tx) * f1, ty + (hy - ty) * f1),
            fill=col,
            width=1 if f1 < 0.7 else 2,
        )
    hr = 1.4
    head_col = tuple(int(round(min(255, 255 * env * 1.15))) for _ in range(3))
    draw.ellipse((hx - hr, hy - hr, hx + hr, hy + hr), fill=head_col)


def render_orbital_flyover(
    src_path: Path,
    out_gif: Path,
    frames_count: int = 185,
    fps: float = 1000.0 / 130.0,
    width: int = 128,
    height: int = 160,
    colors: int = 64,
    bayer_scale: int = 5,
    supersample: int = 2,
    contact_sheet: Path | None = None,
    panorama_qa: Path | None = None,
):
    raw = Image.open(src_path).convert("RGB")
    rw_src, rh_src = raw.size
    crop_w = rw_src
    crop_h = int(round(crop_w * height / float(width)))  # 360 -> 450
    crop_y0 = 85 if rh_src >= 535 else max(0, (rh_src - crop_h) // 2)
    src_crop = raw.crop((0, crop_y0, crop_w, crop_y0 + crop_h))

    # Vivid ST7735 LCD color & contrast tuning
    src_crop = ImageEnhance.Color(src_crop).enhance(1.12)
    src_crop = ImageEnhance.Contrast(src_crop).enhance(1.06)

    tex_w, tex_h = 640, 280
    panorama_base, (typ_u, typ_v) = build_seamless_orbital_texture(src_crop, tex_w=tex_w, tex_h=tex_h)
    if panorama_qa is not None:
        panorama_qa.parent.mkdir(parents=True, exist_ok=True)
        panorama_base.save(panorama_qa)

    typhoon = prepare_map_typhoon(panorama_base, typ_u, typ_v, radius=58)

    ren_w = width * supersample
    ren_h = height * supersample
    earth_pixels, halo_img, horizon_y = precompute_render_lut(ren_w, ren_h, tex_w, tex_h)
    stars = generate_drifting_stars(ren_w, horizon_y, seed=2026)
    halo_bytes = halo_img.tobytes()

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
            t = idx / float(frames_count)  # strictly [0, 1) -> exact loop!

            # 1. Spin typhoon counter-clockwise inside the (lon, lat) map while orbiting
            pano = panorama_base.copy()
            p_a = (3.0 * t) % 1.0
            p_b = (3.0 * t + 0.5) % 1.0
            w_b = math.sin(math.pi * p_b) ** 2
            rot_a = typhoon["patch"].rotate((p_a - 0.5) * 32.0, resample=Image.Resampling.BICUBIC)
            rot_b = typhoon["patch"].rotate((p_b - 0.5) * 32.0, resample=Image.Resampling.BICUBIC)
            spun = Image.blend(rot_a, rot_b, w_b)

            wisp_rot = typhoon["wisps"].rotate(120.0 * t, resample=Image.Resampling.BICUBIC)
            wisp_masked = ImageChops.multiply(wisp_rot, typhoon["wisp_mask"])
            wisp_rgb = ImageChops.multiply(typhoon["wisp_tint"], wisp_masked.convert("RGB"))
            spun = ImageChops.screen(spun, ImageEnhance.Brightness(wisp_rgb).enhance(0.45))

            pano.paste(spun, typhoon["box"][:2], typhoon["core_mask"])
            pano_bytes = pano.tobytes()

            # 2. Sample rotating 3D Earth sphere (gliding smoothly RIGHT -> LEFT!)
            u_shift = t * tex_w
            buf = bytearray(halo_bytes)

            for p_idx, u0, vi, haze in earth_pixels:
                uf = (u0 + u_shift) % tex_w
                ui0 = int(uf)
                ui1 = (ui0 + 1) % tex_w
                frac = uf - ui0
                inv_f = 1.0 - frac

                row_base = vi * tex_w
                o0 = (row_base + ui0) * 3
                o1 = (row_base + ui1) * 3

                r = pano_bytes[o0] * inv_f + pano_bytes[o1] * frac
                g = pano_bytes[o0 + 1] * inv_f + pano_bytes[o1 + 1] * frac
                b = pano_bytes[o0 + 2] * inv_f + pano_bytes[o1 + 2] * frac

                if haze > 0.005:
                    k = min(0.84, haze * 0.90)
                    inv_k = 1.0 - k
                    r = r * inv_k + 150.0 * k
                    g = g * inv_k + 225.0 * k
                    b = b * inv_k + 255.0 * k

                d3 = p_idx * 3
                buf[d3] = int(r)
                buf[d3 + 1] = int(g)
                buf[d3 + 2] = int(b)

            frame = Image.frombytes("RGB", (ren_w, ren_h), bytes(buf))

            # 3. Drifting deep-space starfield (orbital pitch parallax) + shooting star
            sky = Image.new("RGB", (ren_w, ren_h), (0, 0, 0))
            sdraw = ImageDraw.Draw(sky)
            star_shift = t * ren_w
            for st in stars:
                sx = (st["x0"] - star_shift) % ren_w
                sy = st["y"]
                tw = st["base"] + st["amp"] * math.sin(2.0 * math.pi * (st["freq"] * t + st["phase"]))
                tw = max(0.04, min(1.0, tw))
                col = tuple(int(round(c * tw)) for c in st["color"])
                sr = st["r"]
                if st["hero"]:
                    flare = tuple(int(round(c * tw * 0.35)) for c in st["color"])
                    arm = sr * 1.9
                    sdraw.line((sx - arm, sy, sx + arm, sy), fill=flare, width=1)
                    sdraw.line((sx, sy - arm, sx, sy + arm), fill=flare, width=1)
                sdraw.ellipse((sx - sr, sy - sr, sx + sr, sy + sr), fill=col)

            # Two brief, natural-speed (~1.1s) shooting stars across the 24s orbital loop
            draw_shooting_star(
                sky,
                t,
                t_start=0.16,
                t_end=0.21,
                p0=(ren_w * 0.88, ren_h * 0.08),
                p1=(ren_w * 0.48, ren_h * 0.25),
                tail_frac=0.30,
                color=(220, 244, 255),
            )
            draw_shooting_star(
                sky,
                t,
                t_start=0.66,
                t_end=0.71,
                p0=(ren_w * 0.16, ren_h * 0.09),
                p1=(ren_w * 0.42, ren_h * 0.23),
                tail_frac=0.26,
                color=(255, 244, 224),
            )

            sky_bloom = sky.filter(ImageFilter.GaussianBlur(radius=0.9))
            frame = ImageChops.add(frame, sky)
            frame = ImageChops.add(frame, ImageEnhance.Brightness(sky_bloom).enhance(0.35))

            # 4. Supersampled downsample to 128x160 ST7735 resolution
            out_img = frame.resize((width, height), Image.Resampling.LANCZOS)
            out_img.save(frame_dir / f"frame_{idx:04d}.png")

            if idx in sheet_indices:
                sheet_frames.append((idx, out_img.copy()))

        # 2-pass ffmpeg palettegen/paletteuse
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
    print(f"  Frames     : {frames_count} @ {fps:.2f} fps ({frames_count/fps:.2f}s exact seamless 3D orbit)")
    print(f"  File size  : {size_kb:.1f} KB ({out_gif.stat().st_size:,} bytes)")


def main():
    parser = argparse.ArgumentParser(description="Create seamless 3D spacecraft-orbit Earth GIF.")
    parser.add_argument("input", type=Path, help="Source Earth-from-orbit image path")
    parser.add_argument("output", type=Path, help="Output GIF path")
    parser.add_argument("--frames", type=int, default=185, help="Total frames (default: 185)")
    parser.add_argument(
        "--fps",
        type=float,
        default=1000.0 / 130.0,
        help="Frames per second (default: 7.69 -> exact 130ms/frame, 24.05s loop)",
    )
    parser.add_argument("--width", type=int, default=128, help="Output width (default: 128)")
    parser.add_argument("--height", type=int, default=160, help="Output height (default: 160)")
    parser.add_argument("--colors", type=int, default=64, help="Max GIF palette colors (default: 64)")
    parser.add_argument("--bayer-scale", type=int, default=5, help="Bayer dither scale 0-5 (default: 5)")
    parser.add_argument("--supersample", type=int, default=2, help="Supersample factor (default: 2)")
    parser.add_argument("--contact-sheet", type=Path, default=None, help="Optional contact sheet PNG")
    parser.add_argument("--panorama-qa", type=Path, default=None, help="Optional unwrapped panorama PNG")
    args = parser.parse_args()

    if shutil.which("ffmpeg") is None:
        sys.exit("Error: ffmpeg is required.")

    render_orbital_flyover(
        src_path=args.input,
        out_gif=args.output,
        frames_count=args.frames,
        fps=args.fps,
        width=args.width,
        height=args.height,
        colors=args.colors,
        bayer_scale=args.bayer_scale,
        supersample=args.supersample,
        contact_sheet=args.contact_sheet,
        panorama_qa=args.panorama_qa,
    )


if __name__ == "__main__":
    main()
