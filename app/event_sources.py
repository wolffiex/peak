"""Fetch and parse event sources into compact plain-text event lists.

Each source fetcher returns a newline-separated list of events small enough
to hand straight to a model — no truncation of raw HTML needed. Raw samples
of each source's response format live in samples/ for offline testing:

    python -m app.event_sources            # fetch live and print both sources
    python -m app.event_sources --samples  # parse saved samples instead
"""

import asyncio
import html
import json
from collections import OrderedDict
from datetime import datetime, timedelta

from bs4 import BeautifulSoup

from .http_client import http_client

# South Shore locales we keep; events from other Tahoe cities are dropped.
# Events with no city listed are kept so the model can judge by venue name.
SOUTH_SHORE_CITIES = {
    "south lake tahoe",
    "stateline",
    "meyers",
    "zephyr cove",
}

WINDOW_DAYS = 10


def is_south_shore(city):
    if not city or not city.strip():
        return True
    return city.strip().lower() in SOUTH_SHORE_CITIES


def _date_window():
    today = datetime.now()
    return (
        today.strftime("%Y-%m-%d"),
        (today + timedelta(days=WINDOW_DAYS)).strftime("%Y-%m-%d"),
    )


# --- Visit Lake Tahoe (visitlaketahoe.com) ---------------------------------
#
# The events page renders its listing grid client-side, so scraping the HTML
# only ever sees a handful of featured events. The site runs The Events
# Calendar plugin, whose REST API returns every event as structured JSON.

TRIBE_EVENTS_URL = "https://visitlaketahoe.com/wp-json/tribe/events/v1/events"
TRIBE_MAX_PAGES = 10


async def fetch_visitlaketahoe_events():
    start, end = _date_window()
    url = (
        f"{TRIBE_EVENTS_URL}?start_date={start}&end_date={end}&per_page=50"
    )
    pages = []
    for _ in range(TRIBE_MAX_PAGES):
        response = await http_client.get(url)
        response.raise_for_status()
        data = response.json()
        pages.append(data)
        url = data.get("next_rest_url")
        if not url:
            break
    return parse_tribe_pages(pages)


def _tribe_time(date_str):
    """'2026-07-31 11:00:00' -> ('Fri Jul 31', '11:00am')"""
    dt = datetime.strptime(date_str, "%Y-%m-%d %H:%M:%S")
    return dt.strftime("%a %b %-d"), dt.strftime("%-I:%M%p").lower()


def parse_tribe_pages(pages):
    """Collapse Tribe API pages into one line per unique event."""
    events = OrderedDict()
    for page in pages:
        for event in page.get("events", []):
            venue = event.get("venue") or {}
            city = venue.get("city", "")
            if not is_south_shore(city):
                continue

            title = html.unescape(event.get("title", "")).strip()
            venue_name = html.unescape(venue.get("venue", "")).strip()
            key = (title.lower(), venue_name.lower())

            day, time = _tribe_time(event["start_date"])
            when = day if event.get("all_day") else f"{day} {time}"
            _, end_time = _tribe_time(event["end_date"])
            if not event.get("all_day") and end_time != time:
                when += f"-{end_time}"

            if key in events:
                events[key]["dates"].append(when)
                continue

            categories = ", ".join(
                html.unescape(c["name"]) for c in event.get("categories", [])
            )
            description_soup = BeautifulSoup(
                event.get("description", ""), "html.parser"
            )
            # Descriptions embed the plugin's own schedule markup; drop it.
            for element in description_soup.select('[class*="tribe-events"]'):
                element.decompose()
            description = description_soup.get_text(" ", strip=True)
            if len(description) > 160:
                description = description[:160] + "..."

            events[key] = {
                "title": title,
                "venue": venue_name,
                "city": city,
                "categories": categories,
                "description": description,
                "dates": [when],
            }

    return "\n".join(_format_event(e) for e in events.values())


# --- Tahoe Daily Tribune calendar (tahoe.com) ------------------------------
#
# JSON feed of HTML snippets covering the whole lake. The full event title is
# in sort_key ('date|?|?|datetime|Title|index'); the visible .title text is
# truncated by the site.

TAHOE_COM_URL = (
    "https://tahoe.com/content-embed/get-content"
    "?s=all&type=event&cb=1743481352&start={start}&end={end}"
)


async def fetch_tahoe_com_events():
    start, end = _date_window()
    response = await http_client.get(TAHOE_COM_URL.format(start=start, end=end))
    response.raise_for_status()
    return parse_tahoe_com(response.text)


def parse_tahoe_com(raw_json):
    """Collapse tahoe.com feed rows into one line per unique event."""
    data = json.loads(raw_json)
    events = OrderedDict()
    for row in data.get("rows", []):
        soup = BeautifulSoup(row.get("content", ""), "html.parser")

        def text_of(selector):
            element = soup.select_one(selector)
            return element.get_text(" ", strip=True) if element else ""

        city = text_of(".subdestination")
        if not is_south_shore(city):
            continue

        sort_parts = (row.get("sort_key") or "").split("|")
        title = sort_parts[4].strip() if len(sort_parts) > 4 else ""
        title = title or text_of(".title")
        venue = text_of(".business")
        when = text_of(".event-date")
        if not when and sort_parts:
            try:
                when = datetime.strptime(sort_parts[0], "%Y-%m-%d").strftime(
                    "%A, %B %-d"
                )
            except ValueError:
                when = sort_parts[0]

        key = (title.lower(), venue.lower())
        if key in events:
            if when not in events[key]["dates"]:
                events[key]["dates"].append(when)
        else:
            events[key] = {
                "title": title,
                "venue": venue,
                "city": city,
                "categories": "",
                "description": "",
                "dates": [when],
            }

    return "\n".join(_format_event(e) for e in events.values())


# --- Shared formatting -----------------------------------------------------


def _format_event(event):
    line = f"{event['dates'][0]} | {event['title']}"
    if event["venue"]:
        line += f" | {event['venue']}"
    if event["city"]:
        line += f", {event['city']}"
    if len(event["dates"]) > 1:
        line += f" | repeats: {'; '.join(event['dates'][1:6])}"
        if len(event["dates"]) > 6:
            line += f" and {len(event['dates']) - 6} more times"
    if event["categories"]:
        line += f" | {event['categories']}"
    if event["description"]:
        line += f" | {event['description']}"
    return line


# --- CLI for testing -------------------------------------------------------


async def _main():
    import sys

    if "--samples" in sys.argv:
        tribe = parse_tribe_pages(
            [json.load(open("samples/visitlaketahoe-tribe-api.json"))]
        )
        tahoe = parse_tahoe_com(open("samples/tahoe-com-events.json").read())
    else:
        tribe, tahoe = await asyncio.gather(
            fetch_visitlaketahoe_events(), fetch_tahoe_com_events()
        )

    for name, result in [("visitlaketahoe.com", tribe), ("tahoe.com", tahoe)]:
        lines = result.splitlines()
        print(f"===== {name}: {len(lines)} events, {len(result)} chars =====")
        print(result)
        print()


if __name__ == "__main__":
    asyncio.run(_main())
