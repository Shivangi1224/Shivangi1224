#!/usr/bin/env python3
"""
Dynamic GitHub "Code Territory" generator.

Builds assets/voronoi-territory.svg: an irregular territory map in which every
language owns a region whose AREA equals its share of your code.
"""

import html
import math
import os
import posixpath
import random
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import requests
from scipy.optimize import least_squares, minimize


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

# Map box inside the SVG
MAP_LEFT = 32
MAP_TOP = 72
MAP_WIDTH = 612
MAP_HEIGHT = 320
MAP_ASPECT = MAP_WIDTH / MAP_HEIGHT  # the diagram is solved in "map units"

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

# Palette. Every tile uses the SAME lightness and chroma (OKLCH) and only the
# hue changes, so the map looks calm and white labels read on every tile.
# Each language keeps the hue of its GitHub color; if two hues are closer than
# MIN_HUE_GAP degrees, the smaller language moves to the biggest free gap.
TILE_LIGHTNESS = 0.52
TILE_CHROMA = 0.13
MIN_HUE_GAP = 38

# Tiles are separated by an even gutter and have rounded corners (px)
GUTTER = 5.0
CORNER_RADIUS = 12.0

# How big each language is drawn compared with its real share of bytes.
#   1.0 = true proportions (area = share of bytes)
#   0.5 = square-root scale: the biggest languages shrink, small ones grow, so
#         every language is easy to see. The % numbers always stay the real
#         shares, and the footer says the areas are scaled.
# Anything between 0.2 and 1.0 works; smaller = more levelling.
AREA_POWER = min(max(float(os.getenv("AREA_POWER", "0.5")), 0.2), 1.0)

# "territory" = irregular weighted-Voronoi map (default). The generator tries
# many arrangements and keeps the prettiest one: compact tiles, no thin wedges,
# small languages spread along the borders, labels that fit.
# "blocks" = plain treemap rectangles with the same styling.
LAYOUT = os.getenv("LAYOUT", "territory")

# Which of the best maps to draw: 0 = top score, 1 = second ... up to 5.
# They are all good-looking but different (which language sits where). Try 1-5
# if you would like another arrangement. The choice only depends on the ROUNDED
# language shares, so the map does not jump around from one day to the next.
LAYOUT_VARIANT = int(os.getenv("LAYOUT_VARIANT", "0"))

# Scoring knobs for the search (lower penalty = prettier map)
SPREAD_PX = 200.0        # small regions closer than this (px) get penalized
SPREAD_WEIGHT = 2.5
STRIPE_PENALTY = 3.0     # a big tile that runs top-to-bottom like a stripe
MIN_TILE_RADIUS = 30.0   # px; penalizes tiles whose biggest inner circle is smaller

# How many random arrangements to try, and the most time to spend on them.
SEARCH_CANDIDATES = int(os.getenv("SEARCH_CANDIDATES", "420"))
SEARCH_SECONDS = float(os.getenv("SEARCH_SECONDS", "90"))

# How far the seed points wobble away from the treemap centers when the search
# has to fall back to a treemap-seeded layout.
SEED_WOBBLE = 0.05

# Label fitting. Label size depends on the tile's share, so tiles of the same
# importance always get the same style.
LABEL_PADDING = 6.0      # px of clear space between text and tile edge
CHAR_WIDTH = 0.62        # em per character, conservative for monospace fonts

# Short names, used only when the full name does not fit in a small tile
SHORT_NAMES = {
    "JavaScript": "JS",
    "TypeScript": "TS",
    "Objective-C": "ObjC",
    "Objective-C++": "ObjC++",
    "Jupyter Notebook": "Jupyter",
    "Dockerfile": "Docker",
    "PowerShell": "PwSh",
}

# Repositories to leave out, e.g. EXCLUDE_REPOS="Shivangi1224,old-project"
EXCLUDED_REPOS = {
    name.strip().lower()
    for name in os.getenv("EXCLUDE_REPOS", "").split(",")
    if name.strip()
}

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

        if repo["name"].lower() in EXCLUDED_REPOS:
            print(f"Skipping repository: {repo['name']} (EXCLUDE_REPOS)")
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


def srgb_to_linear(value):

    return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4


def linear_to_srgb(value):

    value = min(1.0, max(0.0, value))

    return 12.92 * value if value <= 0.0031308 else 1.055 * value ** (1 / 2.4) - 0.055


def hex_to_oklch(value):

    """Hex color -> (lightness, chroma, hue in degrees) in OKLCH."""

    r, g, b = (srgb_to_linear(c / 255.0) for c in hex_to_rgb(value))

    l = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b
    m = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b
    s = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b

    l, m, s = (math.copysign(abs(x) ** (1 / 3), x) for x in (l, m, s))

    lightness = 0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s
    a = 1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s
    b2 = 0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s

    return lightness, math.hypot(a, b2), math.degrees(math.atan2(b2, a)) % 360


def oklch_to_linear_rgb(lightness, chroma, hue):

    a = chroma * math.cos(math.radians(hue))
    b = chroma * math.sin(math.radians(hue))

    l = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s = (lightness - 0.0894841775 * a - 1.2914855480 * b) ** 3

    return (
        4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
        -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
        -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s,
    )


def oklch_to_hex(lightness, chroma, hue):

    """OKLCH -> hex. Chroma is reduced until the color fits inside sRGB."""

    def in_gamut(c):
        return all(-1e-4 <= v <= 1 + 1e-4 for v in oklch_to_linear_rgb(lightness, c, hue))

    if not in_gamut(chroma):

        low, high = 0.0, chroma

        for _ in range(24):
            middle = (low + high) / 2.0
            if in_gamut(middle):
                low = middle
            else:
                high = middle

        chroma = low

    return rgb_to_hex([
        255 * linear_to_srgb(v)
        for v in oklch_to_linear_rgb(lightness, chroma, hue)
    ])


def hue_distance(a, b):

    difference = abs(a - b) % 360

    return min(difference, 360 - difference)


def biggest_free_hue(used):

    """Middle of the widest empty stretch of the color wheel."""

    if not used:
        return 200.0

    hues = sorted(h % 360 for h in used)

    best_gap = -1.0
    best_hue = 0.0

    for index, hue in enumerate(hues):

        following = hues[(index + 1) % len(hues)]

        gap = (following - hue) % 360 or 360.0

        if gap > best_gap:
            best_gap = gap
            best_hue = (hue + gap / 2.0) % 360

    return best_hue


def assign_colors(languages):

    """
    Every tile gets the same lightness and chroma; only the hue differs.
    A language keeps the hue of its GitHub color unless that hue is already
    taken by a bigger language, in which case it moves to the widest free gap.
    Greys (C, "Other") stay neutral.
    """

    used = []
    pending = []

    # Pass 1: keep the official hue unless a bigger language already has it.
    for language in languages:

        name = language["name"]

        official = COLORS.get(name)

        language["hue"] = None
        language["neutral"] = False

        if name == "Other":
            language["neutral"] = True
            continue

        hue = None

        if official:

            _, official_chroma, official_hue = hex_to_oklch(official)

            if official_chroma < 0.04:
                language["neutral"] = True
                continue

            hue = official_hue

        if hue is not None and all(
            hue_distance(hue, other) >= MIN_HUE_GAP for other in used
        ):
            language["hue"] = hue
            used.append(hue)

        else:
            pending.append(language)

    # Pass 2: the rest take the widest gaps left on the color wheel, so they
    # never steal the natural hue of another language.
    for language in pending:

        language["hue"] = biggest_free_hue(used)
        used.append(language["hue"])

    for language in languages:

        language["color"] = oklch_to_hex(
            TILE_LIGHTNESS,
            0.0 if language["neutral"] else TILE_CHROMA,
            language["hue"] or 0.0,
        )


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

    drawn_total = sum(item["bytes"] ** AREA_POWER for item in kept)

    for item in kept:
        # Labels use the true share of everything; geometry uses the share of
        # what is drawn (identical to the true share when AREA_POWER is 1 and
        # nothing tiny was left off).
        item["percentage"] = item["bytes"] / total_bytes * 100
        item["area_share"] = item["bytes"] ** AREA_POWER / drawn_total * 100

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


def treemap_rects(languages, shares=None):

    """Squarified treemap rectangles (x, y, w, h) in map units, one per language."""

    if shares is None:
        shares = [item["area_share"] for item in languages]

    count = len(languages)

    if count == 1:
        return [(0.0, 0.0, MAP_ASPECT, 1.0)]

    total_area = MAP_ASPECT * 1.0

    areas = [share / 100.0 * total_area for share in shares]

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

    rects = treemap_rects(languages)

    rng = random.Random(42)

    sites = []

    for rx, ry, rw, rh in rects:

        sites.append([
            rx + rw / 2.0 + rng.uniform(-SEED_WOBBLE, SEED_WOBBLE) * rw,
            ry + rh / 2.0 + rng.uniform(-SEED_WOBBLE, SEED_WOBBLE) * rh,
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


def _polygon_square_distance(cell, site):

    """Integral of |x - site|^2 over a convex polygon (triangle fan)."""

    total = 0.0

    for k in range(1, len(cell) - 1):

        p0, p1, p2 = cell[0], cell[k], cell[k + 1]

        area = 0.5 * abs(
            (p1[0] - p0[0]) * (p2[1] - p0[1])
            - (p2[0] - p0[0]) * (p1[1] - p0[1])
        )

        centroid = (p0 + p1 + p2) / 3.0

        sides = (
            np.sum((p0 - p1) ** 2)
            + np.sum((p1 - p2) ** 2)
            + np.sum((p2 - p0) ** 2)
        )

        total += area * (np.sum((centroid - site) ** 2) + sides / 36.0)

    return total


def _solve_dual(sites, target_areas, x0, max_iterations=400):

    """
    Maximise the concave "Kantorovich" function whose gradient is
    (target area - cell area). Unlike fitting the areas directly, an empty
    tile still has a gradient here (it is pushed to grow), so the solver
    cannot get stuck with a vanished tile. Returns weights (last one zero).
    """

    count = len(sites)

    x0 = np.asarray(x0, dtype=float)

    def negative_dual(values):

        weights = np.append(values, 0.0)

        cells = create_power_cells(sites, weights)

        areas = np.zeros(count)

        value = 0.0

        for i, cell in enumerate(cells):

            if len(cell) < 3:
                continue

            areas[i] = polygon_area(cell)

            value += _polygon_square_distance(cell, sites[i])
            value -= weights[i] * areas[i]

        value += float(np.dot(target_areas, weights))

        # we minimise the negative of the dual
        return -value, (areas - target_areas)[:-1]

    result = minimize(
        negative_dual,
        x0[:-1] - x0[-1],
        jac=True,
        method="L-BFGS-B",
        bounds=[(-10.0, 10.0)] * (count - 1),
        options={"maxiter": max_iterations, "ftol": 1e-16, "gtol": 1e-11},
    )

    return np.append(result.x, 0.0)


def _solve_from(sites, target_areas, x0, tolerance, max_nfev):

    count = len(sites)

    whole = MAP_ASPECT * 1.0

    x0 = np.asarray(x0, dtype=float)

    # The last weight is fixed at zero to remove the arbitrary common offset.
    def residual(values):

        cells = create_power_cells(sites, np.append(values, 0.0))

        areas = np.array([
            polygon_area(cell) if len(cell) >= 3 else 0.0
            for cell in cells
        ])

        return (areas[:-1] - target_areas[:-1]) / whole

    result = least_squares(
        residual,
        x0=x0[:-1] - x0[-1],
        bounds=(-10.0, 10.0),
        max_nfev=max_nfev,
        ftol=tolerance,
        xtol=tolerance,
        gtol=tolerance,
        diff_step=1e-5,
    )

    weights = np.append(result.x, 0.0)

    cells = create_power_cells(sites, weights)

    areas = np.array([
        polygon_area(cell) if len(cell) >= 3 else 0.0
        for cell in cells
    ])

    return weights, cells, float(np.max(np.abs(areas - target_areas)) / whole)


def solve_power_weights(sites, target_areas, start=None, tolerance=1e-9,
                        max_nfev=80):

    """
    Find weights whose power cells have the requested areas.
    Returns (weights, cells, largest_error) with the error in map-area fractions.

    1. Fast path: least squares from the previous answer / from zero weights.
    2. If that got stuck (typically a tile that vanished and left the solver
       with nothing to push against), solve the concave dual problem, which
       cannot get stuck that way, and polish the result with least squares.
    The best result found is returned.
    """

    count = len(sites)

    target_areas = np.asarray(target_areas, dtype=float)

    starts = []

    if start is not None:
        starts.append(np.asarray(start, dtype=float))

    starts.append(np.zeros(count))

    best = None

    def consider(attempt):

        nonlocal best

        if best is None or attempt[2] < best[2]:
            best = attempt

        return best[2] < 1e-6

    for x0 in starts:

        try:
            if consider(_solve_from(sites, target_areas, x0, tolerance, max_nfev)):
                return best
        except Exception:
            pass

    # stuck: use the dual, then polish
    for x0 in starts + [target_areas / math.pi]:

        try:
            weights = _solve_dual(sites, target_areas, x0)

            if consider(_solve_from(sites, target_areas, weights, tolerance, max_nfev)):
                return best

        except Exception:
            pass

    if best is None:
        raise RuntimeError("the area solver failed for every starting point")

    return best


# ============================================================
# LAYOUT SEARCH - try many arrangements, keep the prettiest
# ============================================================

def inscribed_radius(polygon_px):

    """Radius of (roughly) the biggest circle that fits inside a convex polygon."""

    poly = np.asarray(polygon_px, dtype=float)

    centre = poly.mean(axis=0)

    edges = []

    for i in range(len(poly)):

        a = poly[i]
        b = poly[(i + 1) % len(poly)]

        edge = b - a
        length = math.hypot(edge[0], edge[1])

        if length < 1e-9:
            continue

        normal = np.array([-edge[1], edge[0]]) / length

        if np.dot(normal, centre - a) < 0:
            normal = -normal

        edges.append((a, normal))

    low = poly.min(axis=0)
    high = poly.max(axis=0)

    best = 0.0

    for x in np.linspace(low[0], high[0], 14):
        for y in np.linspace(low[1], high[1], 14):

            point = np.array([x, y])

            clearance = min(np.dot(n, point - a) for a, n in edges)

            best = max(best, clearance)

    return best


def on_box_edge(a, b, eps=1e-6):

    """True when the edge a-b lies on the border of the map box (map units)."""

    return (
        (abs(a[0]) < eps and abs(b[0]) < eps)
        or (abs(a[0] - MAP_ASPECT) < eps and abs(b[0] - MAP_ASPECT) < eps)
        or (abs(a[1]) < eps and abs(b[1]) < eps)
        or (abs(a[1] - 1.0) < eps and abs(b[1] - 1.0) < eps)
    )


def layout_penalty(languages, shares, cells):

    """
    How ugly an arrangement is (lower = prettier). It dislikes thin slivers,
    sharp wedges, tiny edges, cramped labels, borders that are all horizontal
    or vertical (boxy), full-height stripes, and small regions piled together.
    """

    penalty = 0.0

    axis_aligned = 0.0
    inner_length = 0.0

    small_centres = []

    for language, share, cell in zip(languages, shares, cells):

        if len(cell) < 3:
            return 1e9

        pixels = cell * MAP_HEIGHT

        area = polygon_area(pixels)

        count = len(pixels)

        perimeter = 0.0
        sharpest = 180.0
        shortest = 1e9

        for i in range(count):

            before = pixels[i - 1] - pixels[i]
            after = pixels[(i + 1) % count] - pixels[i]

            length_before = math.hypot(*before)
            length_after = math.hypot(*after)

            perimeter += length_after
            shortest = min(shortest, length_after)

            cosine = np.dot(before, after) / (length_before * length_after + 1e-12)

            sharpest = min(
                sharpest,
                math.degrees(math.acos(max(-1.0, min(1.0, cosine)))),
            )

        roundness = 4.0 * math.pi * area / perimeter ** 2

        fullness = inscribed_radius(pixels) / math.sqrt(area / math.pi)

        penalty += max(0.0, 0.62 - fullness) * 14.0

        if MIN_TILE_RADIUS > 0:
            penalty += max(
                0.0, MIN_TILE_RADIUS - inscribed_radius(pixels)
            ) / MIN_TILE_RADIUS * 6.0
        penalty += max(0.0, 0.66 - roundness) * 12.0
        penalty += max(0.0, 65.0 - sharpest) / 65.0 * 9.0
        penalty += max(0.0, 18.0 - shortest) / 18.0 * 3.0

        # full-height stripes look like stripes, not territories
        if share >= 20 and cell[:, 1].min() < 1e-6 and cell[:, 1].max() > 1 - 1e-6:
            penalty += STRIPE_PENALTY

        if share < 15:
            small_centres.append(cell.mean(axis=0) * MAP_HEIGHT)

        for i in range(len(cell)):

            a = cell[i]
            b = cell[(i + 1) % len(cell)]

            if on_box_edge(a, b):
                continue

            length = math.hypot(*(b - a))

            inner_length += length

            angle = abs(math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))) % 90

            if min(angle, 90 - angle) < 9:
                axis_aligned += length

    # boxy: most inner borders are exactly horizontal / vertical
    penalty += max(0.0, axis_aligned / max(inner_length, 1e-9) - 0.3) * 8.0

    # small regions should be spread out, not piled up in one corner
    for i in range(len(small_centres)):
        for j in range(i + 1, len(small_centres)):

            distance = math.hypot(*(small_centres[i] - small_centres[j]))

            penalty += max(0.0, SPREAD_PX - distance) / SPREAD_PX * SPREAD_WEIGHT

    # Label fitting is the slow part, so only arrangements whose shapes are
    # already good get checked for it.
    if penalty < 14.0:

        for language, share, cell in zip(languages, shares, cells):

            points = [svg_point(point) for point in cell]

            tile = inset_polygon(points, GUTTER)

            wanted = label_size_for(share)

            fit = fit_label(
                tile,
                language["name"],
                f"{language['percentage']:.1f}%",
                wanted,
            )

            if fit is None:
                penalty += 8.0     # a blank tile looks broken
            else:
                if fit["size"] < wanted:
                    penalty += 1.0
                if fit["text"] != language["name"]:
                    penalty += 0.7

    else:
        penalty += 4.0

    return penalty


def candidate_sites(languages, shares, how_many, rng):

    """Yield random arrangements of one site per language (map units)."""

    count = len(languages)

    rects = treemap_rects(languages, shares)

    big = [i for i, share in enumerate(shares) if share >= 20]

    for k in range(how_many):

        mode = k % 3

        if mode == 0:

            # near the treemap, but shaken up
            wobble = rng.uniform(0.1, 0.4)

            sites = np.array([
                [
                    x + w / 2 + rng.uniform(-wobble, wobble) * w,
                    y + h / 2 + rng.uniform(-wobble, wobble) * h,
                ]
                for x, y, w, h in rects
            ])

        elif mode == 1:

            sites = np.column_stack([
                rng.uniform(0.04, MAP_ASPECT - 0.04, count),
                rng.uniform(0.04, 0.96, count),
            ])

        else:

            # big languages anywhere, small ones near borders between big ones
            sites = np.column_stack([
                rng.uniform(0.2, MAP_ASPECT - 0.2, count),
                rng.uniform(0.1, 0.9, count),
            ])

            for i in range(count):

                if i not in big and len(big) >= 2:

                    first, second = rng.choice(big, 2, replace=False)

                    t = rng.uniform(0.3, 0.7)

                    sites[i] = (
                        sites[first] * t
                        + sites[second] * (1 - t)
                        + rng.normal(0, 0.18, 2)
                    )

            sites[:, 0] = np.clip(sites[:, 0], 0.03, MAP_ASPECT - 0.03)
            sites[:, 1] = np.clip(sites[:, 1], 0.03, 0.97)

        yield sites


VARIANT_POOL = 6   # how many different maps LAYOUT_VARIANT can choose from


def ranked_layouts(languages):

    """
    Returns a list of (penalty, sites), prettiest first, of distinct maps,
    judged on the ROUNDED shares so that small day-to-day changes never
    reshuffle the map. The list does not depend on LAYOUT_VARIANT.
    """

    count = len(languages)

    shares = np.array([item["area_share"] for item in languages], dtype=float)

    rounded = np.maximum(np.round(shares), 1.0)
    rounded = rounded / rounded.sum() * 100.0

    targets = rounded / 100.0 * MAP_ASPECT

    rng = np.random.default_rng(7)

    started = time.monotonic()

    found = []

    for sites in candidate_sites(languages, rounded, SEARCH_CANDIDATES, rng):

        if time.monotonic() - started > SEARCH_SECONDS:
            break

        try:
            weights, cells, error = solve_power_weights(sites, targets)
        except Exception:
            continue

        if error > 2e-3:
            continue

        found.append((layout_penalty(languages, rounded, cells), sites))

    if not found:
        return None

    found.sort(key=lambda item: item[0])

    def centres(sites):

        # Different sites can give the very same tiles, so maps are compared
        # by where their tiles actually are.
        try:
            weights, cells, error = solve_power_weights(sites, targets)
        except Exception:
            return None

        return np.array([polygon_centroid(cell) for cell in cells])

    def distinct(items, candidate):

        mine = centres(candidate[1])

        if mine is None:
            return False

        # a map counts as different when some tile has clearly moved
        return all(
            np.max(np.abs(mine - centres(other[1]))) > 0.05
            for other in items
        )

    # Polish the best few distinct arrangements: nudge one site at a time and
    # keep whatever looks better.
    keep = VARIANT_POOL

    starters = []

    for item in found:

        if distinct(starters, item):
            starters.append(item)

        if len(starters) >= keep:
            break

    polished = []

    for penalty, sites in starters:

        nudges = np.random.default_rng(3)

        for _ in range(50):

            if time.monotonic() - started > SEARCH_SECONDS * 1.5:
                break

            trial = sites.copy()

            i = int(nudges.integers(count))

            trial[i] += nudges.normal(0, 0.05, 2)
            trial[i, 0] = min(max(trial[i, 0], 0.02), MAP_ASPECT - 0.02)
            trial[i, 1] = min(max(trial[i, 1], 0.02), 0.98)

            try:
                weights, cells, error = solve_power_weights(trial, targets)
            except Exception:
                continue

            if error > 2e-3:
                continue

            value = layout_penalty(languages, rounded, cells)

            if value < penalty - 1e-6:
                sites, penalty = trial, value

        polished.append((penalty, sites))

    polished.sort(key=lambda item: item[0])

    # polishing can make two starters meet in the same place; keep one of them
    unique = []

    for item in polished:

        if distinct(unique, item):
            unique.append(item)

    return unique, len(found)


def blocks_layout(languages):

    """Plain treemap rectangles with exact areas (nothing can go wrong)."""

    rects = treemap_rects(languages)

    cells = [
        np.array([[x, y], [x + w, y], [x + w, y + h], [x, y + h]])
        for x, y, w, h in rects
    ]

    sites = np.array([[x + w / 2.0, y + h / 2.0] for x, y, w, h in rects])

    return sites, np.zeros(len(languages)), cells


def cells_are_sound(target_areas, cells, error):

    """Every tile exists, has a real shape, and has about the right area."""

    if error > 0.002:
        return False

    for target, cell in zip(target_areas, cells):

        if len(cell) < 3:
            return False

        if polygon_area(cell) < 0.5 * target:
            return False

    return True


def optimize_power_weights(languages):

    count = len(languages)

    if LAYOUT == "blocks":

        print("\nLayout: blocks (squarified treemap)")

        return blocks_layout(languages)

    if count == 1:
        sites = create_sites(languages)
        cell = np.array(
            [[0, 0], [MAP_ASPECT, 0], [MAP_ASPECT, 1], [0, 1]],
            dtype=float,
        )
        return sites, np.array([0.0]), [cell]

    whole = MAP_ASPECT * 1.0

    target_areas = np.array([
        item["area_share"] / 100.0 * whole
        for item in languages
    ])

    print("\nSearching for a good-looking territory map...")

    ranked = ranked_layouts(languages)

    arrangements = []

    if ranked is not None:

        polished, tried = ranked

        chosen = min(LAYOUT_VARIANT, len(polished) - 1)

        print(
            f"Layout search: {tried} arrangements tried, "
            f"using #{chosen} of {len(polished)} "
            f"(score {polished[chosen][0]:.2f}, lower is better; "
            f"best {polished[0][0]:.2f})"
        )

        # the chosen map first, then the others in case it does not solve
        order = [chosen] + [i for i in range(len(polished)) if i != chosen]

        arrangements = [(rank, polished[rank][1]) for rank in order]

    for rank, sites in arrangements:

        # Final, precise solve for the exact areas (two passes polish it).
        weights = None

        for _ in range(2):

            weights, cells, error = solve_power_weights(
                sites,
                target_areas,
                start=weights,
                tolerance=1e-13,
                max_nfev=600,
            )

        if cells_are_sound(target_areas, cells, error):

            print("\nTerritory verification:")

            for language, cell in zip(languages, cells):

                print(
                    f"{language['name']}: "
                    f"target={language['area_share']:.2f}% "
                    f"actual={polygon_area(cell) / whole * 100:.2f}%"
                )

            print(f"\nMaximum area error: {error * 100:.3f} percentage points")

            return sites, weights, cells

        print(
            f"WARNING: arrangement #{rank} did not solve cleanly "
            f"(area error {error * 100:.2f} points, or a tile vanished); "
            "trying the next one."
        )

    print(
        "WARNING: no territory arrangement solved cleanly; "
        "drawing the plain treemap instead so the card is never broken."
    )

    return blocks_layout(languages)


# ============================================================
# LABEL FITTING
# ============================================================

def label_size_for(share):

    """Bigger tiles get bigger labels; the same tier always looks the same."""

    if share >= 25:
        return 18

    if share >= 8:
        return 15

    return 13


def fit_label(polygon_px, name, percent_text, size):

    """
    Find a label that fits inside a convex tile, as close to the tile's centroid
    as possible. Order tried: full name over percent, full name on one line,
    then the same two with a short name (JS, TS ...). If nothing fits at this
    size, one smaller size is tried. Returns None when nothing fits; the legend
    still lists that language.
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

    names = [name]

    if name in SHORT_NAMES:
        names.append(SHORT_NAMES[name])

    for current_size in (size, size - 2):

        char = CHAR_WIDTH * current_size

        for text in names:

            options = (
                (
                    "stack",
                    max(len(text) * char, len(percent_text) * char * 0.85),
                    2.28 * current_size,
                ),
                (
                    "line",
                    (len(text) + 1 + len(percent_text)) * char,
                    1.0 * current_size,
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
                        "size": current_size,
                        "text": text,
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


def on_map_edge(a, b):

    """True when the edge a-b lies along the outer border of the map box."""

    left = MAP_LEFT
    right = MAP_LEFT + MAP_WIDTH
    top = MAP_TOP
    bottom = MAP_TOP + MAP_HEIGHT

    for coordinate, axis in ((left, 0), (right, 0), (top, 1), (bottom, 1)):
        if abs(a[axis] - coordinate) < 0.6 and abs(b[axis] - coordinate) < 0.6:
            return True

    return False


def inset_polygon(points, gutter):

    """
    Pull every inner edge of a convex tile back by gutter / 2, so neighbouring
    tiles end up `gutter` px apart. Edges on the map border stay where they are.
    """

    poly = np.array(points, dtype=float)

    signed = 0.5 * np.sum(
        poly[:, 0] * np.roll(poly[:, 1], -1)
        - np.roll(poly[:, 0], -1) * poly[:, 1]
    )

    if signed < 0:
        poly = poly[::-1]

    result = poly.copy()

    count = len(poly)

    for i in range(count):

        a = poly[i]
        b = poly[(i + 1) % count]

        if on_map_edge(a, b):
            continue

        edge = b - a
        length = math.hypot(edge[0], edge[1])

        if length < 1e-9:
            continue

        # inward normal (the tile lies to the left of each edge)
        inward = np.array([-edge[1], edge[0]]) / length

        result = clip_polygon(
            result,
            -inward,
            -(np.dot(inward, a) + gutter / 2.0),
        )

        if len(result) < 3:
            return poly

    return result


def rounded_path(points, radius):

    """Closed SVG path through a convex polygon with rounded corners."""

    points = [np.asarray(p, dtype=float) for p in points]

    count = len(points)

    path = ""

    for i in range(count):

        previous = points[i - 1]
        current = points[i]
        following = points[(i + 1) % count]

        to_previous = previous - current
        to_following = following - current

        length_previous = math.hypot(*to_previous)
        length_following = math.hypot(*to_following)

        if length_previous < 1e-9 or length_following < 1e-9:
            continue

        distance = min(radius, length_previous / 2.0, length_following / 2.0)

        start = current + to_previous / length_previous * distance
        end = current + to_following / length_following * distance

        path += (
            f"{'M' if not path else 'L'} {start[0]:.2f} {start[1]:.2f} "
            f"Q {current[0]:.2f} {current[1]:.2f} {end[0]:.2f} {end[1]:.2f} "
        )

    return path + "Z"


def display_color(language):

    """The tile color. The legend swatch uses exactly the same value."""

    return language["color"]


def label_markup(language, fit, ink):

    name = html.escape(fit["text"])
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

<rect x="0.5" y="0.5" width="{SVG_WIDTH - 1}" height="{SVG_HEIGHT - 1}"
rx="14" fill="{BACKGROUND}" stroke="{CARD_BORDER}"/>

<text x="{MAP_LEFT}" y="44" font-family="{MONO}" font-size="12"
fill="{MUTED_COLOR}" letter-spacing="3">WHAT {html.escape(USERNAME.upper())} ACTUALLY WRITES</text>

<g>
''')

    labels = []

    for language, cell in zip(languages, cells):

        if len(cell) < 3:
            continue

        outline = [svg_point(point) for point in cell]

        # even gutters between tiles, then rounded corners
        tile = inset_polygon(outline, GUTTER)

        name = html.escape(language["name"])

        add(f'''
<path d="{rounded_path(tile, CORNER_RADIUS)}"
fill="{display_color(language)}">
<title>{name}: {language['percentage']:.1f}% ({language['bytes']:,} bytes)</title>
</path>
''')

        fit = fit_label(
            tile,
            language["name"],
            f"{language['percentage']:.1f}%",
            label_size_for(language["area_share"]),
        )

        if fit:
            labels.append(label_markup(language, fit, INK_LIGHT))

    for label in labels:
        add(label)

    add("</g>")

    # ========================================================
    # LEGEND
    # ========================================================

    legend_title = "BY AREA" if AREA_POWER >= 0.999 else "SHARE OF CODE"

    add(f'''
<text x="{LEGEND_LEFT}" y="{MAP_TOP + 8}" font-family="{MONO}"
font-size="12" fill="{MUTED_COLOR}" letter-spacing="3">{legend_title}</text>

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

    kind = "TREEMAP" if LAYOUT == "blocks" else "TERRITORY MAP"

    if AREA_POWER >= 0.999:
        note = f"{kind} · AREA = SHARE OF BYTES"
    elif abs(AREA_POWER - 0.5) < 0.001:
        note = "AREA = SQRT(BYTES) · % = TRUE SHARE"
    else:
        note = f"AREA = BYTES^{AREA_POWER:g} · % = TRUE SHARE"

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
