#!/usr/bin/env python3
"""
Dynamic GitHub "Code Territory" generator.

Builds assets/voronoi-territory.svg: a weighted Voronoi (power) diagram in
which every language owns a territory whose AREA equals its share of your code.
"""

import html
import math
import os
import posixpath
import random
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import requests
from scipy.optimize import least_squares


# ============================================================
# CONFIGURATION
# ============================================================

USERNAME = os.getenv("GITHUB_USERNAME", "Shivangi1224")

API_URL = "https://api.github.com"

OUTPUT_FILE = Path(os.getenv("OUTPUT_FILE", "assets/voronoi-territory.svg"))

# Canvas. GitHub's README column is roughly 830-890px wide, so a 960px canvas
# is shown at about 0.9x and 12-16px text stays readable.
SVG_WIDTH = 960
SVG_HEIGHT = 460

MAP_LEFT = 32
MAP_TOP = 72
MAP_WIDTH = 612
MAP_HEIGHT = 320
MAP_ASPECT = MAP_WIDTH / MAP_HEIGHT  

# Legend column
LEGEND_LEFT = 684
LEGEND_RIGHT = SVG_WIDTH - 32

# Show at most this many languages (the rest is merged into "Other")
MAX_LANGUAGES = 7

# Languages below this share (percent) are merged into "Other"
MIN_SHARE = 2.0

# If the merged "Other" is smaller than this (percent) it would only be an
# invisible speck, so it is not drawn; the legend mentions it in a footnote.
MIN_OTHER_SHARE = 1.0

# Subtract generated platform code in Flutter projects (set EXCLUDE_GENERATED=0
# in the workflow to get GitHub's raw numbers back).
EXCLUDE_GENERATED = os.getenv("EXCLUDE_GENERATED", "1") != "0"

# A directory that contains pubspec.yaml is a Flutter/Dart project root.
# These folders, directly under that root, are created by `flutter create`.
FLUTTER_PLATFORM_DIRS = {"android", "ios", "linux", "macos", "windows", "web"}

# Cell fill opacity over the background. Cells AND legend swatches use the
# resulting blended color, so they always match.
CELL_OPACITY = 0.80

# Label fitting
LABEL_SIZES = (16, 14, 12, 11)
LABEL_PADDING = 5.0      # px of clear space between text and cell edge
CHAR_WIDTH = 0.62        # em per character, conservative for monospace fonts

# Colors that look too alike are told apart automatically
MIN_COLOR_DISTANCE = 80

BACKGROUND = "#0b0f16"
CARD_BORDER = "#1e2637"
TEXT_COLOR = "#e8ecff"
LEGEND_NAME_COLOR = "#c8d2e8"
MUTED_COLOR = "#7c86b8"   # 5.4:1 on BACKGROUND
INK_LIGHT = "#f4f7ff"
INK_DARK = "#0b0f16"

MONO = (
    "ui-monospace, SFMono-Regular, Menlo, Consolas, "
    "'Liberation Mono', monospace"
)

# GitHub (Linguist) language colors
COLORS = {
    "Java": "#b07219",
    "Dart": "#00B4AB",
    "JavaScript": "#f1e05a",
    "TypeScript": "#3178c6",
    "Python": "#3572a5",
    "HTML": "#e34c26",
    "CSS": "#563d7c",
    "C++": "#f34b7d",
    "C": "#555555",
    "Kotlin": "#A97BFF",
    "Swift": "#F05138",
    "Go": "#00ADD8",
    "Rust": "#dea584",
    "PHP": "#4F5D95",
    "Ruby": "#701516",
    "Shell": "#89e051",
    "Vue": "#41b883",
    "SCSS": "#c6538c",
    "Jupyter Notebook": "#DA5B0B",
    "PowerShell": "#012456",
    "Batchfile": "#C1F12E",
    "Dockerfile": "#384d54",
    "Makefile": "#427819",
    "CMake": "#DA3434",
    "Objective-C": "#438eff",
    "Objective-C++": "#6866fb",
    "Groovy": "#4298b8",
    "Other": "#6e7681",
}

FALLBACK_COLORS = [
    "#E69F00", "#56B4E9", "#009E73", "#CC79A7",
    "#F0E442", "#D55E00", "#0072B2",
]


# ============================================================
# GITHUB API
# ============================================================

session = requests.Session()

session.headers.update({
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
    "User-Agent": "Shivangi-Code-Territory",
})

token = os.getenv("GITHUB_TOKEN")

if token:
    session.headers.update({"Authorization": f"Bearer {token}"})


def github_get(url, params=None):

    response = session.get(url, params=params, timeout=30)

    if response.status_code == 403:
        if response.headers.get("X-RateLimit-Remaining") == "0":
            raise RuntimeError("GitHub API rate limit exceeded.")

    response.raise_for_status()

    return response.json()


def get_repositories():

    repositories = []
    page = 1

    while True:

        data = github_get(
            f"{API_URL}/users/{USERNAME}/repos",
            params={
                "per_page": 100,
                "page": page,
                "type": "owner",
                "sort": "updated",
            },
        )

        if not data:
            break

        repositories.extend(data)

        if len(data) < 100:
            break

        page += 1

    return repositories


# ============================================================
# GENERATED-FILE EXCLUSION (Flutter platform folders)
# ============================================================

# Which Linguist language(s) a file most likely counted toward, in priority
# order. ".h" is ambiguous, so it is taken from C++ first, then C, then
# Objective-C, never going below zero.
EXTENSION_LANGUAGES = {
    ".c": ["C"],
    ".h": ["C++", "C", "Objective-C"],
    ".hh": ["C++"],
    ".hpp": ["C++"],
    ".cc": ["C++"],
    ".cpp": ["C++"],
    ".cxx": ["C++"],
    ".cmake": ["CMake"],
    ".swift": ["Swift"],
    ".kt": ["Kotlin"],
    ".kts": ["Kotlin"],
    ".java": ["Java"],
    ".m": ["Objective-C"],
    ".mm": ["Objective-C++"],
    ".html": ["HTML"],
    ".htm": ["HTML"],
    ".css": ["CSS"],
    ".js": ["JavaScript"],
    ".sh": ["Shell"],
    ".bat": ["Batchfile"],
    ".ps1": ["PowerShell"],
    ".rb": ["Ruby"],
}

FILENAME_LANGUAGES = {
    "CMakeLists.txt": ["CMake"],
    "Podfile": ["Ruby"],
}


def generated_file_sizes(owner, name, branch):

    """
    Return [(path, size_in_bytes)] for files inside Flutter platform folders.
    Uses one Git Trees API call per repository.
    """

    tree = github_get(
        f"{API_URL}/repos/{owner}/{name}/git/trees/{branch}",
        params={"recursive": "1"},
    )

    if tree.get("truncated"):
        print(f"  note: file list of {name} was truncated by GitHub")

    blobs = [
        (item["path"], item.get("size", 0))
        for item in tree.get("tree", [])
        if item.get("type") == "blob"
    ]

    roots = {
        posixpath.dirname(path)
        for path, _ in blobs
        if posixpath.basename(path) == "pubspec.yaml"
    }

    if not roots:
        return []

    matches = []

    for path, size in blobs:

        parts = path.split("/")

        for root in roots:

            prefix = root.split("/") if root else []
            depth = len(prefix)

            if (
                parts[:depth] == prefix
                and len(parts) > depth + 1
                and parts[depth] in FLUTTER_PLATFORM_DIRS
            ):
                matches.append((path, size))
                break

    return matches


def remove_generated_bytes(languages, owner, name, branch):

    """
    Subtract generated platform files from one repository's language bytes.
    Returns the number of bytes removed.
    """

    removed = 0

    files = []

    for path, size in generated_file_sizes(owner, name, branch):

        base = posixpath.basename(path)

        candidates = FILENAME_LANGUAGES.get(base)

        if candidates is None:
            extension = posixpath.splitext(base)[1].lower()
            candidates = EXTENSION_LANGUAGES.get(extension, [])

        files.append((candidates, size))

    # Unambiguous files first (.cc, .swift, ...), ambiguous ones (.h) last, so
    # headers only take what is left over instead of eating .cc bytes.
    files.sort(key=lambda item: len(item[0]))

    for candidates, size in files:

        remaining = size

        for language in candidates:

            take = min(languages.get(language, 0), remaining)

            if take > 0:
                languages[language] -= take
                remaining -= take
                removed += take

            if remaining <= 0:
                break

    for language in [k for k, v in languages.items() if v <= 0]:
        del languages[language]

    return removed


# ============================================================
# COLLECT LANGUAGE STATISTICS
# ============================================================

def collect_languages():

    repositories = get_repositories()

    totals = {}
    included_repositories = 0
    excluded_bytes = 0

    for repo in repositories:

        # Forks mostly contain somebody else's code.
        if repo.get("fork") or repo.get("disabled"):
            continue

        owner = repo["owner"]["login"]
        name = repo["name"]

        print(f"Reading repository: {name}")

        try:

            data = dict(
                github_get(f"{API_URL}/repos/{owner}/{name}/languages")
            )

            if not data:
                continue

            if EXCLUDE_GENERATED:
                try:
                    removed = remove_generated_bytes(
                        data,
                        owner,
                        name,
                        repo.get("default_branch", "main"),
                    )
                except requests.RequestException as error:
                    removed = 0
                    print(f"  could not list files of {name}: {error}")

                if removed:
                    excluded_bytes += removed
                    print(f"  excluded {removed:,} bytes of generated code")

            if not data:
                continue

            included_repositories += 1

            for language, byte_count in data.items():
                totals[language] = totals.get(language, 0) + byte_count

        except requests.RequestException as error:

            print(f"Could not read {name}: {error}")

    if not totals:
        raise RuntimeError(
            "No language data was found. "
            "Check your username and repository visibility."
        )

    print(f"\nRepositories analyzed: {included_repositories}")

    if excluded_bytes:
        print(f"Generated bytes excluded: {excluded_bytes:,}")

    return totals, included_repositories, excluded_bytes


# ============================================================
# COLORS AND CONTRAST
# ============================================================

def hex_to_rgb(value):

    value = value.lstrip("#")

    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def rgb_to_hex(rgb):

    return "#{:02x}{:02x}{:02x}".format(*[int(round(v)) for v in rgb])


def blend(foreground, background, alpha):

    fg = hex_to_rgb(foreground)
    bg = hex_to_rgb(background)

    return rgb_to_hex(
        [alpha * f + (1 - alpha) * b for f, b in zip(fg, bg)]
    )


def relative_luminance(value):

    def channel(v):
        v /= 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(v) for v in hex_to_rgb(value))

    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(a, b):

    la, lb = sorted(
        (relative_luminance(a), relative_luminance(b)),
        reverse=True,
    )

    return (la + 0.05) / (lb + 0.05)


def pick_ink(fill):

    """Light or dark text, whichever has the higher WCAG contrast."""

    if contrast_ratio(INK_LIGHT, fill) >= contrast_ratio(INK_DARK, fill):
        return INK_LIGHT

    return INK_DARK


def color_distance(a, b):

    """'Redmean' perceptual distance between two hex colors."""

    r1, g1, b1 = hex_to_rgb(a)
    r2, g2, b2 = hex_to_rgb(b)

    rm = (r1 + r2) / 2.0

    return math.sqrt(
        (2 + rm / 256.0) * (r1 - r2) ** 2
        + 4 * (g1 - g2) ** 2
        + (2 + (255 - rm) / 256.0) * (b1 - b2) ** 2
    )


def assign_colors(languages):

    """
    Use GitHub's color for each language, but when two colors are too similar
    (or a language has none) the SMALLER language gets a distinct fallback.
    """

    taken = [COLORS["Other"]]
    spare = list(FALLBACK_COLORS)

    for language in languages:

        if language["name"] == "Other":
            language["color"] = COLORS["Other"]
            continue

        color = COLORS.get(language["name"])

        def clashes(candidate):
            return any(
                color_distance(candidate, other) < MIN_COLOR_DISTANCE
                for other in taken
            )

        if color is None or clashes(color):

            for candidate in spare:

                if not clashes(candidate):
                    color = candidate
                    spare.remove(candidate)
                    break

        language["color"] = color or "#7e7eff"
        taken.append(language["color"])


# ============================================================
# PREPARE LANGUAGE DATA
# ============================================================

def prepare_languages(raw_data):

    total_bytes = sum(raw_data.values())

    if total_bytes <= 0:
        raise RuntimeError("Total language bytes are zero.")

    ordered = sorted(
        raw_data.items(),
        key=lambda item: item[1],
        reverse=True,
    )

    kept = []
    other_bytes = 0
    other_count = 0

    for index, (name, amount) in enumerate(ordered):

        share = amount / total_bytes * 100

        if index < MAX_LANGUAGES and share >= MIN_SHARE:
            kept.append({"name": name, "bytes": amount})
        else:
            other_bytes += amount
            other_count += 1

    other_share = other_bytes / total_bytes * 100

    hidden = None

    if other_share >= MIN_OTHER_SHARE:
        kept.append({
            "name": "Other",
            "bytes": other_bytes,
            "merged": other_count,
        })
    elif other_count:
        hidden = {"count": other_count, "percentage": other_share}

    shown_total = sum(item["bytes"] for item in kept)

    for item in kept:
        # Labels use the true share of everything; geometry uses the share of
        # what is drawn (identical unless something tiny was left off).
        item["percentage"] = item["bytes"] / total_bytes * 100
        item["area_share"] = item["bytes"] / shown_total * 100

    assign_colors(kept)

    return kept, hidden


# ============================================================
# POLYGON GEOMETRY
# ============================================================

def polygon_area(polygon):

    if len(polygon) < 3:
        return 0.0

    x = polygon[:, 0]
    y = polygon[:, 1]

    return abs(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y)) / 2.0


def polygon_centroid(polygon):

    if len(polygon) < 3:
        return np.array([0.5, 0.5])

    x = polygon[:, 0]
    y = polygon[:, 1]

    cross = x * np.roll(y, -1) - np.roll(x, -1) * y

    signed_area = np.sum(cross) / 2.0

    if abs(signed_area) < 1e-12:
        return np.mean(polygon, axis=0)

    cx = np.sum((x + np.roll(x, -1)) * cross) / (6.0 * signed_area)
    cy = np.sum((y + np.roll(y, -1)) * cross) / (6.0 * signed_area)

    return np.array([cx, cy])


def clip_polygon(polygon, normal, limit):

    """
    Sutherland-Hodgman clipping.

    Keeps the part of the polygon satisfying dot(normal, point) <= limit.
    """

    if len(polygon) == 0:
        return np.empty((0, 2))

    output = []

    previous = polygon[-1]
    previous_value = np.dot(normal, previous) - limit
    previous_inside = previous_value <= 1e-10

    for current in polygon:

        current_value = np.dot(normal, current) - limit
        current_inside = current_value <= 1e-10

        if current_inside != previous_inside:

            denominator = previous_value - current_value

            if abs(denominator) > 1e-14:
                t = previous_value / denominator
                output.append(previous + t * (current - previous))

        if current_inside:
            output.append(current)

        previous = current
        previous_value = current_value
        previous_inside = current_inside

    if len(output) < 3:
        return np.empty((0, 2))

    return np.array(output, dtype=float)


# ============================================================
# TREEMAP-GUIDED SITE POSITIONS
# ============================================================

def squarify(areas, x, y, w, h):

    """
    Classic squarified treemap. `areas` must be sorted in descending order and
    sum to w * h. Returns one (x, y, w, h) rectangle per area.
    """

    rects = [None] * len(areas)

    i = 0

    while i < len(areas):

        side = min(w, h)

        def worst(indices, total):
            return max(
                max(
                    side * side * areas[k] / (total * total),
                    (total * total) / (side * side * areas[k]),
                )
                for k in indices
            )

        row = [i]
        total = areas[i]
        j = i + 1

        while j < len(areas):

            new_total = total + areas[j]

            if worst(row + [j], new_total) <= worst(row, total):
                row.append(j)
                total = new_total
                j += 1
            else:
                break

        if w >= h:
            # column on the left
            column_width = total / h
            yy = y

            for k in row:
                height = areas[k] / column_width
                rects[k] = (x, yy, column_width, height)
                yy += height

            x += column_width
            w -= column_width

        else:
            # row at the top
            row_height = total / w
            xx = x

            for k in row:
                width = areas[k] / row_height
                rects[k] = (xx, y, width, row_height)
                xx += width

            y += row_height
            h -= row_height

        i = j

    return rects


def create_sites(languages):

    """
    One site per language, near the middle of its squarified-treemap rectangle
    plus a small deterministic wobble so the borders slant naturally.
    Sites live in map units: x in [0, MAP_ASPECT], y in [0, 1].
    """

    count = len(languages)

    if count == 1:
        return np.array([[MAP_ASPECT / 2.0, 0.5]])

    total_area = MAP_ASPECT * 1.0

    areas = [
        item["area_share"] / 100.0 * total_area
        for item in languages
    ]

    order = sorted(range(count), key=lambda k: areas[k], reverse=True)

    rects_sorted = squarify(
        [areas[k] for k in order],
        0.0,
        0.0,
        MAP_ASPECT,
        1.0,
    )

    rects = [None] * count

    for position, k in enumerate(order):
        rects[k] = rects_sorted[position]

    rng = random.Random(42)

    sites = []

    for rx, ry, rw, rh in rects:

        sites.append([
            rx + rw / 2.0 + rng.uniform(-0.14, 0.14) * rw,
            ry + rh / 2.0 + rng.uniform(-0.14, 0.14) * rh,
        ])

    return np.array(sites)


# ============================================================
# POWER DIAGRAM
# ============================================================

def create_power_cells(sites, weights):

    """
    Weighted Voronoi (power) cells:

        power_i(x) = |x - site_i|^2 - weight_i
    """

    count = len(sites)

    boundary = np.array([
        [0.0, 0.0],
        [MAP_ASPECT, 0.0],
        [MAP_ASPECT, 1.0],
        [0.0, 1.0],
    ])

    cells = []

    for i in range(count):

        polygon = boundary.copy()

        pi = sites[i]

        for j in range(count):

            if i == j:
                continue

            pj = sites[j]

            normal = 2.0 * (pj - pi)

            limit = (
                np.dot(pj, pj)
                - np.dot(pi, pi)
                + weights[i]
                - weights[j]
            )

            polygon = clip_polygon(polygon, normal, limit)

            if len(polygon) == 0:
                break

        cells.append(polygon)

    return cells


def optimize_power_weights(languages):

    count = len(languages)

    if count == 1:
        sites = create_sites(languages)
        cell = np.array(
            [[0, 0], [MAP_ASPECT, 0], [MAP_ASPECT, 1], [0, 1]],
            dtype=float,
        )
        return sites, np.array([0.0]), [cell]

    sites = create_sites(languages)

    whole = MAP_ASPECT * 1.0

    target_areas = np.array([
        item["area_share"] / 100.0 * whole
        for item in languages
    ])

    # The last weight is fixed at zero to remove the arbitrary common offset.
    def build_weights(values):
        return np.append(values, 0.0)

    def residual(values):

        cells = create_power_cells(sites, build_weights(values))

        areas = np.array([polygon_area(cell) for cell in cells])

        return (areas[:-1] - target_areas[:-1]) / whole

    print("\nOptimizing territory areas...")

    values = np.zeros(count - 1)

    # Two passes: the second polishes the first.
    for _ in range(2):

        result = least_squares(
            residual,
            x0=values,
            bounds=(-10.0, 10.0),
            max_nfev=600,
            ftol=1e-13,
            xtol=1e-13,
            gtol=1e-13,
            diff_step=1e-5,
        )

        values = result.x

    weights = build_weights(values)

    cells = create_power_cells(sites, weights)

    actual_areas = np.array([polygon_area(cell) for cell in cells])

    print("\nTerritory verification:")

    for language, area in zip(languages, actual_areas):

        print(
            f"{language['name']}: "
            f"target={language['area_share']:.2f}% "
            f"actual={area / whole * 100:.2f}%"
        )

    max_error = np.max(np.abs(actual_areas - target_areas)) / whole

    print(
        f"\nMaximum area error: {max_error * 100:.3f} percentage points"
    )

    if max_error > 0.002:
        print(
            "WARNING: some territory areas differ from their "
            "targets by more than 0.2 percentage points."
        )

    return sites, weights, cells


# ============================================================
# LABEL FITTING
# ============================================================

def fit_label(polygon_px, name, percent_text):

    """
    Find the largest label (and the best of two layouts) that fits inside a
    convex cell, as close to the cell's centroid as possible.

    Returns None when nothing fits; the legend still lists that language.
    """

    poly = np.asarray(polygon_px, dtype=float)

    if len(poly) < 3:
        return None

    signed = 0.5 * np.sum(
        poly[:, 0] * np.roll(poly[:, 1], -1)
        - np.roll(poly[:, 0], -1) * poly[:, 1]
    )

    if signed < 0:
        poly = poly[::-1]

    start = poly
    edge = np.roll(poly, -1, axis=0) - poly
    length = np.hypot(edge[:, 0], edge[:, 1])

    keep = length > 1e-9

    start, edge, length = start[keep], edge[keep], length[keep]

    centroid = polygon_centroid(poly)

    min_x, min_y = poly.min(axis=0)
    max_x, max_y = poly.max(axis=0)

    gx, gy = np.meshgrid(
        np.arange(min_x, max_x, 3.0),
        np.arange(min_y, max_y, 3.0),
    )

    gx = gx.ravel()
    gy = gy.ravel()

    def clear(px, py):

        ok = np.ones(px.shape, dtype=bool)

        for (ax, ay), (ex, ey), ln in zip(start, edge, length):
            ok &= (ex * (py - ay) - ey * (px - ax)) / ln >= LABEL_PADDING

        return ok

    for size in LABEL_SIZES:

        char = CHAR_WIDTH * size

        options = (
            (
                "stack",
                max(len(name) * char, len(percent_text) * char * 0.85),
                2.28 * size,
            ),
            (
                "line",
                (len(name) + 1 + len(percent_text)) * char,
                1.0 * size,
            ),
        )

        for layout, width, height in options:

            hw = width / 2.0
            hh = height / 2.0

            ok = (
                clear(gx - hw, gy - hh)
                & clear(gx + hw, gy - hh)
                & clear(gx - hw, gy + hh)
                & clear(gx + hw, gy + hh)
            )

            if ok.any():

                distance = (
                    (gx[ok] - centroid[0]) ** 2
                    + (gy[ok] - centroid[1]) ** 2
                )

                k = int(np.argmin(distance))

                return {
                    "layout": layout,
                    "size": size,
                    "x": float(gx[ok][k]),
                    "y": float(gy[ok][k]),
                }

    return None


# ============================================================
# SVG HELPERS
# ============================================================

def svg_point(point):

    # map units -> SVG pixels (1 map unit of height = MAP_HEIGHT px)
    x = MAP_LEFT + point[0] * MAP_HEIGHT
    y = MAP_TOP + point[1] * MAP_HEIGHT

    return x, y


def polygon_to_path(points):

    if len(points) == 0:
        return ""

    path = f"M {points[0][0]:.2f} {points[0][1]:.2f}"

    for x, y in points[1:]:
        path += f" L {x:.2f} {y:.2f}"

    return path + " Z"


def display_color(language):

    """
    The color used for BOTH the cell and its legend swatch. Starts from
    CELL_OPACITY and sinks a little further into the background for mid-tone
    colors until label text reaches 4.5:1 contrast.
    """

    alpha = CELL_OPACITY
    fill = blend(language["color"], BACKGROUND, alpha)

    while alpha > 0.4 and max(
        contrast_ratio(INK_LIGHT, fill),
        contrast_ratio(INK_DARK, fill),
    ) < 4.5:
        alpha -= 0.03
        fill = blend(language["color"], BACKGROUND, alpha)

    return fill


def label_markup(language, fit, ink):

    name = html.escape(language["name"])
    percent = f"{language['percentage']:.1f}%"

    size = fit["size"]
    x = fit["x"]
    y = fit["y"]

    if fit["layout"] == "stack":

        first = y - 0.36 * size
        second = first + 1.25 * size

        return f'''
<text x="{x:.2f}" y="{first:.2f}" text-anchor="middle"
font-family="{MONO}" font-size="{size}" font-weight="700"
fill="{ink}">{name}</text>
<text x="{x:.2f}" y="{second:.2f}" text-anchor="middle"
font-family="{MONO}" font-size="{size * 0.85:.1f}"
fill="{ink}" fill-opacity="0.85">{percent}</text>
'''

    baseline = y + 0.28 * size

    return f'''
<text x="{x:.2f}" y="{baseline:.2f}" text-anchor="middle"
font-family="{MONO}" font-size="{size}" font-weight="700"
fill="{ink}">{name} <tspan font-weight="400"
fill-opacity="0.85">{percent}</tspan></text>
'''


# ============================================================
# GENERATE SVG
# ============================================================

def generate_svg(
    languages,
    cells,
    repository_count,
    excluded_bytes,
    hidden=None,
):

    now = datetime.now(timezone.utc).strftime("%d %b %Y")

    summary = ", ".join(
        f"{item['name']} {item['percentage']:.1f}%" for item in languages
    )

    if hidden:
        summary += (
            f", plus {hidden['count']} smaller "
            f"{'language' if hidden['count'] == 1 else 'languages'} "
            f"({hidden['percentage']:.1f}%)"
        )

    parts = []

    def add(value):
        parts.append(value)

    add(f'''<svg xmlns="http://www.w3.org/2000/svg"
width="{SVG_WIDTH}" height="{SVG_HEIGHT}"
viewBox="0 0 {SVG_WIDTH} {SVG_HEIGHT}"
role="img"
aria-label="Programming language territory for {html.escape(USERNAME)}: {html.escape(summary)}">

<title>Code Territory - {html.escape(USERNAME)}</title>

<desc>
A weighted Voronoi (power) diagram. Each language territory has an area
proportional to its share of code, measured in bytes, across the analyzed
GitHub repositories. {html.escape(summary)}.
</desc>

<defs>
<clipPath id="map-clip">
<rect x="{MAP_LEFT}" y="{MAP_TOP}" width="{MAP_WIDTH}"
height="{MAP_HEIGHT}" rx="8"/>
</clipPath>
</defs>

<rect x="0.5" y="0.5" width="{SVG_WIDTH - 1}" height="{SVG_HEIGHT - 1}"
rx="14" fill="{BACKGROUND}" stroke="{CARD_BORDER}"/>

<text x="{MAP_LEFT}" y="44" font-family="{MONO}" font-size="12"
fill="{MUTED_COLOR}" letter-spacing="3">WHAT {html.escape(USERNAME.upper())} ACTUALLY WRITES</text>

<g clip-path="url(#map-clip)">
''')

    labels = []

    for language, cell in zip(languages, cells):

        if len(cell) < 3:
            continue

        points = [svg_point(point) for point in cell]

        name = html.escape(language["name"])

        add(f'''
<path d="{polygon_to_path(points)}"
fill="{display_color(language)}"
stroke="{BACKGROUND}" stroke-width="2" stroke-linejoin="round">
<title>{name}: {language['percentage']:.1f}% ({language['bytes']:,} bytes)</title>
</path>
''')

        fit = fit_label(
            points,
            language["name"],
            f"{language['percentage']:.1f}%",
        )

        if fit:
            labels.append(
                label_markup(
                    language,
                    fit,
                    pick_ink(display_color(language)),
                )
            )

    for label in labels:
        add(label)

    add("</g>")

    # ========================================================
    # LEGEND
    # ========================================================

    add(f'''
<text x="{LEGEND_LEFT}" y="{MAP_TOP + 8}" font-family="{MONO}"
font-size="12" fill="{MUTED_COLOR}" letter-spacing="3">BY AREA</text>

<line x1="{LEGEND_LEFT}" y1="{MAP_TOP + 22}"
x2="{LEGEND_RIGHT}" y2="{MAP_TOP + 22}" stroke="{CARD_BORDER}"/>
''')

    legend_y = MAP_TOP + 52

    for language in languages:

        name = html.escape(language["name"])

        if language.get("merged", 0) > 1:
            name += f' ({language["merged"]} langs)'

        add(f'''
<rect x="{LEGEND_LEFT}" y="{legend_y - 12}" width="14" height="14"
rx="3" fill="{display_color(language)}"/>

<text x="{LEGEND_LEFT + 26}" y="{legend_y}" font-family="{MONO}"
font-size="14" fill="{LEGEND_NAME_COLOR}">{name}</text>

<text x="{LEGEND_RIGHT}" y="{legend_y}" text-anchor="end"
font-family="{MONO}" font-size="14"
fill="{MUTED_COLOR}">{language['percentage']:.1f}%</text>
''')

        legend_y += 32

    if hidden:

        noun = "language" if hidden["count"] == 1 else "languages"

        add(f'''
<text x="{LEGEND_LEFT}" y="{legend_y + 4}" font-family="{MONO}"
font-size="12" fill="{MUTED_COLOR}">+{hidden["count"]} more {noun} ({hidden["percentage"]:.1f}%)</text>
''')

    # ========================================================
    # FOOTER
    # ========================================================

    footer_y = MAP_TOP + MAP_HEIGHT + 26

    note = "POWER DIAGRAM · AREA = SHARE OF BYTES"

    if excluded_bytes:
        note += " · GENERATED FILES EXCLUDED"

    add(f'''
<line x1="{MAP_LEFT}" y1="{footer_y - 18}"
x2="{LEGEND_RIGHT}" y2="{footer_y - 18}" stroke="{CARD_BORDER}"/>

<text x="{MAP_LEFT}" y="{footer_y + 4}" font-family="{MONO}"
font-size="11" fill="{MUTED_COLOR}" letter-spacing="2">{note}</text>

<text x="{LEGEND_RIGHT}" y="{footer_y + 4}" text-anchor="end"
font-family="{MONO}" font-size="11" fill="{MUTED_COLOR}"
letter-spacing="2">{repository_count} REPOSITORIES · {html.escape(now.upper())}</text>

</svg>
''')

    return "\n".join(parts)


# ============================================================
# MAIN
# ============================================================

def main():

    print("=" * 55)
    print("DYNAMIC GITHUB VORONOI TERRITORY")
    print("=" * 55)

    print(f"\nFetching repositories for @{USERNAME}")

    raw_data, repository_count, excluded_bytes = collect_languages()

    print("\nLanguage statistics:")

    for name, amount in sorted(
        raw_data.items(), key=lambda item: item[1], reverse=True
    ):
        print(f"{name}: {amount:,} bytes")

    languages, hidden = prepare_languages(raw_data)

    print("\nLanguage percentages:")

    for language in languages:
        print(f"{language['name']}: {language['percentage']:.2f}%")

    if hidden:
        print(
            f"Not drawn: {hidden['count']} smaller language(s), "
            f"{hidden['percentage']:.2f}%"
        )

    sites, weights, cells = optimize_power_weights(languages)

    svg = generate_svg(
        languages,
        cells,
        repository_count,
        excluded_bytes,
        hidden,
    )

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)

    OUTPUT_FILE.write_text(svg, encoding="utf-8")

    print("\n" + "=" * 55)
    print("SUCCESS: VORONOI SVG GENERATED")
    print("=" * 55)

    print(f"Output: {OUTPUT_FILE}")
    print(f"Languages: {len(languages)}")
    print(f"Repositories: {repository_count}")


if __name__ == "__main__":
    main()
