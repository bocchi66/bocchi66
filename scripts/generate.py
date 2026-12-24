#!/usr/bin/env python3
"""Generate neofetch-style GitHub profile SVGs and README.md for bocchi66/bocchi66."""

from __future__ import annotations

import argparse
import colorsys
import datetime as dt
import hashlib
import json
import math
import os
import re
import statistics
import sys
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from PIL import Image, ImageEnhance, ImageFilter

try:
    import requests as _requests
except ImportError:
    _requests = None


ROOT_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT_DIR / "profile.config.json"
ASSETS_DIR = ROOT_DIR / "assets"
PREVIEWS_DIR = ROOT_DIR / "previews"
README_PATH = ROOT_DIR / "README.md"

FONT_STACK = (
    "'JetBrains Mono', 'Fira Code', 'Cascadia Code', "
    "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace"
)

THEMES: dict[str, dict[str, Any]] = {
    "dark": {
        "bg": "#16161e",
        "bg_alt": "#1e1e2e",
        "border": "#313244",
        "accent": "#f5a9b8",
        "accent_strong": "#ff8fab",
        "text": "#cdd6f4",
        "muted": "#9399b2",
        "dim": "#6c7086",
        "divider": "#45475a",
        "heatmap": ["#232433", "#5c2b40", "#8f3d5e", "#c95b84", "#ff8fab"],
        "swatches": [
            "#45475a",
            "#f38ba8",
            "#a6e3a1",
            "#f9e2af",
            "#89b4fa",
            "#f5a9b8",
            "#94e2d5",
            "#cdd6f4",
        ],
    },
    "light": {
        "bg": "#f8f9fc",
        "bg_alt": "#ffffff",
        "border": "#dce0e8",
        "accent": "#d64f7a",
        "accent_strong": "#c23b68",
        "text": "#2c2f3e",
        "muted": "#6c7086",
        "dim": "#8c8fa1",
        "divider": "#ccd0da",
        "heatmap": ["#ebedf0", "#ffd6e0", "#ffa8be", "#e86f95", "#c23b68"],
        "swatches": [
            "#5c5f77",
            "#d20f39",
            "#40a02b",
            "#df8e1d",
            "#1e66f5",
            "#d64f7a",
            "#179299",
            "#acb0be",
        ],
    },
}

LANG_COLORS: dict[str, str] = {
    "Python": "#3572A5",
    "TypeScript": "#3178c6",
    "JavaScript": "#f1e05a",
    "Rust": "#dea584",
    "Go": "#00ADD8",
    "C++": "#f34b7d",
    "C": "#555555",
    "C#": "#178600",
    "Java": "#b07219",
    "HTML": "#e34c26",
    "CSS": "#563d7c",
    "Vue": "#41b883",
    "Svelte": "#ff3e00",
    "Shell": "#89e051",
    "Lua": "#000080",
    "Dart": "#00B4AB",
    "Kotlin": "#A97BFF",
    "Swift": "#F05138",
    "Jupyter Notebook": "#DA5B0B",
}


def http_get_text(url: str, accept: str | None = None, timeout: int = 25, retries: int = 3) -> tuple[int, str]:
    """Perform an HTTP GET request using requests if available, else urllib, with retries."""
    import time

    headers = {"User-Agent": "bocchi66-profile-generator"}
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token and "api.github.com" in url:
        headers["Authorization"] = f"Bearer {token}"
    if accept:
        headers["Accept"] = accept

    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            if _requests is not None:
                resp = _requests.get(url, headers=headers, timeout=timeout)
                return resp.status_code, resp.text

            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
            return exc.code, body
        except Exception as exc:
            last_err = exc
            if attempt + 1 < retries:
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"HTTP GET failed for {url} after {retries} attempts: {last_err}")


def http_get_json(url: str, accept: str = "application/vnd.github+json") -> tuple[int, Any]:
    """Fetch JSON from an API endpoint."""
    status, text = http_get_text(url, accept=accept)
    if not text:
        return status, {}
    try:
        return status, json.loads(text)
    except json.JSONDecodeError:
        return status, {}


def fetch_github_data(username: str, top_n_langs: int = 3) -> dict[str, Any]:
    """Fetch live profile, repositories, commit count, and contributions from GitHub."""
    status, user = http_get_json(f"https://api.github.com/users/{username}")
    if status != 200 or not isinstance(user, dict) or "login" not in user:
        raise RuntimeError(f"Failed to fetch GitHub user {username}: HTTP {status}")

    # Paginate owned repositories
    repos: list[dict[str, Any]] = []
    page = 1
    while True:
        r_status, batch = http_get_json(
            f"https://api.github.com/users/{username}/repos?per_page=100&type=owner&sort=updated&page={page}"
        )
        if r_status != 200 or not isinstance(batch, list):
            if page == 1:
                raise RuntimeError(f"Failed to fetch repos for {username}: HTTP {r_status}")
            break
        if not batch:
            break
        repos.extend(batch)
        if len(batch) < 100:
            break
        page += 1

    total_stars = sum(int(r.get("stargazers_count") or 0) for r in repos)

    # Aggregate languages weighted by repo size (fallback to count 1 if size == 0)
    lang_weights: dict[str, int] = {}
    for r in repos:
        if r.get("fork"):
            continue
        lang = r.get("language")
        if lang:
            weight = max(int(r.get("size") or 0), 1)
            lang_weights[lang] = lang_weights.get(lang, 0) + weight

    if not lang_weights:
        for r in repos:
            lang = r.get("language")
            if lang:
                weight = max(int(r.get("size") or 0), 1)
                lang_weights[lang] = lang_weights.get(lang, 0) + weight

    total_weight = sum(lang_weights.values()) or 1
    sorted_langs = sorted(lang_weights.items(), key=lambda kv: kv[1], reverse=True)[:top_n_langs]
    top_languages = [
        {"name": name, "pct": round(w * 100 / total_weight)}
        for name, w in sorted_langs
    ]

    # Fetch contributions HTML page
    c_status, html = http_get_text(
        f"https://github.com/users/{username}/contributions",
        accept="text/html",
    )
    if c_status != 200 or not html:
        raise RuntimeError(f"Failed to fetch contributions page: HTTP {c_status}")

    contrib_data = parse_contributions_html(html)

    # Fetch total commits via search/commits
    commits_count: int | None = None
    s_status, search_res = http_get_json(
        f"https://api.github.com/search/commits?q=author:{username}",
        accept="application/vnd.github+json",
    )
    if s_status == 200 and isinstance(search_res, dict) and "total_count" in search_res:
        commits_count = int(search_res["total_count"])
    else:
        print(
            f"[warn] search/commits returned HTTP {s_status}; falling back to yearly contributions.",
            file=sys.stderr,
        )
        commits_count = contrib_data["total_contributions"]

    return {
        "user": user,
        "total_stars": total_stars,
        "top_languages": top_languages,
        "commits_count": commits_count,
        "contributions": contrib_data,
    }


def parse_contributions_html(html: str) -> dict[str, Any]:
    """Parse GitHub's contributions HTML table into chronologically sorted days and streaks."""
    m_total = re.search(r"([0-9,]+)\s+contributions?\s+in\s+the\s+last\s+year", html)
    total_contributions = int(m_total.group(1).replace(",", "")) if m_total else 0

    # Map tooltip IDs to exact counts
    tooltip_counts: dict[str, int] = {}
    for cid, text in re.findall(
        r'<tool-tip[^>]*for="([^"]+)"[^>]*>([^<]+)</tool-tip>', html
    ):
        text_clean = text.strip()
        if text_clean.startswith("No contributions"):
            tooltip_counts[cid] = 0
        else:
            m_num = re.match(r"([0-9,]+)\s+contributions?", text_clean)
            if m_num:
                tooltip_counts[cid] = int(m_num.group(1).replace(",", ""))

    td_pattern = re.compile(r"<td\b([^>]*)>", re.S)
    days_by_date: dict[dt.date, dict[str, Any]] = {}

    for attrs in td_pattern.findall(html):
        m_date = re.search(r'data-date="(\d{4}-\d{2}-\d{2})"', attrs)
        m_level = re.search(r'data-level="(\d)"', attrs)
        if not m_date or not m_level:
            continue
        date_val = dt.date.fromisoformat(m_date.group(1))
        level_val = int(m_level.group(1))
        m_id = re.search(r'id="([^"]+)"', attrs)
        cid = m_id.group(1) if m_id else ""
        count_val = tooltip_counts.get(cid, level_val)
        days_by_date[date_val] = {
            "date": date_val,
            "level": level_val,
            "count": count_val,
        }

    if not days_by_date:
        raise RuntimeError("Parsed 0 contribution days from GitHub contributions HTML.")

    days = [days_by_date[d] for d in sorted(days_by_date)]

    # Longest streak across the year
    longest_streak = 0
    running = 0
    prev_date: dt.date | None = None
    for day in days:
        active = day["count"] > 0 or day["level"] > 0
        if active:
            if prev_date is not None and (day["date"] - prev_date).days == 1:
                running += 1
            else:
                running = 1
            longest_streak = max(longest_streak, running)
            prev_date = day["date"]
        else:
            running = 0
            prev_date = None

    # Current streak ending at latest day (or yesterday if today has 0 so far)
    current_streak = 0
    idx = len(days) - 1
    if idx >= 0 and days[idx]["count"] == 0 and days[idx]["level"] == 0:
        idx -= 1
    while idx >= 0:
        d = days[idx]
        if d["count"] > 0 or d["level"] > 0:
            if idx == len(days) - 1 or current_streak == 0 or (days[idx + 1]["date"] - d["date"]).days == 1:
                current_streak += 1
                idx -= 1
            else:
                break
        else:
            break

    return {
        "total_contributions": total_contributions,
        "current_streak": current_streak,
        "longest_streak": longest_streak,
        "days": days,
    }


def _rgb_to_hsv(r: int, g: int, b: int) -> tuple[float, float, float]:
    return colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)


def _circular_hue_dist(h1: float, h2: float) -> float:
    d = abs(h1 - h2)
    return min(d, 1.0 - d)


def extract_foreground_mask(
    img: Image.Image,
    matting: str = "auto",
    white_sat_threshold: float = 0.12,
    color_dist_threshold: float = 55.0,
    hue_tolerance: float = 0.08,
    min_component_ratio: float = 0.03,
    bg_val_tolerance: float = 0.28,
    trim_right: float = 0.0,
    wall_sat_threshold: float = 0.16,
    wall_val_min: float = 0.72,
) -> tuple[Image.Image, list[list[bool]]]:
    """Remove background (saturation-based for white/gray, flood+components for color/warm_wall, or none) and return resized RGBA + fg mask."""
    rgba = img.convert("RGBA")
    if 0.0 < trim_right < 0.5:
        rw, rh = rgba.size
        rgba = rgba.crop((0, 0, max(1, int(round(rw * (1.0 - trim_right)))), rh))
    w, h = rgba.size
    max_dim = 360
    if max(w, h) > max_dim:
        scale = max_dim / max(w, h)
        w = max(1, int(round(w * scale)))
        h = max(1, int(round(h * scale)))
        rgba = rgba.resize((w, h), Image.Resampling.LANCZOS)

    if matting == "none":
        return rgba, [[True] * w for _ in range(h)]

    pixels = list(rgba.get_flattened_data() if hasattr(rgba, "get_flattened_data") else rgba.getdata())

    # Sample top edge & upper-half side borders to detect background color cleanly
    border_samples: list[tuple[int, int, int]] = []
    step_x = max(1, w // 24)
    step_y = max(1, h // 24)
    for x in range(0, w, step_x):
        r, g, b, a = pixels[x]
        if a >= 16:
            border_samples.append((r, g, b))
    for y in range(0, max(1, h // 2), step_y):
        for x in (0, w - 1):
            r, g, b, a = pixels[y * w + x]
            if a >= 16:
                border_samples.append((r, g, b))

    if border_samples:
        br = int(statistics.median(p[0] for p in border_samples))
        bg_c = int(statistics.median(p[1] for p in border_samples))
        bb = int(statistics.median(p[2] for p in border_samples))
    else:
        br, bg_c, bb = 255, 255, 255

    bh, bs, bv = _rgb_to_hsv(br, bg_c, bb)

    mode = matting
    if mode == "auto":
        mode = "white" if (bs < 0.14 and bv > 0.80) else "color"

    def is_bg_pixel(idx: int) -> bool:
        r, g, b, a = pixels[idx]
        if a < 16:
            return True
        if mode == "white":
            # Use saturation rather than brightness so white background & gray drop shadows are both caught
            _, s, v = _rgb_to_hsv(r, g, b)
            return s < white_sat_threshold and v > 0.35
        if mode == "warm_wall":
            _, s_p, v_p = _rgb_to_hsv(r, g, b)
            is_pink = (r - g > 10) and (b >= g - 2)
            if not is_pink and s_p < wall_sat_threshold and v_p >= wall_val_min:
                return True
            cx_p = idx % w
            if cx_p >= w - 12 and r > g > b and s_p < 0.30 and v_p < 0.88:
                return True
            return False
        dist = math.sqrt((r - br) ** 2 + (g - bg_c) ** 2 + (b - bb) ** 2)
        if dist < color_dist_threshold:
            return True
        h_p, s_p, v_p = _rgb_to_hsv(r, g, b)
        return s_p > 0.25 and abs(v_p - bv) <= bg_val_tolerance and _circular_hue_dist(h_p, bh) < hue_tolerance

    # 4-connected BFS flood fill from image borders (skip bottom edge for warm_wall)
    is_bg = [False] * (w * h)
    q: deque[int] = deque()

    y_borders = (0,) if mode == "warm_wall" else (0, h - 1)
    for x in range(w):
        for y in y_borders:
            idx = y * w + x
            if not is_bg[idx] and is_bg_pixel(idx):
                is_bg[idx] = True
                q.append(idx)
    for y in range(1, h - 1):
        for x in (0, w - 1):
            idx = y * w + x
            if not is_bg[idx] and is_bg_pixel(idx):
                is_bg[idx] = True
                q.append(idx)

    while q:
        curr = q.popleft()
        cx = curr % w
        cy = curr // w
        if cx > 0:
            n = curr - 1
            if not is_bg[n] and is_bg_pixel(n):
                is_bg[n] = True
                q.append(n)
        if cx + 1 < w:
            n = curr + 1
            if not is_bg[n] and is_bg_pixel(n):
                is_bg[n] = True
                q.append(n)
        if cy > 0:
            n = curr - w
            if not is_bg[n] and is_bg_pixel(n):
                is_bg[n] = True
                q.append(n)
        if cy + 1 < h:
            n = curr + w
            if not is_bg[n] and is_bg_pixel(n):
                is_bg[n] = True
                q.append(n)

    if mode == "color":
        # Global interior background-color pass to catch enclosed pockets (e.g., trapped between hair strands)
        for i in range(w * h):
            if not is_bg[i]:
                r, g, b, a = pixels[i]
                if a < 16:
                    is_bg[i] = True
                    continue
                dist = math.sqrt((r - br) ** 2 + (g - bg_c) ** 2 + (b - bb) ** 2)
                if dist < color_dist_threshold:
                    is_bg[i] = True
                    continue
                h_p, s_p, v_p = _rgb_to_hsv(r, g, b)
                if (
                    s_p > 0.20
                    and v_p > 0.48
                    and abs(v_p - bv) <= bg_val_tolerance
                    and _circular_hue_dist(h_p, bh) < hue_tolerance
                ):
                    is_bg[i] = True

        # 1px anti-aliased fringe erosion for pixels adjacent to background with residual bg hue spill
        bg_snap = list(is_bg)
        spill_tol = hue_tolerance * 1.25
        for y in range(h):
            row_off = y * w
            for x in range(w):
                idx = row_off + x
                if bg_snap[idx]:
                    continue
                adj_bg = (
                    (x > 0 and bg_snap[idx - 1])
                    or (x + 1 < w and bg_snap[idx + 1])
                    or (y > 0 and bg_snap[idx - w])
                    or (y + 1 < h and bg_snap[idx + w])
                )
                if adj_bg:
                    r, g, b, _ = pixels[idx]
                    h_p, s_p, v_p = _rgb_to_hsv(r, g, b)
                    if s_p > 0.15 and v_p > 0.45 and _circular_hue_dist(h_p, bh) < spill_tol:
                        is_bg[idx] = True

    # Connected-components filter on remaining foreground to remove floating text/noise
    fg = [not b for b in is_bg]
    visited = [False] * (w * h)
    components: list[list[int]] = []

    for i in range(w * h):
        if fg[i] and not visited[i]:
            comp: list[int] = []
            cq: deque[int] = deque([i])
            visited[i] = True
            while cq:
                curr = cq.popleft()
                comp.append(curr)
                cx = curr % w
                cy = curr // w
                if cx > 0 and fg[curr - 1] and not visited[curr - 1]:
                    visited[curr - 1] = True
                    cq.append(curr - 1)
                if cx + 1 < w and fg[curr + 1] and not visited[curr + 1]:
                    visited[curr + 1] = True
                    cq.append(curr + 1)
                if cy > 0 and fg[curr - w] and not visited[curr - w]:
                    visited[curr - w] = True
                    cq.append(curr - w)
                if cy + 1 < h and fg[curr + w] and not visited[curr + w]:
                    visited[curr + w] = True
                    cq.append(curr + w)
            components.append(comp)

    total_fg = sum(len(c) for c in components) or 1
    min_size = max(1, int(total_fg * min_component_ratio))
    clean_mask = [[False] * w for _ in range(h)]
    kept = 0
    for comp in components:
        if len(comp) >= min_size:
            kept += len(comp)
            for idx in comp:
                clean_mask[idx // w][idx % w] = True

    # Fallback: if everything was filtered, keep largest component
    if kept == 0 and components:
        largest = max(components, key=len)
        for idx in largest:
            clean_mask[idx // w][idx % w] = True

    return rgba, clean_mask


def harmonize_dot_color(r: int, g: int, b: int, theme: str) -> str:
    """Keep character colors crisp against dark or light terminal backgrounds."""
    if theme == "dark":
        lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
        if lum < 52:
            boost = (52 - lum) * 0.75
            r = min(255, int(r + boost))
            g = min(255, int(g + boost))
            b = min(255, int(b + boost * 1.1))
    else:
        lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
        if lum > 225:
            scale = 220.0 / max(lum, 1.0)
            r = int(r * scale)
            g = int(g * scale)
            b = int(b * scale)
    return f"#{r:02x}{g:02x}{b:02x}"


def render_dot_matrix_svg_group(
    image_path: Path,
    img_cfg: dict[str, Any],
    box_x: float,
    box_y: float,
    box_w: float,
    box_h: float,
    theme: str,
    cached_mask: tuple[Image.Image, list[list[bool]]] | None = None,
) -> tuple[str, tuple[Image.Image, list[list[bool]]], dict[str, Any]]:
    """Convert matted image into a centered SVG <g> of halftone circles."""
    if cached_mask is None:
        raw_img = Image.open(image_path)
        rgba, mask = extract_foreground_mask(
            raw_img,
            matting=str(img_cfg.get("matting", "auto")),
            white_sat_threshold=float(img_cfg.get("white_sat_threshold", 0.12)),
            color_dist_threshold=float(img_cfg.get("color_dist_threshold", 55)),
            hue_tolerance=float(img_cfg.get("hue_tolerance", 0.08)),
            min_component_ratio=float(img_cfg.get("min_component_ratio", 0.03)),
            bg_val_tolerance=float(img_cfg.get("bg_val_tolerance", 0.28)),
            trim_right=float(img_cfg.get("trim_right", 0.0)),
            wall_sat_threshold=float(img_cfg.get("wall_sat_threshold", 0.16)),
            wall_val_min=float(img_cfg.get("wall_val_min", 0.72)),
        )
    else:
        rgba, mask = cached_mask

    w, h = rgba.size
    orig_pixels = list(rgba.get_flattened_data() if hasattr(rgba, "get_flattened_data") else rgba.getdata())
    feature_enhance = bool(img_cfg.get("feature_enhance", False))
    if feature_enhance:
        enh = rgba.convert("RGB").filter(ImageFilter.UnsharpMask(radius=2.0, percent=190, threshold=2))
        enh = ImageEnhance.Contrast(enh).enhance(float(img_cfg.get("contrast", 1.42)))
        enh = ImageEnhance.Color(enh).enhance(float(img_cfg.get("saturation", 1.32)))
        pixels = list(enh.get_flattened_data() if hasattr(enh, "get_flattened_data") else enh.getdata())
    else:
        pixels = orig_pixels

    # Tight bounding box around foreground
    xs = [x for y in range(h) for x in range(w) if mask[y][x]]
    ys = [y for y in range(h) for x in range(w) if mask[y][x]]
    if not xs or not ys:
        return "<g></g>", (rgba, mask), {"dots": 0, "bbox": (0, 0, w, h)}

    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    pad_x = max(1, int((max_x - min_x + 1) * 0.02))
    pad_y = max(1, int((max_y - min_y + 1) * 0.02))
    crop_x0 = max(0, min_x - pad_x)
    crop_y0 = max(0, min_y - pad_y)
    crop_x1 = min(w - 1, max_x + pad_x)
    crop_y1 = min(h - 1, max_y + pad_y)

    cw = crop_x1 - crop_x0 + 1
    ch = crop_y1 - crop_y0 + 1

    max_cols = int(img_cfg.get("grid_cols", 46))
    max_rows = int(img_cfg.get("grid_rows", 58))

    # Fit grid preserving aspect ratio
    aspect = cw / ch
    if box_w / box_h > aspect:
        target_h = box_h
        target_w = box_h * aspect
        rows = max_rows
        cols = max(10, min(max_cols, int(round(rows * aspect))))
    else:
        target_w = box_w
        target_h = box_w / aspect
        cols = max_cols
        rows = max(10, min(max_rows, int(round(cols / aspect))))

    pitch = min(target_w / cols, target_h / rows)
    offset_x = box_x + (box_w - cols * pitch) / 2.0
    offset_y = box_y + (box_h - rows * pitch) / 2.0

    # Detect background mode & hue from upper border strip for color de-fringing
    b_samples: list[tuple[int, int, int]] = []
    for bx in range(0, w, max(1, w // 24)):
        r, g, b, a = orig_pixels[bx]
        if a >= 16:
            b_samples.append((r, g, b))
    for by in range(0, max(1, h // 2), max(1, h // 24)):
        for bx in (0, w - 1):
            r, g, b, a = orig_pixels[by * w + bx]
            if a >= 16:
                b_samples.append((r, g, b))
    if b_samples:
        bh, bs, bv = _rgb_to_hsv(
            int(statistics.median(p[0] for p in b_samples)),
            int(statistics.median(p[1] for p in b_samples)),
            int(statistics.median(p[2] for p in b_samples)),
        )
    else:
        bh, bs, bv = 0.0, 0.0, 1.0
    matting_cfg = str(img_cfg.get("matting", "auto"))
    bg_mode = ("white" if (bs < 0.14 and bv > 0.80) else "color") if matting_cfg == "auto" else matting_cfg

    def _is_bg_hue_spill(r: int, g: int, b: int, tol: float = 0.095, min_s: float = 0.16) -> bool:
        if bg_mode != "color":
            return False
        hh, ss, vv = _rgb_to_hsv(r, g, b)
        return ss > min_s and vv > 0.45 and _circular_hue_dist(hh, bh) < tol

    line_boost = float(img_cfg.get("line_boost", 0.58)) if feature_enhance else 0.0

    grid: list[list[tuple[int, int, int] | None]] = [[None] * cols for _ in range(rows)]
    for gy in range(rows):
        y0 = crop_y0 + int(gy * ch / rows)
        y1 = max(y0 + 1, crop_y0 + int((gy + 1) * ch / rows))
        for gx in range(cols):
            x0 = crop_x0 + int(gx * cw / cols)
            x1 = max(x0 + 1, crop_x0 + int((gx + 1) * cw / cols))

            fg_samples: list[tuple[int, int, int]] = []
            clean_samples: list[tuple[int, int, int]] = []
            cell_total = 0
            for py in range(y0, min(y1, h)):
                row_off = py * w
                m_row = mask[py]
                for px in range(x0, min(x1, w)):
                    cell_total += 1
                    if m_row[px]:
                        px_val = pixels[row_off + px]
                        orig_val = orig_pixels[row_off + px]
                        r, g, b = px_val[0], px_val[1], px_val[2]
                        fg_samples.append((r, g, b))
                        if not _is_bg_hue_spill(r, g, b) and not _is_bg_hue_spill(orig_val[0], orig_val[1], orig_val[2]):
                            clean_samples.append((r, g, b))

            fg_count = len(fg_samples)
            if cell_total == 0 or fg_count / cell_total < 0.35:
                continue

            use_samples = clean_samples if clean_samples else fg_samples
            n_samp = len(use_samples)
            ar = sum(p[0] for p in use_samples) // n_samp
            ag = sum(p[1] for p in use_samples) // n_samp
            ab = sum(p[2] for p in use_samples) // n_samp

            if line_boost > 0.0 and n_samp >= 4:
                scored = sorted(
                    ((0.2126 * p[0] + 0.7152 * p[1] + 0.0722 * p[2], p) for p in use_samples),
                    key=lambda item: item[0],
                )
                q_n = max(1, n_samp // 4)
                dark_pts = [item[1] for item in scored[:q_n]]
                dr = sum(p[0] for p in dark_pts) // q_n
                dg = sum(p[1] for p in dark_pts) // q_n
                db = sum(p[2] for p in dark_pts) // q_n
                mean_lum = 0.2126 * ar + 0.7152 * ag + 0.0722 * ab
                dark_lum = 0.2126 * dr + 0.7152 * dg + 0.0722 * db
                diff = mean_lum - dark_lum
                if diff > 14.0:
                    weight = min(line_boost, line_boost * ((diff - 14.0) / 55.0))
                    ar = int(round(ar * (1.0 - weight) + dr * weight))
                    ag = int(round(ag * (1.0 - weight) + dg * weight))
                    ab = int(round(ab * (1.0 - weight) + db * weight))

            grid[gy][gx] = (ar, ag, ab)

    if bg_mode == "none":
        # Rounded-rectangle corner clipping for full-frame anime screencaps
        r_frac = max(0.0, min(0.5, float(img_cfg.get("corner_radius", 0.12))))
        rad_cells = r_frac * min(cols, rows)
        if rad_cells > 0.5:
            for y in range(rows):
                for x in range(cols):
                    cx_c = x + 0.5
                    cy_c = y + 0.5
                    dx = max(0.0, rad_cells - cx_c, cx_c - (cols - rad_cells))
                    dy = max(0.0, rad_cells - cy_c, cy_c - (rows - rad_cells))
                    if dx * dx + dy * dy > rad_cells * rad_cells:
                        grid[y][x] = None
    else:
        if bg_mode in ("color", "warm_wall"):
            # 2x2 morphological opening: prune 1-dot-wide stray hair tendrils & bottom-left spikes
            keep = [[False] * cols for _ in range(rows)]
            for y in range(rows - 1):
                for x in range(cols - 1):
                    if (
                        grid[y][x] is not None
                        and grid[y][x + 1] is not None
                        and grid[y + 1][x] is not None
                        and grid[y + 1][x + 1] is not None
                    ):
                        keep[y][x] = True
                        keep[y][x + 1] = True
                        keep[y + 1][x] = True
                        keep[y + 1][x + 1] = True
            for y in range(rows):
                for x in range(cols):
                    if not keep[y][x]:
                        grid[y][x] = None

        # Keep only largest 4-connected component on dot grid
        g_vis = [[False] * cols for _ in range(rows)]
        g_comps: list[list[tuple[int, int]]] = []
        for y in range(rows):
            for x in range(cols):
                if grid[y][x] is not None and not g_vis[y][x]:
                    comp_pts: list[tuple[int, int]] = []
                    gq: deque[tuple[int, int]] = deque([(x, y)])
                    g_vis[y][x] = True
                    while gq:
                        cx_g, cy_g = gq.popleft()
                        comp_pts.append((cx_g, cy_g))
                        for nx, ny in ((cx_g - 1, cy_g), (cx_g + 1, cy_g), (cx_g, cy_g - 1), (cx_g, cy_g + 1)):
                            if 0 <= nx < cols and 0 <= ny < rows and grid[ny][nx] is not None and not g_vis[ny][nx]:
                                g_vis[ny][nx] = True
                                gq.append((nx, ny))
                    g_comps.append(comp_pts)
        if len(g_comps) > 1:
            largest_pts = set(max(g_comps, key=len))
            for y in range(rows):
                for x in range(cols):
                    if (x, y) not in largest_pts:
                        grid[y][x] = None

        # Optional bottom-hem overhang fill (e.g. anon.webp)
        if bool(img_cfg.get("fill_bottom_hem", False)):
            start_y = max(1, int(rows * 0.84))
            for y in range(start_y, rows):
                for x in range(cols):
                    if grid[y][x] is None and grid[y - 1][x] is not None:
                        above = grid[y - 1][x]
                        assert above is not None
                        if x + 1 < cols and grid[y][x + 1] is not None:
                            right = grid[y][x + 1]
                            assert right is not None
                            grid[y][x] = (
                                (above[0] * 3 + right[0]) // 4,
                                (above[1] * 3 + right[1]) // 4,
                                (above[2] * 3 + right[2]) // 4,
                            )
                        else:
                            grid[y][x] = above

    # Final background-hue spill guard on emitted dots
    if bg_mode == "color":
        for y in range(rows):
            for x in range(cols):
                cell = grid[y][x]
                if cell is not None and _is_bg_hue_spill(*cell, tol=0.09, min_s=0.15):
                    nbrs = []
                    for dy in (-1, 0, 1):
                        for dx in (-1, 0, 1):
                            if dx == 0 and dy == 0:
                                continue
                            nx, ny = x + dx, y + dy
                            if 0 <= nx < cols and 0 <= ny < rows and grid[ny][nx] is not None:
                                nc = grid[ny][nx]
                                assert nc is not None
                                if not _is_bg_hue_spill(*nc, tol=0.09, min_s=0.15):
                                    nbrs.append(nc)
                    if nbrs:
                        grid[y][x] = (
                            sum(p[0] for p in nbrs) // len(nbrs),
                            sum(p[1] for p in nbrs) // len(nbrs),
                            sum(p[2] for p in nbrs) // len(nbrs),
                        )
                    else:
                        grid[y][x] = None

    circles: list[str] = []
    for gy in range(rows):
        for gx in range(cols):
            cell = grid[gy][gx]
            if cell is None:
                continue
            ar, ag, ab = cell
            lum = (0.2126 * ar + 0.7152 * ag + 0.0722 * ab) / 255.0

            # Subtle halftone modulation: keep dots well-formed and crisp
            if theme == "dark":
                rad_factor = 0.40 + 0.08 * lum
            else:
                rad_factor = 0.47 - 0.07 * lum
            rad = round(pitch * rad_factor, 1)
            cx = round(offset_x + (gx + 0.5) * pitch, 1)
            cy = round(offset_y + (gy + 0.5) * pitch, 1)
            color = harmonize_dot_color(ar, ag, ab, theme)
            circles.append(f'<circle cx="{cx}" cy="{cy}" r="{rad}" fill="{color}"/>')

    meta = {
        "dots": len(circles),
        "bbox": (crop_x0, crop_y0, crop_x1, crop_y1),
        "img_size": (w, h),
    }
    return f'<g id="portrait-dots">\n    ' + "\n    ".join(circles) + "\n  </g>", (rgba, mask), meta


def format_uptime(created_at_iso: str, custom_since: str = "") -> str:
    """Compute 'X yrs Y days' from custom_since or GitHub created_at."""
    today = dt.datetime.now(dt.timezone.utc).date()
    if custom_since.strip():
        start = dt.date.fromisoformat(custom_since.strip()[:10])
    else:
        start = dt.date.fromisoformat(created_at_iso[:10])
    total_days = max(0, (today - start).days)
    years = total_days // 365
    days = total_days % 365
    return f"{years} yrs {days} days"


def render_neofetch_svg(
    cfg: dict[str, Any],
    data: dict[str, Any],
    theme: str,
    dots_group: str,
) -> str:
    """Render the neofetch terminal card SVG."""
    t = THEMES[theme]
    user = data["user"]
    profile_cfg = cfg["profile"]
    term_cfg = cfg["terminal"]
    username = escape(user["login"])
    host = escape(str(term_cfg.get("host", "github")))
    title = escape(str(term_cfg.get("title", f"{user['login']}@github: ~")))
    bio = escape((user.get("bio") or "").strip())

    os_val = escape(str(profile_cfg.get("os", "Linux")))
    uptime_val = escape(format_uptime(user["created_at"], str(profile_cfg.get("uptime_since", ""))))
    focus_val = escape(str(profile_cfg.get("focus", "")))
    contact_val = escape(str(profile_cfg.get("contact", "")))

    langs = data["top_languages"]
    commits_str = f"{data['commits_count']:,}"
    stars_str = f"{data['total_stars']:,}"
    repos_str = f"{int(user.get('public_repos', 0)):,}"
    followers_str = f"{int(user.get('followers', 0)):,}"

    width, height = 860, 400
    rx = 344

    # Build language pills inline
    lang_x = rx + 96
    lang_svg_parts: list[str] = []
    if langs:
        for idx, item in enumerate(langs):
            lname = item["name"]
            lpct = item["pct"]
            lcol = LANG_COLORS.get(lname, t["accent"])
            label = f"{lname} {lpct}%"
            lang_svg_parts.append(
                f'<circle cx="{lang_x + 4}" cy="166" r="4" fill="{lcol}"/>'
                f'<text x="{lang_x + 12}" y="170" font-size="12.5" fill="{t["text"]}">{escape(label)}</text>'
            )
            lang_x += 12 + len(label) * 7.6 + 14
    else:
        lang_svg_parts.append(
            f'<text x="{lang_x}" y="170" font-size="12.5" fill="{t["muted"]}">N/A</text>'
        )

    swatches_svg = "\n    ".join(
        f'<rect x="{rx + i * 26}" y="336" width="22" height="14" rx="3" fill="{col}"/>'
        for i, col in enumerate(t["swatches"])
    )

    bio_line = (
        f'<text x="{rx}" y="114" font-size="12.5" fill="{t["muted"]}"># {bio}</text>'
        if bio
        else ""
    )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="{username} neofetch profile card">
  <style>
    text {{ font-family: {FONT_STACK}; }}
  </style>
  <rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="12" fill="{t["bg"]}" stroke="{t["border"]}"/>
  <!-- Terminal titlebar -->
  <path d="M 1 12.5 A 11.5 11.5 0 0 1 12.5 1 L {width - 12.5} 1 A 11.5 11.5 0 0 1 {width - 1} 12.5 L {width - 1} 36 L 1 36 Z" fill="{t["bg_alt"]}"/>
  <line x1="1" y1="36" x2="{width - 1}" y2="36" stroke="{t["border"]}"/>
  <circle cx="20" cy="18.5" r="5.5" fill="#ff5f56"/>
  <circle cx="38" cy="18.5" r="5.5" fill="#ffbd2e"/>
  <circle cx="56" cy="18.5" r="5.5" fill="#27c93f"/>
  <text x="{width // 2}" y="23" text-anchor="middle" font-size="12.5" font-weight="600" fill="{t["muted"]}">{title}</text>

  <!-- Left: Dot-matrix portrait -->
  {dots_group}

  <!-- Right: Neofetch info -->
  <text x="{rx}" y="76" font-size="16" font-weight="700" fill="{t["accent_strong"]}">{username}<tspan fill="{t["muted"]}">@</tspan><tspan fill="{t["accent"]}">{host}</tspan></text>
  <line x1="{rx}" y1="90" x2="824" y2="90" stroke="{t["divider"]}" stroke-dasharray="4 3"/>
  {bio_line}

  <text x="{rx}" y="142" font-size="13" font-weight="700" fill="{t["accent"]}">OS</text>
  <text x="{rx + 96}" y="142" font-size="13" fill="{t["text"]}">{os_val}</text>

  <text x="{rx}" y="170" font-size="13" font-weight="700" fill="{t["accent"]}">Languages</text>
  {"".join(lang_svg_parts)}

  <text x="{rx}" y="198" font-size="13" font-weight="700" fill="{t["accent"]}">Uptime</text>
  <text x="{rx + 96}" y="198" font-size="13" fill="{t["text"]}">{uptime_val}</text>

  <text x="{rx}" y="226" font-size="13" font-weight="700" fill="{t["accent"]}">Focus</text>
  <text x="{rx + 96}" y="226" font-size="13" fill="{t["text"]}">{focus_val}</text>

  <text x="{rx}" y="254" font-size="13" font-weight="700" fill="{t["accent"]}">Contact</text>
  <text x="{rx + 96}" y="254" font-size="13" fill="{t["text"]}">{contact_val}</text>

  <line x1="{rx}" y1="272" x2="824" y2="272" stroke="{t["divider"]}" stroke-dasharray="4 3"/>

  <text x="{rx}" y="295" font-size="13" font-weight="700" fill="{t["accent"]}">Commits</text>
  <text x="{rx + 96}" y="295" font-size="13" fill="{t["text"]}">{commits_str}</text>
  <text x="{rx + 215}" y="295" font-size="13" font-weight="700" fill="{t["accent"]}">Stars</text>
  <text x="{rx + 295}" y="295" font-size="13" fill="{t["text"]}">{stars_str}</text>

  <text x="{rx}" y="319" font-size="13" font-weight="700" fill="{t["accent"]}">Repos</text>
  <text x="{rx + 96}" y="319" font-size="13" fill="{t["text"]}">{repos_str}</text>
  <text x="{rx + 215}" y="319" font-size="13" font-weight="700" fill="{t["accent"]}">Followers</text>
  <text x="{rx + 295}" y="319" font-size="13" fill="{t["text"]}">{followers_str}</text>

  <!-- Terminal palette swatches -->
  {swatches_svg}
</svg>
'''


def _button_icon_svg(icon: str, color: str) -> str:
    """Return a minimal 18x18 vector icon positioned at (18, 20)."""
    if icon == "globe":
        return (
            f'<g transform="translate(18, 20)" stroke="{color}" stroke-width="1.6" fill="none" stroke-linecap="round" stroke-linejoin="round">'
            f'<circle cx="9" cy="9" r="7.5"/>'
            f'<ellipse cx="9" cy="9" rx="3.4" ry="7.5"/>'
            f'<line x1="1.8" y1="9" x2="16.2" y2="9"/>'
            f"</g>"
        )
    if icon == "twitter":
        return (
            f'<g transform="translate(18, 20)" stroke="{color}" stroke-width="1.7" fill="none" stroke-linecap="round" stroke-linejoin="round">'
            f'<path d="M2.5 2.5 L15.5 15.5"/>'
            f'<path d="M15.5 2.5 L2.5 15.5"/>'
            f"</g>"
        )
    if icon == "bilibili":
        return (
            f'<g transform="translate(18, 20)" stroke="{color}" stroke-width="1.6" fill="none" stroke-linecap="round" stroke-linejoin="round">'
            f'<path d="M5.5 2 L8.2 5 M12.5 2 L9.8 5"/>'
            f'<rect x="2" y="5" width="14" height="10.5" rx="2.5"/>'
            f'<line x1="6" y1="9" x2="6" y2="11"/>'
            f'<line x1="12" y1="9" x2="12" y2="11"/>'
            f"</g>"
        )
    if icon == "mail":
        return (
            f'<g transform="translate(18, 20)" stroke="{color}" stroke-width="1.6" fill="none" stroke-linecap="round" stroke-linejoin="round">'
            f'<rect x="1.5" y="3" width="15" height="12" rx="2"/>'
            f'<path d="M2 4 L9 10 L16 4"/>'
            f"</g>"
        )
    return (
        f'<g transform="translate(18, 20)" stroke="{color}" stroke-width="1.6" fill="none" stroke-linecap="round">'
        f'<path d="M7 11 L11 7"/>'
        f'<rect x="2" y="2" width="14" height="14" rx="4"/>'
        f"</g>"
    )


def render_button_svg(link: dict[str, Any], theme: str) -> str:
    """Render a terminal-styled clickable link button SVG."""
    t = THEMES[theme]
    w, h = 274, 58
    label = escape(str(link.get("label", "Link")))
    sublabel = escape(str(link.get("sublabel", "")))
    icon = str(link.get("icon", "link"))
    icon_svg = _button_icon_svg(icon, t["accent_strong"])

    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-label="{label}">
  <style>
    text {{ font-family: {FONT_STACK}; }}
  </style>
  <rect x="0.5" y="0.5" width="{w - 1}" height="{h - 1}" rx="10" fill="{t["bg"]}" stroke="{t["border"]}"/>
  <rect x="1" y="10" width="3" height="{h - 20}" rx="1.5" fill="{t["accent_strong"]}"/>
  {icon_svg}
  <text x="48" y="26" font-size="13.5" font-weight="700" fill="{t["text"]}">{label}</text>
  <text x="48" y="43" font-size="11.5" fill="{t["muted"]}">{sublabel}</text>
  <text x="{w - 22}" y="34" text-anchor="middle" font-size="14" font-weight="700" fill="{t["accent"]}">&#8599;</text>
</svg>
'''


def render_heatmap_svg(data: dict[str, Any], theme: str) -> str:
    """Render the 52/53-week GitHub contribution heatmap in Anon-pink terminal styling."""
    t = THEMES[theme]
    contrib = data["contributions"]
    days: list[dict[str, Any]] = contrib["days"]
    total = contrib["total_contributions"]
    cur_streak = contrib["current_streak"]
    max_streak = contrib["longest_streak"]

    width, height = 860, 225
    palette = t["heatmap"]

    # Align weeks starting on Sunday (weekday: Sun=0..Sat=6 via (d.weekday()+1)%7)
    first_date: dt.date = days[0]["date"]
    start_offset = (first_date.weekday() + 1) % 7
    grid_start = first_date - dt.timedelta(days=start_offset)

    cell_size = 11.5
    cell_gap = 3.2
    step = cell_size + cell_gap
    grid_x0 = 46.0
    grid_y0 = 78.0

    # Month labels (placed at first week containing the 1st of a month, or start week)
    month_names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    month_labels: list[str] = []
    seen_months: set[tuple[int, int]] = set()
    last_label_x = -100.0

    cells_svg: list[str] = []
    max_week = 0
    for day in days:
        d: dt.date = day["date"]
        delta_days = (d - grid_start).days
        week_idx = delta_days // 7
        row_idx = delta_days % 7
        max_week = max(max_week, week_idx)

        cx = round(grid_x0 + week_idx * step, 1)
        cy = round(grid_y0 + row_idx * step, 1)
        lvl = max(0, min(4, int(day["level"])))
        fill = palette[lvl]
        cells_svg.append(
            f'<rect x="{cx}" y="{cy}" width="{cell_size}" height="{cell_size}" rx="2.5" fill="{fill}"/>'
        )

        ym = (d.year, d.month)
        if ym not in seen_months and d.day <= 7:
            seen_months.add(ym)
            if cx - last_label_x >= 28:
                month_labels.append(
                    f'<text x="{cx}" y="68" font-size="11" fill="{t["muted"]}">{month_names[d.month - 1]}</text>'
                )
                last_label_x = cx

    # Weekday labels (Mon, Wed, Fri -> rows 1, 3, 5)
    weekday_labels = []
    for row_idx, label in ((1, "Mon"), (3, "Wed"), (5, "Fri")):
        ly = round(grid_y0 + row_idx * step + 9.5, 1)
        weekday_labels.append(
            f'<text x="16" y="{ly}" font-size="10.5" fill="{t["dim"]}">{label}</text>'
        )

    # Legend
    legend_x0 = width - 165
    legend_y = 197
    legend_rects = "\n    ".join(
        f'<rect x="{legend_x0 + 36 + i * 16}" y="{legend_y - 10}" width="11.5" height="11.5" rx="2.5" fill="{col}"/>'
        for i, col in enumerate(palette)
    )

    updated_str = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d UTC")
    summary_text = f"{total:,} contributions · streak {cur_streak}d · max {max_streak}d"

    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="GitHub contribution heatmap">
  <style>
    text {{ font-family: {FONT_STACK}; }}
  </style>
  <rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="12" fill="{t["bg"]}" stroke="{t["border"]}"/>
  <path d="M 1 12.5 A 11.5 11.5 0 0 1 12.5 1 L {width - 12.5} 1 A 11.5 11.5 0 0 1 {width - 1} 12.5 L {width - 1} 36 L 1 36 Z" fill="{t["bg_alt"]}"/>
  <line x1="1" y1="36" x2="{width - 1}" y2="36" stroke="{t["border"]}"/>
  <circle cx="20" cy="18.5" r="5.5" fill="#ff5f56"/>
  <circle cx="38" cy="18.5" r="5.5" fill="#ffbd2e"/>
  <circle cx="56" cy="18.5" r="5.5" fill="#27c93f"/>
  <text x="76" y="23" font-size="12" fill="{t["muted"]}">$ git log --graph --contributions --last-year</text>
  <text x="{width - 18}" y="23" text-anchor="end" font-size="12" font-weight="600" fill="{t["accent"]}">{escape(summary_text)}</text>

  {"".join(month_labels)}
  {"".join(weekday_labels)}
  <g id="heatmap-cells">
    {"".join(cells_svg)}
  </g>

  <text x="16" y="{legend_y}" font-size="11" fill="{t["dim"]}">Updated {updated_str}</text>
  <text x="{legend_x0}" y="{legend_y}" font-size="11" fill="{t["muted"]}">Less</text>
  {legend_rects}
  <text x="{legend_x0 + 122}" y="{legend_y}" font-size="11" fill="{t["muted"]}">More</text>
</svg>
'''


def write_svg_with_hash(filename: str, content: str) -> str:
    """Write SVG to assets/ and return 8-char SHA256 content hash."""
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    raw = content.encode("utf-8")
    (ASSETS_DIR / filename).write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()[:8]


def build_readme(cfg: dict[str, Any], hashes: dict[str, str]) -> str:
    """Build README.md with strictly 3 blocks and ?v=<hash> cache-busted raw URLs."""
    repo = cfg["repo"]
    branch = cfg.get("branch", "main")
    base = f"https://raw.githubusercontent.com/{repo}/{branch}/assets"

    def pic(name: str, alt: str, width: str | None = None) -> str:
        dark_f = f"{name}-dark.svg"
        light_f = f"{name}-light.svg"
        dark_url = f"{base}/{dark_f}?v={hashes[dark_f]}"
        light_url = f"{base}/{light_f}?v={hashes[light_f]}"
        w_attr = f' width="{width}"' if width else ""
        return (
            f"<picture>\n"
            f'  <source media="(prefers-color-scheme: dark)" srcset="{dark_url}">\n'
            f'  <source media="(prefers-color-scheme: light)" srcset="{light_url}">\n'
            f'  <img alt="{escape(alt)}" src="{dark_url}"{w_attr}>\n'
            f"</picture>"
        )

    btn_blocks: list[str] = []
    for link in cfg["links"]:
        bid = link["id"]
        url = escape(link["url"], {'"': "&quot;"})
        label = link["label"]
        dark_f = f"{bid}-dark.svg"
        light_f = f"{bid}-light.svg"
        dark_url = f"{base}/{dark_f}?v={hashes[dark_f]}"
        light_url = f"{base}/{light_f}?v={hashes[light_f]}"
        btn_blocks.append(
            f'  <a href="{url}" target="_blank" rel="noopener noreferrer">\n'
            f"    <picture>\n"
            f'      <source media="(prefers-color-scheme: dark)" srcset="{dark_url}">\n'
            f'      <source media="(prefers-color-scheme: light)" srcset="{light_url}">\n'
            f'      <img alt="{escape(label)}" src="{dark_url}" width="274">\n'
            f"    </picture>\n"
            f"  </a>"
        )

    neofetch_pic = pic("neofetch", f"{cfg['username']} neofetch terminal card")
    heatmap_pic = pic("heatmap", f"{cfg['username']} contribution heatmap")
    buttons_joined = "\n".join(btn_blocks)

    return (
        f'<p align="center">\n{neofetch_pic}\n</p>\n\n'
        f'<p align="center">\n{buttons_joined}\n</p>\n\n'
        f'<p align="center">\n{heatmap_pic}\n</p>\n'
    )


def resolve_image_config(cfg: dict[str, Any], override_name: str | None = None) -> tuple[str, dict[str, Any]]:
    """Resolve active image preset (supports named preset, 'daily' rotation, or legacy flat config)."""
    raw_img = cfg["image"]
    if "presets" not in raw_img:
        return "default", raw_img

    presets: dict[str, dict[str, Any]] = raw_img["presets"]
    names = list(presets.keys())
    if not names:
        raise ValueError("image.presets in profile.config.json is empty.")

    target = override_name or str(raw_img.get("active", names[0]))
    if target == "daily":
        day_idx = dt.datetime.now(dt.timezone.utc).timetuple().tm_yday
        target = names[day_idx % len(names)]

    if target not in presets:
        raise ValueError(f"Unknown image preset '{target}'. Available presets: {', '.join(names)}")
    return target, presets[target]


def render_preset_neofetch(
    cfg: dict[str, Any],
    data: dict[str, Any],
    img_cfg: dict[str, Any],
    theme: str,
    cached_mask: tuple[Image.Image, list[list[bool]]] | None = None,
) -> tuple[str, tuple[Image.Image, list[list[bool]]], dict[str, Any]]:
    """Render a neofetch SVG string for a given image preset and theme."""
    img_path = ROOT_DIR / img_cfg["path"]
    if not img_path.exists():
        raise FileNotFoundError(f"Source image not found: {img_path}")
    dots_group, cached_mask, meta = render_dot_matrix_svg_group(
        img_path,
        img_cfg,
        box_x=20.0,
        box_y=46.0,
        box_w=296.0,
        box_h=338.0,
        theme=theme,
        cached_mask=cached_mask,
    )
    return render_neofetch_svg(cfg, data, theme, dots_group), cached_mask, meta


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate neofetch-style GitHub profile SVGs and README.md")
    parser.add_argument("--all-previews", action="store_true", help="Also generate preview SVGs for all presets into previews/")
    parser.add_argument("--preset", type=str, default=None, help="Temporarily override image.active preset")
    args = parser.parse_args()

    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    username = cfg["username"]
    top_n_langs = int(cfg["profile"].get("top_languages_count", 3))

    preset_name, img_cfg = resolve_image_config(cfg, override_name=args.preset)
    print(f"Fetching live GitHub data for {username} (active image preset: {preset_name})...")
    data = fetch_github_data(username, top_n_langs=top_n_langs)

    hashes: dict[str, str] = {}
    cached_mask = None

    for theme in ("dark", "light"):
        neo_svg, cached_mask, meta = render_preset_neofetch(cfg, data, img_cfg, theme, cached_mask=cached_mask)
        print(f"Rendered {preset_name} ({theme}): {meta['dots']} dots, bbox={meta['bbox']}")
        hashes[f"neofetch-{theme}.svg"] = write_svg_with_hash(f"neofetch-{theme}.svg", neo_svg)

        for link in cfg["links"]:
            bid = link["id"]
            btn_svg = render_button_svg(link, theme)
            hashes[f"{bid}-{theme}.svg"] = write_svg_with_hash(f"{bid}-{theme}.svg", btn_svg)

        hm_svg = render_heatmap_svg(data, theme)
        hashes[f"heatmap-{theme}.svg"] = write_svg_with_hash(f"heatmap-{theme}.svg", hm_svg)

    readme_content = build_readme(cfg, hashes)
    README_PATH.write_text(readme_content, encoding="utf-8")
    print(f"Generated {len(hashes)} SVGs and updated {README_PATH.name}.")

    if args.all_previews and "presets" in cfg.get("image", {}):
        PREVIEWS_DIR.mkdir(parents=True, exist_ok=True)
        for pname, pcfg in cfg["image"]["presets"].items():
            p_mask = None
            for theme in ("dark", "light"):
                p_svg, p_mask, p_meta = render_preset_neofetch(cfg, data, pcfg, theme, cached_mask=p_mask)
                out_path = PREVIEWS_DIR / f"neofetch-{pname}-{theme}.svg"
                out_path.write_text(p_svg, encoding="utf-8")
            print(f"Previewed {pname}: {p_meta['dots']} dots -> previews/neofetch-{pname}-{{dark,light}}.svg")


if __name__ == "__main__":
    main()
