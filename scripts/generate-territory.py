
import os
import math
import random
import html
from pathlib import Path
from datetime import datetime, timezone

import requests
import numpy as np
from scipy.optimize import least_squares


# ============================================================
# CONFIGURATION
# ============================================================

USERNAME = os.getenv("GITHUB_USERNAME", "Shivangi1224")

API_URL = "https://api.github.com"

OUTPUT_FILE = Path("assets/voronoi-territory.svg")

SVG_WIDTH = 1200
SVG_HEIGHT = 420

# Map boundaries inside the SVG
MAP_LEFT = 72
MAP_TOP = 96
MAP_WIDTH = 700
MAP_HEIGHT = 264

# Maximum number of displayed languages
MAX_LANGUAGES = 8

# GitHub language colors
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
    "Dart": "#00B4AB",
    "PowerShell": "#012456",
    "Batchfile": "#C1F12E",
    "Dockerfile": "#384d54",
    "Makefile": "#427819",
    "Other": "#7e7eff",
}

BACKGROUND = "#0b0f16"
TEXT_COLOR = "#e8ecff"
MUTED_COLOR = "#7c86b8"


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
    session.headers.update({
        "Authorization": f"Bearer {token}"
    })


def github_get(url, params=None):

    response = session.get(
        url,
        params=params,
        timeout=30
    )

    if response.status_code == 403:
        remaining = response.headers.get(
            "X-RateLimit-Remaining"
        )

        if remaining == "0":
            raise RuntimeError(
                "GitHub API rate limit exceeded."
            )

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
            }
        )

        if not data:
            break

        repositories.extend(data)

        if len(data) < 100:
            break

        page += 1

    return repositories


# ============================================================
# COLLECT LANGUAGE STATISTICS
# ============================================================

def collect_languages():

    repositories = get_repositories()

    totals = {}

    included_repositories = 0

    for repo in repositories:

        # Exclude forks because their code may belong
        # to another developer.

        if repo.get("fork"):
            continue

        if repo.get("disabled"):
            continue

        owner = repo["owner"]["login"]
        name = repo["name"]

        print(f"Reading repository: {name}")

        try:

            data = github_get(
                f"{API_URL}/repos/{owner}/{name}/languages"
            )

            if not data:
                continue

            included_repositories += 1

            for language, byte_count in data.items():

                totals[language] = (
                    totals.get(language, 0)
                    + byte_count
                )

        except requests.RequestException as error:

            print(
                f"Could not read {name}: {error}"
            )

    if not totals:
        raise RuntimeError(
            "No language data was found. "
            "Check your username and repository visibility."
        )

    print(
        f"\nRepositories analyzed: {included_repositories}"
    )

    return totals, included_repositories


# ============================================================
# PREPARE LANGUAGE DATA
# ============================================================

def prepare_languages(raw_data):

    total_bytes = sum(raw_data.values())

    if total_bytes <= 0:
        raise RuntimeError("Total language bytes are zero.")

    sorted_languages = sorted(
        raw_data.items(),
        key=lambda item: item[1],
        reverse=True
    )

    selected = sorted_languages[:MAX_LANGUAGES]

    remaining = sorted_languages[MAX_LANGUAGES:]

    if remaining:

        other_bytes = sum(
            amount for _, amount in remaining
        )

        selected.append(
            ("Other", other_bytes)
        )

    result = []

    for name, amount in selected:

        percentage = (
            amount / total_bytes
        ) * 100

        result.append({
            "name": name,
            "bytes": amount,
            "percentage": percentage,
            "color": COLORS.get(
                name,
                "#7e7eff"
            )
        })

    return result


# ============================================================
# POLYGON GEOMETRY
# ============================================================

def polygon_area(polygon):

    if len(polygon) < 3:
        return 0.0

    x = polygon[:, 0]
    y = polygon[:, 1]

    return abs(
        np.sum(
            x * np.roll(y, -1)
            - np.roll(x, -1) * y
        )
    ) / 2.0


def polygon_centroid(polygon):

    if len(polygon) < 3:
        return np.array([0.5, 0.5])

    x = polygon[:, 0]
    y = polygon[:, 1]

    cross = (
        x * np.roll(y, -1)
        - np.roll(x, -1) * y
    )

    signed_area = np.sum(cross) / 2.0

    if abs(signed_area) < 1e-12:
        return np.mean(polygon, axis=0)

    cx = np.sum(
        (x + np.roll(x, -1)) * cross
    ) / (6.0 * signed_area)

    cy = np.sum(
        (y + np.roll(y, -1)) * cross
    ) / (6.0 * signed_area)

    return np.array([cx, cy])


def clip_polygon(polygon, normal, limit):

    """
    Sutherland-Hodgman clipping.

    Keeps the part of the polygon satisfying:

        dot(normal, point) <= limit
    """

    if len(polygon) == 0:
        return np.empty((0, 2))

    output = []

    previous = polygon[-1]

    previous_value = (
        np.dot(normal, previous) - limit
    )

    previous_inside = previous_value <= 1e-10

    for current in polygon:

        current_value = (
            np.dot(normal, current) - limit
        )

        current_inside = current_value <= 1e-10

        if current_inside != previous_inside:

            denominator = (
                previous_value - current_value
            )

            if abs(denominator) > 1e-14:

                t = previous_value / denominator

                intersection = (
                    previous
                    + t * (current - previous)
                )

                output.append(intersection)

        if current_inside:
            output.append(current)

        previous = current
        previous_value = current_value
        previous_inside = current_inside

    if len(output) < 3:
        return np.empty((0, 2))

    return np.array(output, dtype=float)


# ============================================================
# CREATE DETERMINISTIC SITE POSITIONS
# ============================================================

def create_sites(count):

    """
    Distribute the language sites throughout the map.

    These positions determine the natural arrangement
    of the territories.
    """

    if count == 1:
        return np.array([[0.5, 0.5]])

    random.seed(42)

    sites = []

    golden_angle = math.pi * (
        3.0 - math.sqrt(5.0)
    )

    for i in range(count):

        radius = 0.40 * math.sqrt(
            (i + 0.5) / count
        )

        angle = i * golden_angle + 0.35

        x = (
            0.5
            + radius * math.cos(angle)
        )

        y = (
            0.5
            + radius * math.sin(angle)
        )

        # Slight deterministic variation
        x += random.uniform(-0.025, 0.025)
        y += random.uniform(-0.025, 0.025)

        x = np.clip(x, 0.12, 0.88)
        y = np.clip(y, 0.12, 0.88)

        sites.append([x, y])

    return np.array(sites)


# ============================================================
# POWER DIAGRAM
# ============================================================

def create_power_cells(sites, weights):

    """
    Generate genuine weighted Voronoi power cells.

    Each cell consists of all points closer to its
    own weighted site than to any other weighted site.

    power_i(x) = |x - site_i|^2 - weight_i
    """

    count = len(sites)

    boundary = np.array([
        [0.0, 0.0],
        [1.0, 0.0],
        [1.0, 1.0],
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

            polygon = clip_polygon(
                polygon,
                normal,
                limit
            )

            if len(polygon) == 0:
                break

        cells.append(polygon)

    return cells


# ============================================================
# OPTIMIZE WEIGHTS TO MATCH LANGUAGE SHARES
# ============================================================

def optimize_power_weights(languages):

    count = len(languages)

    if count == 1:
        return create_sites(1), np.array([0.0]), [
            np.array([
                [0, 0], [1, 0],
                [1, 1], [0, 1]
            ], dtype=float)
        ]

    sites = create_sites(count)

    target_areas = np.array([
        item["percentage"] / 100.0
        for item in languages
    ])

    # The last weight is fixed at zero to remove
    # the arbitrary common-weight offset.
    def build_weights(values):

        return np.append(values, 0.0)

    def residual(values):

        weights = build_weights(values)

        cells = create_power_cells(
            sites,
            weights
        )

        areas = np.array([
            polygon_area(cell)
            for cell in cells
        ])

        return areas[:-1] - target_areas[:-1]

    print("\nOptimizing territory areas...")

    result = least_squares(
        residual,
        x0=np.zeros(count - 1),
        bounds=(-5.0, 5.0),
        max_nfev=500,
        ftol=1e-11,
        xtol=1e-11,
        gtol=1e-11,
        diff_step=1e-5,
    )

    weights = build_weights(result.x)

    cells = create_power_cells(
        sites,
        weights
    )

    actual_areas = np.array([
        polygon_area(cell)
        for cell in cells
    ])

    print("\nTerritory verification:")

    for language, area in zip(
        languages,
        actual_areas
    ):

        print(
            f"{language['name']}: "
            f"target={language['percentage']:.2f}% "
            f"actual={area * 100:.2f}%"
        )

    max_error = np.max(
        np.abs(actual_areas - target_areas)
    )

    print(
        f"\nMaximum area error: {max_error * 100:.3f} percentage points"
    )

    if max_error > 0.025:
        print(
            "WARNING: Some territory areas may not "
            "match their targets closely."
        )

    return sites, weights, cells


# ============================================================
# SVG HELPERS
# ============================================================

def svg_point(point):

    x = MAP_LEFT + point[0] * MAP_WIDTH

    y = MAP_TOP + point[1] * MAP_HEIGHT

    return x, y


def polygon_to_path(polygon):

    points = [
        svg_point(point)
        for point in polygon
    ]

    if not points:
        return ""

    path = (
        f"M {points[0][0]:.2f} "
        f"{points[0][1]:.2f}"
    )

    for x, y in points[1:]:

        path += (
            f" L {x:.2f} {y:.2f}"
        )

    return path + " Z"


def text_color(hex_color):

    color = hex_color.lstrip("#")

    r = int(color[0:2], 16)
    g = int(color[2:4], 16)
    b = int(color[4:6], 16)

    luminance = (
        0.299 * r
        + 0.587 * g
        + 0.114 * b
    )

    return "#0b0f16" if luminance > 155 else "#f4f7ff"


# ============================================================
# GENERATE SVG
# ============================================================

def generate_svg(
    languages,
    cells,
    repository_count
):

    now = datetime.now(
        timezone.utc
    ).strftime("%d %b %Y")

    parts = []

    def add(value):
        parts.append(value)

    add(f'''<svg xmlns="http://www.w3.org/2000/svg"
width="{SVG_WIDTH}"
height="{SVG_HEIGHT}"
viewBox="0 0 {SVG_WIDTH} {SVG_HEIGHT}"
role="img"
aria-label="Dynamic weighted Voronoi programming language territory for {html.escape(USERNAME)}">

<title>Voronoi Territory — {html.escape(USERNAME)}</title>

<desc>
A mathematically generated weighted power diagram.
Each language territory is sized according to its share
of code across the analyzed GitHub repositories.
</desc>

<rect width="1200" height="420" fill="{BACKGROUND}"/>

<text x="72" y="60"
font-family="system-ui, sans-serif"
font-size="25"
font-weight="700"
fill="{TEXT_COLOR}">Territory</text>

<text x="72" y="82"
font-family="ui-monospace, monospace"
font-size="10"
fill="{MUTED_COLOR}"
letter-spacing="4">
WHAT {html.escape(USERNAME.upper())} ACTUALLY WRITES · AREA = SHARE
</text>

<g>
''')

    # Draw every polygon
    for language, cell in zip(
        languages,
        cells
    ):

        if len(cell) < 3:
            continue

        color = language["color"]

        path = polygon_to_path(cell)

        add(f'''
<path
d="{path}"
fill="{color}"
fill-opacity="0.85"
stroke="{BACKGROUND}"
stroke-width="2"
stroke-linejoin="round"/>
''')

        area = polygon_area(cell)

        # Avoid labels that would overlap in tiny cells
        if area < 0.035:
            continue

        center = polygon_centroid(cell)

        cx, cy = svg_point(center)

        label = html.escape(language["name"])

        ink = text_color(color)

        font_size = (
            12 if area > 0.075 else 10
        )

        add(f'''
<text x="{cx:.2f}" y="{cy:.2f}"
text-anchor="middle"
font-family="ui-monospace, Menlo, Consolas, monospace"
font-size="{font_size}"
font-weight="700"
fill="{ink}">
{label}
</text>

<text x="{cx:.2f}" y="{cy + 17:.2f}"
text-anchor="middle"
font-family="ui-monospace, Menlo, Consolas, monospace"
font-size="11"
fill="{ink}"
opacity="0.75">
{language["percentage"]:.1f}%
</text>
''')

    add("</g>")

    # ========================================================
    # RIGHT SIDE LEGEND
    # ========================================================

    add('''
<text x="836" y="80"
font-family="ui-monospace, monospace"
font-size="10"
fill="#7c86b8"
letter-spacing="4">BY AREA</text>

<line x1="836" y1="92"
x2="1128" y2="92"
stroke="#1e2637"/>
''')

    legend_y = 126

    for language in languages:

        name = html.escape(
            language["name"]
        )

        color = language["color"]

        percentage = language["percentage"]

        add(f'''
<rect x="836" y="{legend_y - 10}"
width="12" height="12"
rx="2" fill="{color}"/>

<text x="860" y="{legend_y}"
font-family="ui-monospace, Menlo, Consolas, monospace"
font-size="12"
fill="#c8d2e8">{name}</text>

<text x="1128" y="{legend_y}"
text-anchor="end"
font-family="ui-monospace, Menlo, Consolas, monospace"
font-size="12"
fill="#7c86b8">{percentage:.1f}%</text>
''')

        legend_y += 28

    # ========================================================
    # FOOTER
    # ========================================================

    add('''
<line x1="72" y1="384"
x2="1128" y2="384"
stroke="#1e2637"/>
''')

    add(f'''
<text x="72" y="404"
font-family="ui-monospace, Menlo, Consolas, monospace"
font-size="9.5"
fill="#4d5578"
letter-spacing="2.5">
POWER DIAGRAM · WEIGHTS SOLVED SO AREA MATCHES SHARE
</text>

<text x="1128" y="404"
text-anchor="end"
font-family="ui-monospace, Menlo, Consolas, monospace"
font-size="9.5"
fill="#4d5578"
letter-spacing="2.5">
{repository_count} REPOSITORIES · {html.escape(now.upper())}
</text>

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

    print(
        f"\nFetching repositories for @{USERNAME}"
    )

    raw_data, repository_count = collect_languages()

    print("\nLanguage statistics:")

    for name, amount in sorted(
        raw_data.items(),
        key=lambda item: item[1],
        reverse=True
    ):

        print(
            f"{name}: {amount:,} bytes"
        )

    languages = prepare_languages(
        raw_data
    )

    print("\nLanguage percentages:")

    for language in languages:

        print(
            f"{language['name']}: "
            f"{language['percentage']:.2f}%"
        )

    sites, weights, cells = optimize_power_weights(
        languages
    )

    svg = generate_svg(
        languages,
        cells,
        repository_count
    )

    OUTPUT_FILE.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    OUTPUT_FILE.write_text(
        svg,
        encoding="utf-8"
    )

    print("\n" + "=" * 55)
    print("SUCCESS: VORONOI SVG GENERATED")
    print("=" * 55)

    print(f"Output: {OUTPUT_FILE}")
    print(f"Languages: {len(languages)}")
    print(f"Repositories: {repository_count}")


if __name__ == "__main__":
    main()
