import os
import math
import random
import requests
from pathlib import Path


# ============================================================
# CONFIGURATION
# ============================================================

USERNAME = os.environ.get("GITHUB_USERNAME", "Shivangi1224")

OUTPUT_FILE = Path("assets/voronoi-territory.svg")

WIDTH = 1000
HEIGHT = 600

MAX_LANGUAGES = 8

# GitHub language colors
COLORS = {
    "Java": "#b07219",
    "Dart": "#00B4AB",
    "JavaScript": "#f1e05a",
    "TypeScript": "#3178c6",
    "Python": "#3572A5",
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
}


# ============================================================
# GITHUB API
# ============================================================

API = "https://api.github.com"

HEADERS = {
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2026-03-10",
}


def get_repositories():

    repositories = []

    page = 1

    while True:

        url = f"{API}/users/{USERNAME}/repos"

        params = {
            "per_page": 100,
            "page": page,
            "type": "owner",
            "sort": "updated",
        }

        response = requests.get(
            url,
            headers=HEADERS,
            params=params,
            timeout=30,
        )

        response.raise_for_status()

        data = response.json()

        if not data:
            break

        repositories.extend(data)

        if len(data) < 100:
            break

        page += 1

    return repositories


# ============================================================
# LANGUAGE DATA
# ============================================================

def get_languages(repository):

    owner = repository["owner"]["login"]
    name = repository["name"]

    url = f"{API}/repos/{owner}/{name}/languages"

    response = requests.get(
        url,
        headers=HEADERS,
        timeout=30,
    )

    response.raise_for_status()

    return response.json()


def collect_languages():

    repositories = get_repositories()

    totals = {}

    for repo in repositories:

        # Ignore forks
        if repo.get("fork"):
            continue

        try:

            languages = get_languages(repo)

            for language, bytes_count in languages.items():

                totals[language] = (
                    totals.get(language, 0)
                    + bytes_count
                )

        except Exception as error:

            print(
                f"Could not read {repo['name']}: {error}"
            )

    return totals


# ============================================================
# PERCENTAGES
# ============================================================

def calculate_percentages(language_data):

    total = sum(language_data.values())

    if total == 0:
        return []

    sorted_languages = sorted(
        language_data.items(),
        key=lambda item: item[1],
        reverse=True,
    )

    # Keep only the largest languages
    sorted_languages = sorted_languages[:MAX_LANGUAGES]

    result = []

    for language, amount in sorted_languages:

        percentage = (amount / total) * 100

        result.append(
            {
                "name": language,
                "bytes": amount,
                "percentage": percentage,
            }
        )

    # Recalculate percentages after limiting
    selected_total = sum(
        item["bytes"] for item in result
    )

    for item in result:

        item["percentage"] = (
            item["bytes"] / selected_total
        ) * 100

    return result


# ============================================================
# CREATE TERRITORIES
# ============================================================

def create_regions(languages):

    random.seed(42)

    regions = []

    x = 0

    for index, language in enumerate(languages):

        percentage = language["percentage"]

        # Width proportional to language share
        region_width = (
            WIDTH * percentage / 100
        )

        # Slight organic variation
        variation = random.uniform(
            -35,
            35,
        )

        region_width += variation

        region_width = max(
            90,
            region_width,
        )

        if index == len(languages) - 1:

            region_width = WIDTH - x

        height_variation = random.uniform(
            -50,
            50,
        )

        y = max(
            0,
            min(
                HEIGHT - 100,
                height_variation,
            ),
        )

        region_height = HEIGHT - y

        regions.append(
            {
                "name": language["name"],
                "percentage": language["percentage"],
                "x": x,
                "y": y,
                "width": region_width,
                "height": region_height,
            }
        )

        x += region_width

    return regions


# ============================================================
# SVG GENERATOR
# ============================================================

def generate_svg(languages, regions):

    svg = []

    svg.append(
        f'''<svg
        xmlns="http://www.w3.org/2000/svg"
        width="{WIDTH}"
        height="{HEIGHT}"
        viewBox="0 0 {WIDTH} {HEIGHT}">
        '''
    )

    svg.append(
        """
        <defs>

            <filter id="shadow">
                <feDropShadow
                    dx="0"
                    dy="5"
                    stdDeviation="8"
                    flood-opacity="0.25"/>
            </filter>

        </defs>
        """
    )

    # Background
    svg.append(
        """
        <rect
            width="100%"
            height="100%"
            rx="30"
            fill="#0d1117"/>
        """
    )

    # Title
    svg.append(
        """
        <text
            x="50"
            y="60"
            fill="white"
            font-size="30"
            font-family="Arial, sans-serif"
            font-weight="700">
            CODE TERRITORY
        </text>
        """
    )

    svg.append(
        f"""
        <text
            x="50"
            y="88"
            fill="#8b949e"
            font-size="15"
            font-family="Arial, sans-serif">
            @{USERNAME} • live language landscape
        </text>
        """
    )

    # Regions
    for region in regions:

        language = region["name"]

        color = COLORS.get(
            language,
            "#8b949e",
        )

        x = region["x"]
        y = region["y"] + 115

        width = region["width"]
        height = region["height"] - 115

        # Rounded territory
        svg.append(
            f"""
            <path
                d="
                    M {x + 20} {y}
                    L {x + width - 20} {y}
                    Q {x + width} {y}
                      {x + width} {y + 20}

                    L {x + width}
                      {y + height - 20}

                    Q {x + width}
                      {y + height}

                      {x + width - 20}
                      {y + height}

                    L {x + 20}
                      {y + height}

                    Q {x}
                      {y + height}

                      {x}
                      {y + height - 20}

                    L {x} {y + 20}

                    Q {x} {y}
                      {x + 20} {y}

                    Z
                "

                fill="{color}"

                opacity="0.82"

                stroke="#0d1117"

                stroke-width="4"

                filter="url(#shadow)"
            />
            """
        )

        # Language name
        text_x = x + width / 2

        text_y = y + height / 2

        svg.append(
            f"""
            <text
                x="{text_x}"
                y="{text_y}"
                text-anchor="middle"
                fill="#ffffff"
                font-size="22"
                font-family="Arial, sans-serif"
                font-weight="700">
                {language}
            </text>
            """
        )

        # Percentage
        svg.append(
            f"""
            <text
                x="{text_x}"
                y="{text_y + 28}"
                text-anchor="middle"
                fill="#ffffff"
                opacity="0.9"
                font-size="16"
                font-family="Arial, sans-serif">
                {region["percentage"]:.1f}%
            </text>
            """
        )

    # Footer
    svg.append(
        f"""
        <text
            x="{WIDTH - 30}"
            y="{HEIGHT - 20}"
            text-anchor="end"
            fill="#8b949e"
            font-size="13"
            font-family="Arial, sans-serif">
            generated automatically from GitHub
        </text>
        """
    )

    svg.append("</svg>")

    return "\n".join(svg)


# ============================================================
# MAIN
# ============================================================

def main():

    print(
        f"Fetching GitHub data for @{USERNAME}..."
    )

    raw_languages = collect_languages()

    print("Language bytes:")

    for language, amount in sorted(
        raw_languages.items(),
        key=lambda item: item[1],
        reverse=True,
    ):

        print(
            f"{language}: {amount:,} bytes"
        )

    languages = calculate_percentages(
        raw_languages
    )

    print("\nPercentages:")

    for language in languages:

        print(
            f"{language['name']}: "
            f"{language['percentage']:.2f}%"
        )

    regions = create_regions(
        languages
    )

    svg = generate_svg(
        languages,
        regions,
    )

    OUTPUT_FILE.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    OUTPUT_FILE.write_text(
        svg,
        encoding="utf-8",
    )

    print(
        f"\nSVG generated: {OUTPUT_FILE}"
    )


if __name__ == "__main__":
    main()