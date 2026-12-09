#!/usr/bin/env python3
"""
GitHub "Activity" card generator.
"""

import html
import math
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests


# ============================================================
# CONFIGURATION
# ============================================================

USERNAME = os.getenv("GITHUB_USERNAME", "Shivangi1224")

OUTPUT_FILE = Path(os.getenv("OUTPUT_FILE", "assets/activity.svg"))

API_URL = "https://api.github.com"
GRAPHQL_URL = "https://api.github.com/graphql"

SVG_WIDTH = 960
SVG_HEIGHT = 472

PAD = 32

# Same palette as the Code Territory card
BACKGROUND = "#0b0f16"
CARD_BORDER = "#1e2637"
TRACK = "#1a2233"
TEXT_COLOR = "#e8ecff"
SOFT_TEXT = "#c8d2e8"
MUTED_COLOR = "#7c86b8"      # 5.4:1 on BACKGROUND
ACCENT = "#00B4AB"           # Dart teal, the biggest territory
ACCENT_2 = "#58A6FF"         # blue used elsewhere in the README

MONO = (
    "ui-monospace, SFMono-Regular, Menlo, Consolas, "
    "'Liberation Mono', monospace"
)

MONTHS = [
    "JAN", "FEB", "MAR", "APR", "MAY", "JUN",
    "JUL", "AUG", "SEP", "OCT", "NOV", "DEC",
]

WEEKDAYS = [
    "Monday", "Tuesday", "Wednesday", "Thursday",
    "Friday", "Saturday", "Sunday",
]


# ============================================================
# GITHUB API
# ============================================================

session = requests.Session()

session.headers.update({
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
    "User-Agent": "Shivangi-Activity-Card",
})

token = os.getenv("GITHUB_TOKEN")

if token:
    session.headers.update({"Authorization": f"Bearer {token}"})


def rest_get(path):

    response = session.get(f"{API_URL}{path}", timeout=30)
    response.raise_for_status()

    return response.json()


def graphql(query, variables):

    if not token:
        raise RuntimeError(
            "GITHUB_TOKEN is not set. GitHub's GraphQL API needs a token."
        )

    response = session.post(
        GRAPHQL_URL,
        json={"query": query, "variables": variables},
        timeout=30,
    )

    response.raise_for_status()

    payload = response.json()

    if payload.get("errors"):
        raise RuntimeError(f"GraphQL error: {payload['errors']}")

    return payload["data"]


CREATED_QUERY = """
query($login: String!) {
  user(login: $login) { createdAt }
}
"""

CALENDAR_QUERY = """
query($login: String!, $from: DateTime!, $to: DateTime!) {
  user(login: $login) {
    contributionsCollection(from: $from, to: $to) {
      totalCommitContributions
      totalPullRequestContributions
      totalPullRequestReviewContributions
      totalIssueContributions
      totalRepositoryContributions
      contributionCalendar {
        weeks {
          contributionDays { date contributionCount }
        }
      }
    }
  }
}
"""


def iso(moment):

    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def fetch_activity():

    """
    Reads the whole contribution history, one year at a time (GitHub only
    allows one-year windows), and returns daily counts plus year totals.
    """

    created_text = graphql(
        CREATED_QUERY, {"login": USERNAME}
    )["user"]["createdAt"]

    created = datetime.fromisoformat(created_text.replace("Z", "+00:00"))

    now = datetime.now(timezone.utc)

    days = {}
    recent_totals = None

    end = now

    for _ in range(12):   # at most 12 windows, about 12 years

        start = max(created, end - timedelta(days=364))

        data = graphql(
            CALENDAR_QUERY,
            {"login": USERNAME, "from": iso(start), "to": iso(end)},
        )["user"]["contributionsCollection"]

        if recent_totals is None:
            recent_totals = {
                "commits": data["totalCommitContributions"],
                "pull_requests": data["totalPullRequestContributions"],
                "reviews": data["totalPullRequestReviewContributions"],
                "issues": data["totalIssueContributions"],
                "new_repositories": data["totalRepositoryContributions"],
            }

        for week in data["contributionCalendar"]["weeks"]:
            for day in week["contributionDays"]:

                key = date.fromisoformat(day["date"])

                # windows can overlap by a day; keep the larger count
                days[key] = max(days.get(key, 0), day["contributionCount"])

        if start <= created:
            break

        end = start - timedelta(seconds=1)

    profile = rest_get(f"/users/{USERNAME}")

    return {
        "days": days,
        "recent": recent_totals,
        "public_repos": profile.get("public_repos", 0),
    }


# ============================================================
# STATISTICS
# ============================================================

def streaks(days):

    """
    Returns (current_length, current_end, longest_length, longest_range).

    The current streak survives an empty "today" if yesterday was active, the
    same rule GitHub's own streak counters use.
    """

    ordered = sorted(days)

    if not ordered:
        return 0, None, 0, None

    last = ordered[-1]

    longest = 0
    longest_range = None
    run = 0
    run_start = None

    day = ordered[0]

    while day <= last:

        if days.get(day, 0) > 0:

            if run == 0:
                run_start = day

            run += 1

            if run > longest:
                longest = run
                longest_range = (run_start, day)

        else:
            run = 0

        day += timedelta(days=1)

    # current streak: walk back from the last day
    cursor = last

    if days.get(cursor, 0) == 0:
        cursor -= timedelta(days=1)

    current = 0
    current_end = None

    while days.get(cursor, 0) > 0:

        if current == 0:
            current_end = cursor

        current += 1
        cursor -= timedelta(days=1)

    return current, current_end, longest, longest_range


def last_twelve_months(days, today):

    """[(label, total)] for the 12 calendar months ending with this month."""

    months = []

    year, month = today.year, today.month

    for _ in range(12):
        months.append((year, month))
        month -= 1
        if month == 0:
            month = 12
            year -= 1

    months.reverse()

    totals = {key: 0 for key in months}

    for day, count in days.items():
        key = (day.year, day.month)
        if key in totals:
            totals[key] += count

    return [(MONTHS[m - 1], totals[(y, m)], (y, m)) for y, m in months]


def weekday_totals(days):

    totals = [0] * 7

    for day, count in days.items():
        totals[day.weekday()] += count

    return totals


def short_date(day):

    return f"{day.strftime('%b')} {day.day}"


def format_number(value):

    return f"{value:,}"


# ============================================================
# SVG HELPERS
# ============================================================

def esc(value):

    return html.escape(str(value))


FLAME_PATH = (
    "M12 1.5 C12.6 5.6 18 8 18 14.2 A6 6 0 0 1 6 14.2 "
    "C6 11.4 7.7 9.9 8.9 8.4 C9.3 10.1 10.2 10.9 11 11.2 "
    "C10.6 7.4 10.7 4.4 12 1.5 Z"
)


def bar_chart(items, left, slot, bar_width, baseline, max_height, highlight,
              delay_step, show_values=True, label_size=11):

    """
    items: [(label, value)]. Returns SVG for bars, value labels and axis labels.
    """

    top_value = max((value for _, value in items), default=0)

    out = []

    for index, (label, value) in enumerate(items):

        x = left + slot * index + (slot - bar_width) / 2.0
        center = x + bar_width / 2.0

        if top_value > 0:
            height = max(3.0, value / top_value * max_height) if value else 3.0
        else:
            height = 3.0

        y = baseline - height

        is_best = highlight == index and value > 0

        if is_best:
            fill = "url(#bar-hot)"
        elif value > 0:
            fill = "#0d6e6c"     # ACCENT sunk into the background
        else:
            fill = TRACK

        out.append(f'''
<rect class="bar" style="animation-delay:{index * delay_step}ms"
x="{x:.1f}" y="{y:.1f}" width="{bar_width}" height="{height:.1f}"
rx="4" fill="{fill}"><title>{esc(label)}: {value}</title></rect>''')

        if show_values and value > 0:

            out.append(f'''
<text class="fade" style="animation-delay:{300 + index * delay_step}ms"
x="{center:.1f}" y="{y - 6:.1f}" text-anchor="middle"
font-family="{MONO}" font-size="{label_size}"
fill="{TEXT_COLOR if is_best else MUTED_COLOR}"
font-weight="{700 if is_best else 400}">{value}</text>''')

        out.append(f'''
<text x="{center:.1f}" y="{baseline + 20}" text-anchor="middle"
font-family="{MONO}" font-size="{label_size}"
fill="{TEXT_COLOR if is_best else MUTED_COLOR}"
letter-spacing="1">{esc(label)}</text>''')

    return "".join(out)


# ============================================================
# GENERATE SVG
# ============================================================

def generate_svg(activity):

    days = activity["days"]
    recent = activity["recent"]

    today = max(days) if days else date.today()

    active_days = sorted(d for d, c in days.items() if c > 0)

    total = sum(days.values())

    first_day = active_days[0] if active_days else today

    span = (today - first_day).days + 1

    current, current_end, longest, longest_range = streaks(days)

    months = last_twelve_months(days, today)
    month_values = [value for _, value, _ in months]
    best_month = (
        month_values.index(max(month_values)) if max(month_values) > 0 else -1
    )

    weekdays = weekday_totals(days)
    best_weekday = weekdays.index(max(weekdays)) if max(weekdays) > 0 else -1

    updated = datetime.now(timezone.utc).strftime("%d %b %Y").upper()

    # ---------- ring ----------
    ring_cx = 162
    ring_cy = 136
    ring_r = 50
    circumference = 2 * math.pi * ring_r

    if longest > 0 and current > 0:
        progress = min(1.0, current / longest)
    else:
        progress = 0.0

    offset = circumference * (1 - progress)

    # ---------- summary text ----------
    pieces = [
        f"{format_number(total)} contributions",
        f"current streak {current} days",
        f"longest streak {longest} days",
        f"{len(active_days)} active days",
    ]

    summary = ", ".join(pieces)

    active_pct = round(len(active_days) / span * 100) if span else 0

    best_month_text = (
        f"best month: {months[best_month][0].title()} · "
        f"{month_values[best_month]}"
        if best_month >= 0 else "no activity yet"
    )

    best_weekday_text = (
        f"busiest on {WEEKDAYS[best_weekday]}s"
        if best_weekday >= 0 else "no activity yet"
    )

    parts = []

    def add(value):
        parts.append(value)

    add(f'''<svg xmlns="http://www.w3.org/2000/svg"
width="{SVG_WIDTH}" height="{SVG_HEIGHT}"
viewBox="0 0 {SVG_WIDTH} {SVG_HEIGHT}"
role="img"
aria-label="GitHub activity for {esc(USERNAME)}: {esc(summary)}">

<title>GitHub activity - {esc(USERNAME)}</title>

<desc>{esc(summary)}. Contributions per month for the last twelve months
and per weekday are charted below.</desc>

<defs>
<linearGradient id="num-grad" x1="0" y1="0" x2="1" y2="0">
<stop offset="0" stop-color="{ACCENT}"/>
<stop offset="1" stop-color="{ACCENT_2}"/>
</linearGradient>
<linearGradient id="bar-hot" x1="0" y1="1" x2="0" y2="0">
<stop offset="0" stop-color="{ACCENT}"/>
<stop offset="1" stop-color="{ACCENT_2}"/>
</linearGradient>
</defs>

<style>
.bar {{
  transform-box: fill-box;
  transform-origin: 50% 100%;
  animation: grow 0.8s cubic-bezier(0.2, 0.8, 0.2, 1) backwards;
}}
@keyframes grow {{ from {{ transform: scaleY(0); }} }}
.ring {{
  animation: ring 1.2s cubic-bezier(0.2, 0.8, 0.2, 1) 0.15s backwards;
}}
@keyframes ring {{ from {{ stroke-dashoffset: {circumference:.2f}; }} }}
.flame {{
  transform-box: fill-box;
  transform-origin: 50% 100%;
  animation: flicker 2.6s ease-in-out infinite;
}}
@keyframes flicker {{
  0%, 100% {{ transform: scale(1); opacity: 1; }}
  50% {{ transform: scale(1.07, 1.12); opacity: 0.85; }}
}}
.fade {{ animation: fade 0.7s ease-out backwards; }}
@keyframes fade {{ from {{ opacity: 0; }} }}
@media (prefers-reduced-motion: reduce) {{
  .bar, .ring, .flame, .fade {{ animation: none; }}
}}
</style>

<rect x="0.5" y="0.5" width="{SVG_WIDTH - 1}" height="{SVG_HEIGHT - 1}"
rx="14" fill="{BACKGROUND}" stroke="{CARD_BORDER}"/>

<text x="{PAD}" y="44" font-family="{MONO}" font-size="12"
fill="{MUTED_COLOR}" letter-spacing="3">{esc(USERNAME.upper())} · ACTIVITY LOG</text>
''')

    # ========================================================
    # STREAK RING
    # ========================================================

    add(f'''
<circle cx="{ring_cx}" cy="{ring_cy}" r="{ring_r}" fill="none"
stroke="{TRACK}" stroke-width="8"/>
''')

    if progress > 0:

        add(f'''
<circle class="ring" cx="{ring_cx}" cy="{ring_cy}" r="{ring_r}" fill="none"
stroke="url(#num-grad)" stroke-width="8" stroke-linecap="round"
stroke-dasharray="{circumference:.2f}" stroke-dashoffset="{offset:.2f}"
transform="rotate(-90 {ring_cx} {ring_cy})"/>
''')

    if current > 0:

        add(f'''
<circle cx="{ring_cx}" cy="{ring_cy - ring_r}" r="17" fill="{BACKGROUND}"/>
<g transform="translate({ring_cx - 12} {ring_cy - ring_r - 13})">
<path class="flame" d="{FLAME_PATH}" fill="{ACCENT_2}"/>
</g>
''')

    add(f'''
<text x="{ring_cx}" y="{ring_cy + 16}" text-anchor="middle"
font-family="{MONO}" font-size="46" font-weight="700"
fill="{TEXT_COLOR if current else MUTED_COLOR}">{current}</text>

<text x="{ring_cx}" y="{ring_cy + ring_r + 34}" text-anchor="middle"
font-family="{MONO}" font-size="12" fill="{MUTED_COLOR}"
letter-spacing="3">CURRENT STREAK</text>
''')

    if current_end:

        add(f'''
<text x="{ring_cx}" y="{ring_cy + ring_r + 53}" text-anchor="middle"
font-family="{MONO}" font-size="13" fill="{SOFT_TEXT}">last active {esc(short_date(current_end))}</text>
''')

    # ========================================================
    # HEADLINE NUMBERS
    # ========================================================

    columns = [
        (
            format_number(total),
            "CONTRIBUTIONS",
            f"since {short_date(first_day)}",
        ),
        (
            str(longest),
            "LONGEST STREAK",
            (
                f"{short_date(longest_range[0])} – "
                f"{short_date(longest_range[1])}"
                if longest_range else "no streak yet"
            ),
        ),
        (
            str(len(active_days)),
            "ACTIVE DAYS",
            f"{active_pct}% of {span} days",
        ),
    ]

    column_width = 205
    columns_left = 316

    for index, (number, caption, sub) in enumerate(columns):

        x = columns_left + index * column_width

        add(f'''
<line x1="{x - 24}" y1="96" x2="{x - 24}" y2="226" stroke="{CARD_BORDER}"/>

<text class="fade" style="animation-delay:{150 + index * 120}ms"
x="{x}" y="{ring_cy + 8}" font-family="{MONO}" font-size="48"
font-weight="700" fill="url(#num-grad)">{esc(number)}</text>

<text x="{x}" y="{ring_cy + 40}" font-family="{MONO}" font-size="12"
fill="{MUTED_COLOR}" letter-spacing="3">{esc(caption)}</text>

<text x="{x}" y="{ring_cy + 62}" font-family="{MONO}" font-size="13"
fill="{SOFT_TEXT}">{esc(sub)}</text>
''')

    # ========================================================
    # CHARTS
    # ========================================================

    chart_top = 272
    baseline = 396

    month_left = PAD
    month_width = 588
    month_slot = month_width / 12.0

    week_left = 676
    week_slot = 34

    add(f'''
<line x1="{PAD}" y1="250" x2="{SVG_WIDTH - PAD}" y2="250"
stroke="{CARD_BORDER}"/>

<text x="{month_left}" y="{chart_top + 14}" font-family="{MONO}"
font-size="12" fill="{MUTED_COLOR}" letter-spacing="3">MONTH BY MONTH</text>
<text x="{month_left}" y="{chart_top + 34}" font-family="{MONO}"
font-size="13" fill="{SOFT_TEXT}">{esc(best_month_text)}</text>

<text x="{week_left}" y="{chart_top + 14}" font-family="{MONO}"
font-size="12" fill="{MUTED_COLOR}" letter-spacing="3">WEEKLY RHYTHM</text>
<text x="{week_left}" y="{chart_top + 34}" font-family="{MONO}"
font-size="13" fill="{SOFT_TEXT}">{esc(best_weekday_text)}</text>

<line x1="{week_left - 28}" y1="{chart_top}" x2="{week_left - 28}"
y2="{baseline + 28}" stroke="{CARD_BORDER}"/>
''')

    add(bar_chart(
        [(label, value) for label, value, _ in months],
        left=month_left,
        slot=month_slot,
        bar_width=26,
        baseline=baseline,
        max_height=run_height(chart_top, baseline),
        highlight=best_month,
        delay_step=60,
    ))

    add(bar_chart(
        [(name[:3].upper(), value)
         for name, value in zip(WEEKDAYS, weekdays)],
        left=week_left,
        slot=week_slot,
        bar_width=20,
        baseline=baseline,
        max_height=run_height(chart_top, baseline),
        highlight=best_weekday,
        delay_step=70,
    ))

    # ========================================================
    # FOOTER
    # ========================================================

    footer_y = SVG_HEIGHT - 22

    chips = [
        (recent["commits"], "COMMITS"),
        (recent["pull_requests"], "PULL REQUESTS"),
        (recent["issues"], "ISSUES"),
        (activity["public_repos"], "REPOSITORIES"),
    ]

    chip_text = "  ·  ".join(
        f'<tspan fill="{TEXT_COLOR}" font-weight="700">{value}</tspan> {label}'
        for value, label in chips
    )

    add(f'''
<line x1="{PAD}" y1="{footer_y - 24}" x2="{SVG_WIDTH - PAD}"
y2="{footer_y - 24}" stroke="{CARD_BORDER}"/>

<text x="{PAD}" y="{footer_y}" font-family="{MONO}" font-size="11"
fill="{MUTED_COLOR}" letter-spacing="2">{chip_text}</text>

<text x="{SVG_WIDTH - PAD}" y="{footer_y}" text-anchor="end"
font-family="{MONO}" font-size="11" fill="{MUTED_COLOR}"
letter-spacing="2">LAST 12 MONTHS · UPDATED {esc(updated)}</text>

</svg>
''')

    return "\n".join(parts)


def run_height(chart_top, baseline):

    # bars start below the two caption lines
    return baseline - (chart_top + 62)


# ============================================================
# MAIN
# ============================================================

def main():

    print("=" * 55)
    print("GITHUB ACTIVITY CARD")
    print("=" * 55)

    print(f"\nFetching contribution history for @{USERNAME}")

    activity = fetch_activity()

    days = activity["days"]

    current, current_end, longest, longest_range = streaks(days)

    print(f"Days with data: {len(days)}")
    print(f"Total contributions: {sum(days.values())}")
    print(f"Current streak: {current} (ends {current_end})")
    print(f"Longest streak: {longest} {longest_range}")
    print(f"Last 12 months: {activity['recent']}")

    svg = generate_svg(activity)

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)

    OUTPUT_FILE.write_text(svg, encoding="utf-8")

    print("\n" + "=" * 55)
    print("SUCCESS: ACTIVITY SVG GENERATED")
    print("=" * 55)

    print(f"Output: {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
