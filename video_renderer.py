import math
import os
import subprocess
from typing import Callable, List, Optional
from PIL import Image, ImageDraw, ImageFont

from tile_cache import TileManager, latlon_to_world_norm, haversine_km

COLORS = [
    (66, 214, 245),   # cyan
    (245, 86, 107),   # coral red
    (255, 168, 52),   # orange
    (168, 120, 255),  # purple
    (124, 242, 140),  # mint green
    (255, 224, 82),   # yellow
    (245, 104, 198),  # pink/magenta
    (82, 232, 198),   # teal
    (255, 132, 92),   # peach
    (132, 178, 255),  # sky blue
]


def load_font(size: int, bold: bool = True):
    candidates = [
        r"C:\Windows\Fonts\segoeuib.ttf" if bold else r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\arialbd.ttf" if bold else r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\calibrib.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, max(8, int(size)))
    return ImageFont.load_default()


def smoothstep(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)


def bezier_points_norm(p0, p2, bend_sign: float = 1.0, bend_mag: float = 0.20, n: int = 56):
    mx, my = (p0[0] + p2[0]) / 2.0, (p0[1] + p2[1]) / 2.0
    dx, dy = p2[0] - p0[0], p2[1] - p0[1]
    dist = math.hypot(dx, dy)
    if dist < 1e-6:
        return [p0, p2]
    nx, ny = -dy / dist, dx / dist
    cx = mx + nx * dist * bend_mag * bend_sign
    cy = my + ny * dist * bend_mag * bend_sign
    pts = []
    for i in range(n + 1):
        t = i / n
        x = (1 - t) ** 2 * p0[0] + 2 * (1 - t) * t * cx + t ** 2 * p2[0]
        y = (1 - t) ** 2 * p0[1] + 2 * (1 - t) * t * cy + t ** 2 * p2[1]
        pts.append((x, y))
    return pts


def draw_flag_badge(draw, x, y, w, h, country_code: str, font_small):
    cc = (country_code or "IN").upper()
    if cc == "IN":
        s1 = h / 3.0
        draw.rectangle([x, y, x + w, y + s1], fill=(255, 153, 51))
        draw.rectangle([x, y + s1, x + w, y + 2 * s1], fill=(255, 255, 255))
        draw.rectangle([x, y + 2 * s1, x + w, y + h], fill=(19, 136, 8))
        cx, cy = x + w / 2.0, y + h / 2.0
        r = max(1.5, h * 0.14)
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(0, 0, 128))
    else:
        draw.rounded_rectangle([x, y, x + w, y + h], radius=max(2, int(h * 0.2)), fill=(55, 65, 81))
        tb = draw.textbbox((0, 0), cc[:2], font=font_small)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        draw.text((x + (w - tw) / 2.0, y + (h - th) / 2.0 - tb[1]), cc[:2], font=font_small, fill=(255, 255, 255))


def draw_label_pill(draw, text: str, sx: float, sy: float, font, font_small, s: float,
                    out_w: int, out_h: int, country_code: str = "IN", alpha: int = 240, offset=(10, -14)):
    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    flag_w, flag_h = int(20 * s), int(14 * s)
    pad_x, pad_y = int(8 * s), int(5 * s)
    gap = int(6 * s)
    pw = pad_x * 2 + flag_w + gap + tw
    ph = max(th, flag_h) + pad_y * 2

    px = sx + offset[0] * s
    py = sy + offset[1] * s
    margin = int(14 * s)
    px = max(margin, min(out_w - pw - margin, px))
    py = max(int(155 * s), min(out_h - ph - int(24 * s), py))

    draw.rounded_rectangle(
        [px, py, px + pw, py + ph],
        radius=max(4, int(7 * s)),
        fill=(22, 25, 31, alpha),
        outline=(255, 255, 255, int(alpha * 0.16)),
        width=max(1, int(s * 0.8)),
    )
    fy = py + (ph - flag_h) / 2.0
    draw_flag_badge(draw, px + pad_x, fy, flag_w, flag_h, country_code, font_small)
    ty = py + (ph - th) / 2.0 - bbox[1]
    draw.text((px + pad_x + flag_w + gap, ty), text, font=font, fill=(255, 255, 255, alpha))


def draw_pointer(draw, sx: float, sy: float, angle: float, color, size: float):
    cos_a, sin_a = math.cos(angle), math.sin(angle)

    def rot(px, py):
        return (sx + px * cos_a - py * sin_a, sy + px * sin_a + py * cos_a)

    # Outer glow halo
    draw.ellipse([sx - size * 1.15, sy - size * 1.15, sx + size * 1.15, sy + size * 1.15],
                 fill=(color[0], color[1], color[2], 70))
    draw.ellipse([sx - size * 0.85, sy - size * 0.85, sx + size * 0.85, sy + size * 0.85],
                 fill=(color[0], color[1], color[2], 110))

    pts = [
        rot(size * 1.18, 0),
        rot(-size * 0.86, -size * 0.72),
        rot(-size * 0.34, 0),
        rot(-size * 0.86, size * 0.72),
    ]
    draw.polygon(pts, fill=(255, 255, 255, 255), outline=(color[0], color[1], color[2], 235))


def render_travel_video(
    legs: List[dict],
    output_path: str,
    cache_dir: str,
    title: str = "My 2026 Travels:",
    resolution: str = "4k",   # "1080p" or "4k"
    fps: int = 30,
    seconds_per_leg: float = 0.42,
    finale_seconds: float = 2.6,
    audio_path: Optional[str] = None,
    progress_cb: Optional[Callable[[int, str], None]] = None,
):
    if len(legs) == 0:
        raise ValueError("Please add at least one trip leg.")

    if resolution.lower() == "4k":
        out_w, out_h = 2160, 3840
        crf = "16"
    else:
        out_w, out_h = 1080, 1920
        crf = "18"

    s = out_w / 720.0
    aspect = out_h / float(out_w)
    tm = TileManager(cache_dir=cache_dir)

    if progress_cb:
        progress_cb(3, "Calculating route & curved arcs...")

    # Precompute legs
    pair_counts = {}
    legs_data = []
    cum_km = 0.0
    all_x, all_y = [], []

    for i, leg in enumerate(legs):
        src_name = leg["from_name"]
        dst_name = leg["to_name"]
        p0_ll = (float(leg["from_lat"]), float(leg["from_lon"]))
        p2_ll = (float(leg["to_lat"]), float(leg["to_lon"]))
        p0 = latlon_to_world_norm(*p0_ll)
        p2 = latlon_to_world_norm(*p2_ll)
        all_x.extend([p0[0], p2[0]])
        all_y.extend([p0[1], p2[1]])

        d_km = haversine_km(*p0_ll, *p2_ll)
        cum_km += d_km

        key = tuple(sorted([src_name, dst_name]))
        cnt = pair_counts.get(key, 0)
        pair_counts[key] = cnt + 1
        bend_sign = 1.0 if (cnt % 2 == 0) else -1.0
        bend_mag = 0.16 + (cnt // 2) * 0.08

        pts = bezier_points_norm(p0, p2, bend_sign=bend_sign, bend_mag=bend_mag, n=64)
        mx, my = (p0[0] + p2[0]) / 2.0, (p0[1] + p2[1]) / 2.0
        dist_n = math.hypot(p2[0] - p0[0], p2[1] - p0[1])
        target_view_w = max(0.010, min(0.18, dist_n * 2.1 + 0.014))

        legs_data.append({
            "src": src_name,
            "dst": dst_name,
            "src_cc": leg.get("from_cc", "IN"),
            "dst_cc": leg.get("to_cc", "IN"),
            "mode": leg.get("mode", "Car"),
            "p0": p0,
            "p2": p2,
            "pts": pts,
            "km": d_km,
            "cum_km_start": cum_km - d_km,
            "cum_km_end": cum_km,
            "color": COLORS[i % len(COLORS)],
            "cam_x": mx,
            "cam_y": my,
            "view_w": target_view_w,
        })

    # Compute overview bbox for finale
    min_x, max_x = min(all_x), max(all_x)
    min_y, max_y = min(all_y), max(all_y)
    span_x = max(0.015, max_x - min_x)
    span_y = max(0.015, max_y - min_y)
    fin_cam_x = (min_x + max_x) / 2.0
    fin_cam_y = (min_y + max_y) / 2.0 - span_y * 0.06
    fin_view_w = max(span_x * 1.48, (span_y * 1.48) / aspect)

    # Prefetch sharp base zoom covering the whole route bbox
    pad_x = fin_view_w * 0.35
    pad_y = fin_view_w * aspect * 0.35
    z_overview = max(5, min(7, int(math.ceil(math.log2(out_w / (256.0 * fin_view_w))))))
    if progress_cb:
        progress_cb(6, f"Downloading satellite tiles (zoom {z_overview})...")
    tm.prefetch_bbox(
        max(0.0, fin_cam_x - fin_view_w / 2.0 - pad_x),
        max(0.0, fin_cam_y - fin_view_w * aspect / 2.0 - pad_y),
        min(1.0, fin_cam_x + fin_view_w / 2.0 + pad_x),
        min(1.0, fin_cam_y + fin_view_w * aspect / 2.0 + pad_y),
        z=z_overview,
        progress_cb=lambda d, t: progress_cb(6 + int(12 * d / max(1, t)), f"Downloading satellite tiles ({d}/{t})...") if progress_cb else None,
    )

    # Fonts scaled to output resolution
    font_header = load_font(int(34 * s), bold=True)
    font_km = load_font(int(58 * s), bold=True)
    font_km_unit = load_font(int(30 * s), bold=True)
    font_label = load_font(int(18 * s), bold=True)
    font_mode = load_font(int(18 * s), bold=True)
    font_small = load_font(int(8 * s), bold=True)

    frames_per_leg = max(6, int(round(seconds_per_leg * fps)))
    finale_frames = max(24, int(round(finale_seconds * fps)))
    total_frames = len(legs_data) * frames_per_leg + finale_frames

    # Pick up to ~10 non-overlapping major labels for finale
    unique_places = []
    seen_p = set()
    for ld in legs_data:
        for nm, pt, cc in [(ld["src"], ld["p0"], ld["src_cc"]), (ld["dst"], ld["p2"], ld["dst_cc"])]:
            if nm not in seen_p:
                seen_p.add(nm)
                unique_places.append((nm, pt, cc))

    temp_video = output_path if not audio_path else output_path + ".noaudio.mp4"
    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    cmd = [
        "ffmpeg", "-y",
        "-f", "rawvideo",
        "-vcodec", "rawvideo",
        "-s", f"{out_w}x{out_h}",
        "-pix_fmt", "rgb24",
        "-r", str(fps),
        "-i", "-",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-threads", "1",
        "-rc-lookahead", "10",
        "-crf", crf,
        "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
        temp_video,
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)

    cam_x = legs_data[0]["cam_x"]
    cam_y = legs_data[0]["cam_y"]
    view_w = legs_data[0]["view_w"]

    # Cap max zoom per resolution so it stays sharp and fast
    max_zoom = 8 if resolution.lower() == "4k" else 7

    for f in range(total_frames):
        in_finale = f >= len(legs_data) * frames_per_leg
        if not in_finale:
            leg_idx = f // frames_per_leg
            sub_f = f % frames_per_leg
            t_leg = smoothstep((sub_f + 1) / float(frames_per_leg))
            cur_leg = legs_data[leg_idx]
            tgt_x, tgt_y, tgt_w = cur_leg["cam_x"], cur_leg["cam_y"], cur_leg["view_w"]
            cam_x += (tgt_x - cam_x) * 0.22
            cam_y += (tgt_y - cam_y) * 0.22
            view_w += (tgt_w - view_w) * 0.16
            display_km = cur_leg["cum_km_start"] + cur_leg["km"] * t_leg
            active_legs_count = leg_idx
        else:
            fin_f = f - len(legs_data) * frames_per_leg
            t_fin = smoothstep(fin_f / float(max(1, finale_frames - int(fps * 0.6))))
            cam_x += (fin_cam_x - cam_x) * (0.08 + 0.14 * t_fin)
            cam_y += (fin_cam_y - cam_y) * (0.08 + 0.14 * t_fin)
            view_w += (fin_view_w - view_w) * (0.08 + 0.14 * t_fin)
            display_km = cum_km
            active_legs_count = len(legs_data)

        view_h = view_w * aspect
        left = cam_x - view_w / 2.0
        top = cam_y - view_h / 2.0

        ideal_z = max(z_overview, min(max_zoom, int(math.ceil(math.log2(out_w / (256.0 * view_w))))))
        frame_rgb = tm.render_crop(cam_x, cam_y, view_w, out_w, out_h, force_zoom=ideal_z)
        frame = frame_rgb.convert("RGBA")

        overlay = Image.new("RGBA", (out_w, out_h), (0, 0, 0, 0))
        odraw = ImageDraw.Draw(overlay)

        scale_x = out_w / view_w
        scale_y = out_h / view_h

        def to_screen(pt):
            return ((pt[0] - left) * scale_x, (pt[1] - top) * scale_y)

        # Completed arcs
        line_w_done = max(2, int(3.0 * s))
        for i in range(active_legs_count):
            leg = legs_data[i]
            s_pts = [to_screen(p) for p in leg["pts"]]
            c = leg["color"]
            odraw.line(s_pts, fill=(c[0], c[1], c[2], 215), width=line_w_done)

        # Visited dots
        visited = {}
        for i in range(active_legs_count):
            visited[legs_data[i]["src"]] = legs_data[i]["p0"]
            visited[legs_data[i]["dst"]] = legs_data[i]["p2"]
        dot_r = max(3, int(4.2 * s))
        for _, pt in visited.items():
            sx, sy = to_screen(pt)
            if -dot_r * 2 <= sx <= out_w + dot_r * 2 and -dot_r * 2 <= sy <= out_h + dot_r * 2:
                odraw.ellipse([sx - dot_r, sy - dot_r, sx + dot_r, sy + dot_r], fill=(255, 255, 255, 245))

        if not in_finale:
            pts = cur_leg["pts"]
            max_i = max(1, int(t_leg * (len(pts) - 1)))
            part_pts = [to_screen(p) for p in pts[: max_i + 1]]
            c = cur_leg["color"]
            odraw.line(part_pts, fill=(c[0], c[1], c[2], 90), width=max(4, int(9 * s)))
            odraw.line(part_pts, fill=(c[0], c[1], c[2], 255), width=max(2, int(4.2 * s)))

            cur_s = part_pts[-1]
            prev_s = part_pts[-2]
            ang = math.atan2(cur_s[1] - prev_s[1], cur_s[0] - prev_s[0])
            draw_pointer(odraw, cur_s[0], cur_s[1], ang, c, size=18 * s)

            src_s = to_screen(cur_leg["p0"])
            dst_s = to_screen(cur_leg["p2"])
            draw_label_pill(odraw, cur_leg["src"], src_s[0], src_s[1], font_label, font_small, s, out_w, out_h, cur_leg["src_cc"], alpha=230, offset=(10, 10))
            draw_label_pill(odraw, cur_leg["dst"], dst_s[0], dst_s[1], font_label, font_small, s, out_w, out_h, cur_leg["dst_cc"], alpha=248, offset=(10, -34))

            # Transport mode pill near bottom
            mode_txt = cur_leg["mode"].upper()
            mb = odraw.textbbox((0, 0), mode_txt, font=font_mode)
            mw, mh = mb[2] - mb[0], mb[3] - mb[1]
            mx_p = (out_w - mw) // 2
            my_p = int(out_h - 88 * s)
            odraw.rounded_rectangle(
                [mx_p - int(18 * s), my_p - int(8 * s), mx_p + mw + int(18 * s), my_p + mh + int(10 * s)],
                radius=int(20 * s),
                fill=(20, 22, 28, 220),
                outline=(255, 255, 255, 40),
                width=max(1, int(s)),
            )
            odraw.text((mx_p, my_p - mb[1]), mode_txt, font=font_mode, fill=(255, 255, 255, 245))
        else:
            label_alpha = int(245 * smoothstep((f - len(legs_data) * frames_per_leg) / max(1.0, fps * 0.7)))
            if label_alpha > 10:
                placed = []
                for nm, pt, cc in unique_places:
                    sx, sy = to_screen(pt)
                    # Simple anti-overlap check so finale stays clean
                    if all(math.hypot(sx - px, sy - py) > 66 * s for (px, py) in placed):
                        draw_label_pill(odraw, nm, sx, sy, font_label, font_small, s, out_w, out_h, cc, alpha=label_alpha, offset=(10, -14))
                        placed.append((sx, sy))
                    if len(placed) >= 12:
                        break

        # Top vignette for crisp text readability
        vig_h = int(215 * s)
        for y in range(0, vig_h, max(1, int(s))):
            a = int(148 * (1.0 - y / float(vig_h)) ** 1.35)
            odraw.rectangle([0, y, out_w, y + max(1, int(s))], fill=(8, 12, 18, a))

        # Header + km counter
        if title:
            hb = odraw.textbbox((0, 0), title, font=font_header)
            hx = (out_w - (hb[2] - hb[0])) // 2
            hy = int(72 * s)
            odraw.text((hx + int(2 * s), hy + int(2 * s)), title, font=font_header, fill=(0, 0, 0, 175))
            odraw.text((hx, hy), title, font=font_header, fill=(255, 255, 255, 255))

        km_num = f"{int(round(display_km)):,}"
        km_unit = " km"
        nb = odraw.textbbox((0, 0), km_num, font=font_km)
        ub = odraw.textbbox((0, 0), km_unit, font=font_km_unit)
        total_w = (nb[2] - nb[0]) + (ub[2] - ub[0])
        kx = (out_w - total_w) // 2
        ky = int(122 * s)
        odraw.text((kx + int(2 * s), ky + int(2 * s)), km_num, font=font_km, fill=(0, 0, 0, 185))
        odraw.text((kx, ky), km_num, font=font_km, fill=(255, 255, 255, 255))
        uy = ky + (nb[3] - nb[1]) - (ub[3] - ub[1]) - int(6 * s)
        odraw.text((kx + (nb[2] - nb[0]) + int(2 * s), uy + int(2 * s)), km_unit, font=font_km_unit, fill=(0, 0, 0, 185))
        odraw.text((kx + (nb[2] - nb[0]), uy), km_unit, font=font_km_unit, fill=(255, 255, 255, 240))

        comp = Image.alpha_composite(frame, overlay).convert("RGB")
        proc.stdin.write(comp.tobytes())

        if progress_cb and (f % 8 == 0 or f == total_frames - 1):
            pct = 18 + int(76 * (f + 1) / float(total_frames))
            progress_cb(pct, f"Rendering {resolution.upper()} frame {f + 1}/{total_frames}...")

    proc.stdin.close()
    proc.wait()

    # Optional audio mux
    if audio_path and os.path.exists(audio_path):
        if progress_cb:
            progress_cb(96, "Adding background audio...")
        mux_cmd = [
            "ffmpeg", "-y",
            "-i", temp_video,
            "-stream_loop", "-1",
            "-i", audio_path,
            "-c:v", "copy",
            "-c:a", "aac",
            "-b:a", "192k",
            "-shortest",
            "-movflags", "+faststart",
            output_path,
        ]
        subprocess.run(mux_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        try:
            os.remove(temp_video)
        except OSError:
            pass

    if progress_cb:
        progress_cb(100, "Done! Video ready to preview & download.")

    return {
        "output_path": output_path,
        "total_km": round(cum_km, 1),
        "total_frames": total_frames,
        "resolution": f"{out_w}x{out_h}",
    }
