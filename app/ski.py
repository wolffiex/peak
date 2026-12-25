"""Ski module: Kirkwood, Waterhouse Peak and the drive to them.

Before noon the reports prepare for skiing today. From noon on they look ahead
to tomorrow. Safety facts (avalanche danger, chain controls, closures) come
straight from the source data, and the model writes the text around them.
"""

import asyncio
import html
import json
import re
import traceback
from datetime import date, datetime, timedelta

import markdown
from bs4 import BeautifulSoup
from fastapi import Request
from fastapi.responses import HTMLResponse

from .api import call_anthropic_api
from .cache import cached
from .http_client import http_client
from .prompts import get_standard_system_prompt
from .roads import TRAFFIC_CAMERAS
from .utils import LOCAL_TIMEZONE, localize_time

CACHE_SECONDS = 600

EVENTS_URL = "https://www.kirkwood.com/"  # has an Upcoming Events section
SNOW_REPORT_URL = "https://www.kirkwood.com/the-mountain/mountain-conditions/snow-and-weather-report.aspx"
TERRAIN_URL = "https://www.kirkwood.com/the-mountain/mountain-conditions/terrain-and-lift-status.aspx"

SAC_PRODUCT_URL = (
    "https://api.avalanche.org/v2/public/product?type={type}&center_id=SAC&zone_id=2458"
)

NWS_URL = "https://api.weather.gov/gridpoints/{grid}/forecast"
KIRKWOOD_GRID = "STO/91,63"  # mid-mountain, 8,268 ft
WATERHOUSE_GRID = "REV/33,74"  # upper mountain, 8,524 ft
LUTHER_PASS_GRID = "REV/34,74"  # near the pass, 7,799 ft

CHAIN_CONTROL_URL = "https://cwwp2.dot.ca.gov/data/d{n}/cc/ccStatusD{n:02}.json"
LANE_CLOSURE_URL = "https://cwwp2.dot.ca.gov/data/d{n}/lcs/lcsStatusD{n:02}.json"
ROAD_TEXT_URL = "https://roads.dot.ca.gov/roadscell.php?roadnumber={road}"

# ---------------------------------------------------------------- cameras

ROAD_CAMERA_NAMES = [
    "US-50 at Ski Run",
    "US-50 at Hwy 89",
    "US-50 at Pioneer Trail",
    "US-50 at Meyers",
]
ROAD_CAMERAS = [
    camera
    for name in ROAD_CAMERA_NAMES
    for camera in TRAFFIC_CAMERAS
    if camera["name"] == name
]

KIRKWOOD_CAMERAS = [
    {
        "name": "Cornice Cam",
        "url": "https://player.brownrice.com/snapshot/kirkwoodcornice",
        "stream": "https://live5.brownrice.com:444/kirkwoodcornice/kirkwoodcornice.stream/main_playlist.m3u8",
        "description": "Base of chairs 5 and 6",
    },
    {
        "name": "Red Cliffs Cam",
        "url": "https://player.brownrice.com/snapshot/kirkwoodredcliffs",
        "stream": "https://live7.brownrice.com:444/kirkwoodredcliffs/kirkwoodredcliffs.stream/main_playlist.m3u8",
        "description": "Base lodge and upper mountain",
    },
    {
        "name": "Snow Stake",
        "url": "https://player.brownrice.com/snapshot/kirkwoodsnowstake",
        "stream": "https://live9.brownrice.com:444/kirkwoodsnowstake/kirkwoodsnowstake.stream/main_playlist.m3u8",
        "description": "Snow depth stake",
    },
]

# ----------------------------------------------------------------- prompts

MORNING_PROMPT = """
It is {today}, before noon. This report is for skiing TODAY, {target}.
"""

EVENING_PROMPT = """
It is {today}, noon or later. This report looks ahead to skiing TOMORROW, {target}.
Lift status, snow reports and road conditions in the data are from today. Call them
the latest available. Never present them as tomorrow's conditions.
Tonight's snow has not fallen yet. Write "is forecast", not "had" or "fell".
"""

KIRKWOOD_PROMPT = """
Write a short Kirkwood ski report for the day named above. Sound like a stoked friend who
knows the mountain and is honest about bad days.

Reply with exactly these five lines, in plain text without Markdown:
STOKE: one whole number from 1 to 5
WHY: the reason for the rating, punchy, 12 words at most
SKI: what the snow will be like that day and which kind of terrain will ski well, 2 sentences
WEATHER: sky, temperature, wind and inches of new snow forecast for the day, 1 or 2 sentences. If "big_snow_after" lists anything, add 1 sentence naming those days or nights.
PICKS: 2 or 3 run names copied exactly from the groomed list, separated by commas

Stoke scale:
5 = all-time: 10 inches or more of fresh snow, gusts under 30 mph, and clear enough to see. Rare.
4 = great: 4 inches or more of fresh snow, or fresh grooming under a clear sky. Gusts under 40 mph.
3 = good, with a catch, such as wind, old snow or poor visibility.
2 = meh: hard or wet snow, or strong wind with little fresh snow.
1 = skip it: rain, a closed resort, or a storm with no realistic skiing.
Fresh snow is what fell in the last 24 hours or is forecast to fall before or during the day.
Gusts of 45 mph or more limit the rating to 3, however much it snows.

Rules:
- Use only the data below, and leave out anything it does not cover. Do not mention missing data.
- Give each snowfall amount with its own period. Do not add amounts together.
- Forecast snow has not fallen yet.
- Recent snow and base depth are shown above your text, so do not repeat those numbers or call
  the base deep or thin.
- For a report about tomorrow, SKI is about the snow after what is forecast to fall by then. Today's
  grooming and today's snow surface will have changed, so do not describe them as tomorrow's.
- Say that wind could put upper lifts on hold, never that it will.
- Do not mention untracked snow or stashes.
- When the high is 32 or lower, snow stays cold and dry: never say that it softens. Heavy new snow
  covers earlier grooming.
- If the data says that no lifts are running, WHY and SKI must say so and must not describe skiing.
- With gusts of 40 mph or more, give the gust speed in WEATHER and mention possible lift holds.
- Otherwise mention lifts only if the data lists one that is down.
- Name days by weekday. Do not mention holidays.
- Use 90 words at most in total. No emoji.
"""

ROADS_PROMPT = """
Describe the drive from South Lake Tahoe to Kirkwood for the day named above: US 50 to Meyers,
SR 89 over Luther Pass, then SR 88 over Carson Pass. Sound like a friend who drives it all the time.

Write 2 to 4 plain sentences, 70 words at most, no Markdown and no emoji. Go through the route in
order: Luther Pass, then Carson Pass, with the weather and the road to expect on each. Finish with
when to leave or what to bring, if the weather or roadwork makes that matter.

Rules:
- Use only the data below. Do not mention sources, forecasters or missing data.
- "road_status_now" is already printed above your text, so do not repeat or quote it. If it says
  that something may be required or closed, never say that it is required or closed.
- Never call a road or pass open, clear, fine, good, easy, straightforward or manageable. Describe
  the weather there instead. Do not name places to check.
- Give the inches of new snow forecast for each pass on that day, if any. Leave out nights.
- You may say to be ready for chains when snow is forecast. Do not say that a control or closure
  will or will not happen.
- Kirkwood's forecast also stands for Carson Pass. Do not give elevations.
- Give gusts of 40 mph or more. Name days by weekday. Do not mention holidays.
"""

WATERHOUSE_PROMPT = """
Write a backcountry briefing on Waterhouse Peak for the day named above, combining the
avalanche forecast, the mountain weather and these facts.

Facts about Waterhouse Peak:
- The summit is about 9,490 ft. The start is Luther Pass on SR 89, about 7,730 ft.
- Park in the pullouts, clear of the tow-away zones. Cross the meadow to the southwest, then climb.
- The usual runs face north, between NW and NE, and are treed nearly to the top. There is also
  a mellow east slope on the south peak.
- Hazards: a steep, treeless gully on the north peaklet, a steep bowl, cornices and wind-loaded
  slopes at the summit ridge, small steep rolls among the trees, and tree wells.
- Sierra Avalanche Center's reports from this peak class about 8,970 ft as below treeline and the
  slopes just under the summit as near treeline.
- Ski guides describe the peak as mostly under 30 degrees with little avalanche danger. The avalanche
  record disagrees. In January 2021 a snowboarder triggered a slab up to 4 ft deep and 150 ft wide
  on an east-facing, 35 to 38 degree slope at 8,970 ft, among dense trees. Slabs also released here in
  April 2019 (north) and February 2023 (northeast).

Requirements:
- Be sober and factual. This overrides any instruction to sound casual or enthusiastic.
- State the danger rating for the day as published. Do not soften it or explain it away.
- Say which avalanche problems match this peak's aspects and treeline bands, and where on the peak.
- Say that the forecast warns or advises something only if its text does. It does not mention this
  peak. If you mention a past avalanche here, present it only as history. Do not say that it
  matches the current problems or that the forecast covers it.
- The NOAA forecast is for the upper mountain at the elevation given, not for the summit.
- Never call the peak, a route or a slope safe, and do not say or imply that trees or low angles
  remove the danger. Do not tell the reader to go or not to go.
- If the avalanche forecast is unavailable, begin by saying so. If it has expired, or was issued
  before the day of this report, begin with when it was issued, then write "Its avalanche problems
  describe" and the weekday it was issued, and that a new forecast usually comes out by 7 AM.
- Use either NOAA or Sierra Avalanche Center for each weather number, and say which.
- Include the wind, new snow and temperature that matter to the snowpack.

Use only the data provided. Do not add claims about the snow, terrain or roads that it does not make.
Give each number with the day or night and the place that the data gives it for. Do not add up
or merge snowfall from different periods. Do not say that forecast snow has already fallen.
Name days by weekday, not by holiday.
If the forecast has gusts of 30 mph or more, do not call that day or its weather calm, quiet, mild,
pleasant or easy. Give the gust speed.
Do not give phone numbers, web addresses or other places to check unless they are in the data.
If a source is marked UNAVAILABLE, say that it is unavailable and do not guess what it would say.
Write 120 to 180 words of Markdown: short paragraphs or a few bullets, no headings, no emoji.
"""


# --------------------------------------------------------------------- day


def ski_day(now):
    """Return the report's mode and target date for an aware datetime."""
    local = localize_time(now)
    if local.hour < 12:
        return "morning", local.date()
    return "evening", local.date() + timedelta(days=1)


def _now():
    return datetime.now(LOCAL_TIMEZONE)


def _format_date(day):
    return day.strftime("%A, %B %-d")


def _format_time(time_obj):
    return localize_time(time_obj).strftime("%a %b %-d, %-I:%M %p")


# ----------------------------------------------------------------- sources


async def _load(name, source):
    """Await a source, or return None if it can't be fetched or parsed."""
    try:
        return await source
    except Exception as e:
        print(f"[SKI] {name} unavailable: {type(e).__name__}: {e}")
        return None


async def _get(url):
    response = await http_client.get(url, timeout=20)
    response.raise_for_status()
    return response


def _plain_text(source_html):
    text = BeautifulSoup(source_html or "", "html.parser").get_text(" ")
    return " ".join(text.split())


BIG_SNOW_INCHES = 6


async def get_forecast(grid, target, outlook=False):
    """NOAA forecast periods from now through the target day and its night.

    With outlook, also the later periods that could bring big snow.
    """
    forecast = (await _get(NWS_URL.format(grid=grid))).json()["properties"]
    periods = []
    big_snow_after = []
    covers_target = False
    for period in forecast["periods"]:
        start = datetime.fromisoformat(period["startTime"])
        if datetime.fromisoformat(period["endTime"]) < _now():
            continue
        covers_target = covers_target or start.date() == target
        # A period that starts after midnight belongs to the night before
        is_overnight = not period["isDaytime"] and start.hour < 12
        day = _format_date(start.date() - timedelta(days=is_overnight))
        entry = {
            "when": day if period["isDaytime"] else f"Night of {day}",
            "forecast": period["detailedForecast"],
        }
        if start.date() <= target:
            periods.append(entry)
        else:
            inches = re.search(r"\d+ to (\d+) inches", entry["forecast"])
            if inches and int(inches[1]) >= BIG_SNOW_INCHES:
                big_snow_after.append(entry)
    if not covers_target:
        raise ValueError(f"forecast does not reach {target}")
    feet = round(forecast["elevation"]["value"] * 3.28084)
    result = {"elevation_ft": feet, "periods": periods}
    return {**result, "big_snow_after": big_snow_after} if outlook else result


def _embedded_json(page, name):
    """Read the last JSON value assigned to a script variable in a page."""
    _, found, rest = page.rpartition(f"{name} = ")
    if not found:
        raise ValueError(f"{name} not in page")
    return json.JSONDecoder().raw_decode(rest)[0]


async def get_snow_report():
    report = _embedded_json((await _get(SNOW_REPORT_URL)).text, "FR.snowReportData")
    fields = {
        "overnight_inches": "OvernightSnowfall",
        "24_hour_inches": "TwentyFourHourSnowfall",
        "48_hour_inches": "FortyEightHourSnowfall",
        "7_day_inches": "SevenDaySnowfall",
        "base_depth_inches": "BaseDepth",
        "season_inches": "CurrentSeason",
    }
    return {
        "updated": report["LastUpdatedText"],
        "surface": report["OverallSnowConditions"],
        **{name: report[field]["Inches"] for name, field in fields.items()},
    }


async def get_terrain():
    """Groomed runs by area, and any chairlifts that are down in lift hours."""
    feed = _embedded_json((await _get(TERRAIN_URL)).text, "FR.TerrainStatusFeed")
    grooming = {}
    for area in feed["GroomingAreas"]:
        runs = [
            {"name": trail["Name"], "difficulty": trail["Difficulty"]}
            for trail in area["Trails"]
            if trail["IsGroomed"]
        ]
        if runs and area["Name"] != "Cross Country Center":
            grooming[area["Name"]] = runs

    # "Closed" outside a lift's hours only means that it isn't running yet, or is
    # done for the day
    now = f"{_now():%H:%M}"
    chairs = [
        lift
        for lift in feed["Lifts"]
        if lift["Type"] != "conveyor"
        and now < (lift["CloseTime"] or "16:00")
        and (lift["Status"] != "Closed" or now >= (lift["OpenTime"] or "09:00"))
    ]
    down = [c for c in chairs if c["Status"] not in ("Open", "Scheduled")]
    return {
        "grooming": grooming,
        "lifts_down": [f"{c['Name']}: {c['Status']}" for c in down],
        "all_lifts_down": bool(down) and len(down) == len(chairs),
    }


# Longer events are season-long programs rather than special events
MAX_EVENT_LENGTH = timedelta(days=14)


async def get_events(target):
    """Special events from the target day through the week after it."""
    soup = BeautifulSoup((await _get(EVENTS_URL)).text, "html.parser")
    events = {}
    for item in soup.select(".event_widget__event"):
        date_text, title, details = (
            _plain_text(str(item.select_one(f".event_widget__event__{part}") or ""))
            for part in ("date", "body", "description")
        )
        # For example "Thursday: Dec 31, 2026 - Dec 31, 2026"
        dates = re.findall(r"[A-Z][a-z]{2} \d{2}, \d{4}", date_text)
        if len(dates) != 2 or not title:
            continue
        start, end = (datetime.strptime(d, "%b %d, %Y").date() for d in dates)
        if (
            end < target
            or start > target + timedelta(days=7)
            or end - start > MAX_EVENT_LENGTH
        ):
            continue
        when = f"{start:%a %b %-d}"
        if end != start:
            when += f" to {end:%a %b %-d}"
        events[title, start] = {"when": when, "title": title, "details": details}
    return [events[key] for key in sorted(events, key=lambda key: key[1])]


BANDS = {
    "upper": "Above treeline",
    "middle": "Near treeline",
    "lower": "Below treeline",
}
DANGER = {1: "Low", 2: "Moderate", 3: "Considerable", 4: "High", 5: "Extreme"}


async def _get_sac_product(product_type):
    product = (await _get(SAC_PRODUCT_URL.format(type=product_type))).json()
    if not product["published_time"]:
        return None
    return product


async def get_avalanche_forecast():
    product = await _get_sac_product("forecast")
    if not product:
        raise ValueError("no forecast published")
    issued = datetime.fromisoformat(product["published_time"])
    expires = datetime.fromisoformat(product["expires_time"])
    issue_date = localize_time(issued).date()
    ratings = {rating["valid_day"]: rating for rating in product["danger"]}

    # The product rates its issue date and the day after. Attach real dates,
    # so an old product is never read as today's.
    days = []
    for valid_day, offset in (("current", 0), ("tomorrow", 1)):
        rating = ratings.get(valid_day, {})
        day = issue_date + timedelta(days=offset)
        days.append(
            {
                "date": day.isoformat(),
                "label": day.strftime("%a %b %-d"),
                "bands": [
                    {
                        "band": label,
                        "level": rating.get(band),
                        "danger": DANGER.get(rating.get(band), "No rating"),
                    }
                    for band, label in BANDS.items()
                ],
            }
        )

    return {
        "issued": _format_time(issued),
        "issue_date": issue_date.isoformat(),
        "expires": _format_time(expires),
        "expired": expires <= _now(),
        "days": days,
        "bottom_line": _plain_text(product["bottom_line"]),
        "discussion": _plain_text(product["hazard_discussion"]),
        "problems": [
            {
                "name": problem["name"],
                "likelihood": problem["likelihood"],
                "size": problem["size"],
                "where": [_describe_location(loc) for loc in problem["location"]],
                "discussion": _plain_text(problem["discussion"]),
            }
            for problem in product["forecast_avalanche_problems"]
        ],
    }


def _describe_location(location):
    """Turn "north upper" into "north, above treeline"."""
    aspect, _, band = location.rpartition(" ")
    return f"{aspect}, {BANDS.get(band, band).lower()}"


async def get_avalanche_warning():
    """The warning in effect, or an empty dict if there is none."""
    product = await _get_sac_product("warning")
    if not product:
        return {}
    expires = product["expires_time"] and datetime.fromisoformat(
        product["expires_time"]
    )
    if expires and expires <= _now():
        return {}
    return {
        "issued": _format_time(datetime.fromisoformat(product["published_time"])),
        "expires": _format_time(expires) if expires else "not given",
        "text": _plain_text(
            product.get("bottom_line") or product.get("hazard_discussion")
        ),
    }


async def get_mountain_weather():
    """Sierra Avalanche Center's weather discussion and forecast table."""
    product = await _get_sac_product("weather")
    if not product:
        raise ValueError("no weather published")
    table = product["weather_data"][0]
    headings = [column["heading"] for column in table["columns"][0]]
    return {
        "issued": _format_time(datetime.fromisoformat(product["published_time"])),
        "discussion": _plain_text(product["weather_discussion"]),
        "table": {
            row["heading"]: {
                heading: cell["value"] for heading, cell in zip(headings, cells)
            }
            for row, cells in zip(table["rows"], table["data"])
        },
    }


# The drive in order. "signs" are the chain-control signs on each leg, by their
# index in the Caltrans feed; US 50 has none between South Lake Tahoe and Meyers.
# "places" give the approximate mile of names in the Caltrans text notices, in
# the direction of "span", the part of the highway that the drive uses.
ROUTE = [
    {
        "where": "on US 50",
        "road": "50",
        "signs": [],
        "span": (70.6, 81),
        "places": {
            r"Sacramento": 0,
            r"Placerville": 18,
            r"Camino": 24,
            r"Pollock Pines|Sly Park": 31,
            r"Fresh Pond": 34,
            r"Riverton|Ice House": 39,
            r"Kyburz": 49,
            r"Strawberry": 58,
            r"Twin Bridges": 60,
            r"Echo Summit": 67,
            r"Meyers|(?:Jct of )?SR 89": 70.6,
            r"South Lake Tahoe": 76,
            r"State ?line|Nevada State Line": 80.5,
        },
    },
    {
        "where": "over Luther Pass",
        "road": "89",
        "signs": [
            "3-ED-89-5.8-S-236",
            "3-ALP-89-23.6-N-237",
            "10-ALP-89-23.9-S-002S",
            "10-ALP-89-21.6-N-02N",
        ],
        "span": (21.5, 32.6),
        "places": {
            r"US 395": 0,
            r"Monitor Pass": 10,
            r"Markleeville|SR 4\b": 15,
            r"east Jct of SR 88|Woodfords": 21,
            r"Pickett'?s|(?:west )?(?:Jct of )?SR 88": 21.5,
            r"Luther Pass|Alpine/El Dorado|El Dorado/Alpine": 24,
            r"Christmas Valley": 30,
            r"north Jct of US 50|South Lake Tahoe": 36,
            r"Meyers|(?:south )?(?:Jct of )?US 50": 32.6,
            r"Camp Richardson": 37,
            r"Emerald Bay": 39,
            r"Bliss": 43,
            r"Tahoma": 51,
            r"Tahoe City": 60,
            r"Truckee": 74,
        },
    },
    {
        "where": "over Carson Pass",
        "road": "88",
        "signs": [
            "10-ALP-88-12.9-W-16W",
            "10-ALP-88-13.4-E-16E",
            "10-ALP-88-8.1-W-15W",
            "10-ALP-88-8.11-W-2",
            "10-ALP-88-1.9-E-1",
            "10-ALP-88-0.1-E-14E",
            "10-AMA-88-71.3-E-13E",
        ],
        "span": (0, 13.2),
        "places": {
            r"Jackson": -57,
            r"Pine Grove": -48,
            r"Pioneer": -42,
            r"Dew ?drop": -33,
            r"Cook'?s Station": -30,
            r"Ham'?s Station": -26,
            r"Peddler": -19,
            r"Iron M(?:ountain|t)": -12,
            r"Silver Lake": -6,
            r"Carson Spur": -2,
            r"Kirkwood|Amador/Alpine|Alpine/Amador": 0,
            r"Caples": 2,
            r"Carson Pass": 5,
            r"Red Lake": 7,
            r"Hope Valley": 12,
            r"east Jct of SR 89|Woodfords": 19,
            r"Pickett'?s|(?:west )?(?:Jct of )?SR 89": 13.2,
            r"Nevada State Line": 25,
        },
    },
]

# Road status levels. The feed's names for them, and the headline for each.
OPEN, CLOSED = 0, 4
FEED_LEVELS = {"R-0": OPEN, "R-1": 1, "R-2": 2, "R-3": 3, "ROAD CLOSED": CLOSED}
HEADLINES = {
    1: "Chains or snow tires required {where}",
    2: "Chains required {where}, except 4WD with snow tires",
    3: "Chains required on all vehicles {where}",
    CLOSED: "Road closed {where}",
}

# Caltrans rewrites the feed every minute. An older one may miss new controls.
MAX_CHAIN_FEED_AGE = timedelta(hours=2)

# Areas that contain the route: (south, north, west, east)
ROUTE_BOUNDS = {
    "US-50": (38.84, 38.97, -120.03, -119.93),
    "SR-89": (38.77, 38.86, -120.03, -119.91),
    "SR-88": (38.68, 38.79, -120.09, -119.915),
}


async def get_chain_signs(district):
    """Status level by sign index for a Caltrans district's working signs."""
    feed = (await _get(CHAIN_CONTROL_URL.format(n=district))).json()
    oldest = f"{_now() - MAX_CHAIN_FEED_AGE:%Y-%m-%d %H:%M:%S}"
    levels = {}
    for item in feed["data"]:
        sign = item["cc"]
        recorded = sign["recordTimestamp"]
        updated = f"{recorded['recordDate']} {recorded['recordTime']}"
        if updated < oldest:
            raise ValueError(f"feed is out of date: {updated}")
        level = FEED_LEVELS.get(sign["statusData"]["status"])
        if sign["inService"] == "true" and level is not None:
            levels[sign["index"]] = level
    return levels


def _on_leg(leg, text):
    """True if the places named in a notice overlap the leg's span."""
    names = "|".join(f"(?P<p{i}>{name})" for i, name in enumerate(leg["places"]))
    offset = r"(?:(?P<miles>\d*\.?\d+) mi\w* (?P<way>north|south|east|west) of )?"
    miles = list(leg["places"].values())
    spots = []
    for match in re.finditer(f"{offset}(?:the )?(?:{names})", text, re.IGNORECASE):
        spot = next(m for i, m in enumerate(miles) if match[f"p{i}"])
        if match["miles"]:
            sign = 1 if match["way"].lower() in ("north", "east") else -1
            spot += sign * float(match["miles"])
        spots.append(spot)
    if not spots:
        return False
    start, end = leg["span"]
    if min(spots) == max(spots):
        return start <= spots[0] <= end
    return min(spots) < end and max(spots) > start


def _notice_level(text):
    """Status level of a Caltrans text notice."""
    text = re.sub(r"(lane|shoulder|ramp)s? (is |are )?closed", "", text.lower())
    if "closed" in text:
        return CLOSED
    if "chains or snow tires" in text:
        return 1
    if "chains are required" in text:
        return 2 if "except" in text else 3
    return OPEN


async def get_road_notices(leg):
    """Notices for a leg of the drive from the Caltrans road conditions page."""
    page = (await _get(ROAD_TEXT_URL.format(road=leg["road"]))).text
    paragraphs = BeautifulSoup(page, "html.parser").find("h3").find_next_siblings("p")
    texts = []
    for paragraph in paragraphs:
        for heading in paragraph.find_all("strong"):
            heading.extract()
        texts.append(" ".join(paragraph.get_text(" ").split()))
    if not any(texts):
        raise ValueError("no conditions in page")
    return [text for text in texts if _on_leg(leg, text)]


def road_headline(leg_levels, mode):
    """Headline and status for the drive.

    leg_levels has the levels that each source reports for each leg of ROUTE.
    The most cautious one counts. It is only a "may be" if the sources disagree.
    """
    found = {}
    unknown = []
    for leg, levels in zip(ROUTE, leg_levels):
        if not levels:
            unknown.append(leg["where"])
            continue
        level = max(levels)
        if level == OPEN:
            continue
        # Differing chain levels still agree that chains are required
        agreed = min(levels) > OPEN and (level != CLOSED or min(levels) == CLOSED)
        if agreed:
            headline = HEADLINES[level]
        elif level == CLOSED:
            headline = "Road may be closed {where}"
        else:
            headline = "Chains may be required {where}, so carry them"
        found.setdefault((level, headline), []).append(leg["where"])

    parts = [
        headline.format(where=" and ".join(where).replace("and over ", "and "))
        for (_, headline), where in sorted(found.items(), reverse=True)
    ]
    status = "open"
    if found:
        status = "closed" if max(found)[0] == CLOSED else "chains"
    elif unknown:
        status = "unknown"
    if len(unknown) == len(ROUTE):
        return "Couldn't check road status", status
    if unknown:
        where = " and ".join(unknown).replace("and over ", "and ")
        parts.append(f"Couldn't check road status {where}")
    headline = ". ".join(parts or ["Open, no chain controls"])
    if mode == "evening" and status != "unknown":
        headline = f"Right now: {headline[0].lower()}{headline[1:]}"
    return headline, status


async def get_lane_closures(district, target):
    """Lane closures on the route, from now through the target day."""
    feed = (await _get(LANE_CLOSURE_URL.format(n=district))).json()
    now = _now().timestamp()
    end_of_target = LOCAL_TIMEZONE.localize(
        datetime.combine(target + timedelta(days=1), datetime.min.time())
    ).timestamp()
    closures = []
    for item in feed["data"]:
        begin = item["lcs"]["location"]["begin"]
        end = item["lcs"]["location"]["end"]
        closure = item["lcs"]["closure"]
        times = closure["closureTimestamp"]
        # Caltrans radio codes: 1097 = started, 1098 = finished, 1022 = cancelled
        if (
            not _on_route(begin, end)
            or closure["code1098"]["isCode1098"] == "true"
            or closure["code1022"]["isCode1022"] == "true"
            or float(times["closureStartEpoch"]) >= end_of_target
            or float(times["closureEndEpoch"]) < now
        ):
            continue
        started = closure["code1097"]["isCode1097"] == "true"
        ends = (
            "no end date"
            if times["isClosureEndIndefinite"] == "true"
            else _format_epoch(times["closureEndEpoch"])
        )
        closures.append(
            {
                "road": begin["beginRoute"],
                "closes_road_now": closure["typeOfClosure"] == "Full"
                and closure["facility"] in ("Mainline", "Conventional Hwy")
                and (started or float(times["closureStartEpoch"]) <= now),
                "where": f"{begin['beginLocationName']} to {end['endLocationName']}",
                "type": closure["typeOfClosure"],
                "work": closure["typeOfWork"],
                "state": "In progress" if started else "Scheduled",
                "from": _format_epoch(times["closureStartEpoch"]),
                "to": ends,
            }
        )
    return closures


def _format_epoch(epoch):
    return _format_time(datetime.fromtimestamp(float(epoch), LOCAL_TIMEZONE))


def _on_route(begin, end):
    """True if a closure's extent overlaps the route's area on its highway."""
    bounds = ROUTE_BOUNDS.get(begin["beginRoute"])
    if not bounds:
        return False
    south, north, west, east = bounds
    lats = [float(begin["beginLatitude"]), float(end["endLatitude"])]
    lons = [float(begin["beginLongitude"]), float(end["endLongitude"])]
    return (
        min(lats) <= north
        and max(lats) >= south
        and min(lons) <= east
        and max(lons) >= west
    )


# ----------------------------------------------------------------- reports


class SummaryFailed(Exception):
    """The model call failed. Carries the source data so it can still be shown."""

    def __init__(self, data):
        super().__init__("Could not write the summary")
        self.data = data


async def _summarize(mode, target_iso, prompt, data):
    """Return the model's text about the data."""
    target = date.fromisoformat(target_iso)
    today = target if mode == "morning" else target - timedelta(days=1)
    day_prompt = MORNING_PROMPT if mode == "morning" else EVENING_PROMPT
    content = "\n".join(
        [
            day_prompt.format(today=_format_date(today), target=_format_date(target)),
            prompt,
            "Data:",
            json.dumps(data, ensure_ascii=False),
        ]
    )
    response = await call_anthropic_api(
        model="claude-sonnet-4-6",
        system=get_standard_system_prompt(),
        messages=[{"role": "user", "content": content}],
        max_tokens=800,
        temperature=0.2,
    )
    return response.content[0].text


def _available(data):
    """The sources that loaded. Raises if none did."""
    loaded = {name: value for name, value in data.items() if value}
    if not loaded:
        raise ValueError("no source data")
    return loaded


def parse_kirkwood_text(text, grooming):
    """Split the model's labeled lines into the card's fields."""
    text = re.sub(r"[*#`]", "", text)
    labels = "STOKE|WHY|SKI|WEATHER|PICKS"
    parts = re.split(rf"^\s*({labels})\s*:", text, flags=re.MULTILINE)
    fields = {
        label.lower(): value.strip() for label, value in zip(parts[1::2], parts[2::2])
    }
    if not fields.get("ski") and not fields.get("weather"):
        return {"ski": text.strip()}
    rating = re.match(r"[1-5](?![\d])", fields.get("stoke", ""))
    fields["stoke"] = int(rating[0]) if rating else None
    runs = {run["name"] for area in grooming.values() for run in area}
    picks = [name.strip(" .") for name in fields.get("picks", "").split(",")]
    fields["picks"] = [name for name in picks if name in runs]
    return fields


def _day_key(mode, target_iso):
    return f"{mode}:{target_iso}"


@cached(CACHE_SECONDS, key=_day_key)
async def get_kirkwood_card(mode, target_iso):
    target = date.fromisoformat(target_iso)
    snow, terrain, forecast, events = await asyncio.gather(
        _load("Kirkwood snow report", get_snow_report()),
        _load("Kirkwood terrain", get_terrain()),
        _load("Kirkwood forecast", get_forecast(KIRKWOOD_GRID, target, outlook=True)),
        _load("Kirkwood events", get_events(target)),
    )
    terrain = terrain or {"grooming": {}, "lifts_down": [], "all_lifts_down": False}
    data = {"snow": snow, "events": events, **terrain}
    sources = {
        "snow_report": snow,
        "forecast": forecast,
        "groomed_runs_today": terrain["grooming"],
        "lifts_down_today": "No lifts are running."
        if terrain["all_lifts_down"]
        else terrain["lifts_down"],
    }
    try:
        text = await _summarize(mode, target_iso, KIRKWOOD_PROMPT, _available(sources))
    except Exception as e:
        raise SummaryFailed(data) from e
    fields = parse_kirkwood_text(text, terrain["grooming"])
    if not snow and not terrain["grooming"]:
        # Without snow data there is nothing to base a rating or ski advice on
        fields = {"weather": fields.get("weather")}
    elif terrain["all_lifts_down"] and mode == "morning":
        fields["stoke"] = 1
    return {**data, **fields}


@cached(CACHE_SECONDS, key=_day_key)
async def get_waterhouse_report(mode, target_iso):
    target = date.fromisoformat(target_iso)
    avalanche, warning, weather, forecast = await asyncio.gather(
        _load("Avalanche forecast", get_avalanche_forecast()),
        _load("Avalanche warning", get_avalanche_warning()),
        _load("Mountain weather", get_mountain_weather()),
        _load("Waterhouse forecast", get_forecast(WATERHOUSE_GRID, target)),
    )
    data = {
        "avalanche_forecast": avalanche,
        "avalanche_warning": warning,
        "mountain_weather": weather,
        "noaa_forecast": forecast,
    }
    sources = {
        name: "UNAVAILABLE" if value is None else value for name, value in data.items()
    }
    try:
        report = await _summarize(mode, target_iso, WATERHOUSE_PROMPT, sources)
    except Exception as e:
        raise SummaryFailed(data) from e
    return {**data, "report": report}


@cached(CACHE_SECONDS, key=_day_key)
async def get_roads_card(mode, target_iso):
    target = date.fromisoformat(target_iso)
    (
        signs3,
        signs10,
        closures3,
        closures10,
        luther,
        kirkwood,
        *notices,
    ) = await asyncio.gather(
        _load("District 3 chain controls", get_chain_signs(3)),
        _load("District 10 chain controls", get_chain_signs(10)),
        _load("District 3 lane closures", get_lane_closures(3, target)),
        _load("District 10 lane closures", get_lane_closures(10, target)),
        _load("Luther Pass forecast", get_forecast(LUTHER_PASS_GRID, target)),
        _load("Kirkwood forecast", get_forecast(KIRKWOOD_GRID, target)),
        *(_load(f"Highway {leg['road']}", get_road_notices(leg)) for leg in ROUTE),
    )
    signs = {**(signs3 or {}), **(signs10 or {})}
    closures = (closures3 or []) + (closures10 or [])
    leg_levels = []
    for leg, texts in zip(ROUTE, notices):
        on_signs = [signs[i] for i in leg["signs"] if i in signs]
        levels = [max(on_signs)] if on_signs else []
        if texts is not None:
            levels.append(max(map(_notice_level, texts), default=OPEN))
        if any(c["closes_road_now"] and c["road"][3:] == leg["road"] for c in closures):
            levels.append(CLOSED)
        leg_levels.append(levels)

    headline, status = road_headline(leg_levels, mode)
    data = {"headline": headline, "status": status}
    sources = {
        "luther_pass_forecast": luther,
        "kirkwood_forecast": kirkwood,
        "roadwork": closures,
        "other_notices": [
            text
            for texts in notices
            for text in texts or []
            if _notice_level(text) == OPEN
        ],
    }
    try:
        text = await _summarize(
            mode,
            target_iso,
            ROADS_PROMPT,
            {"road_status_now": headline, **_available(sources)},
        )
    except Exception as e:
        raise SummaryFailed(data) from e
    return {**data, "text": text.strip().removeprefix(headline).lstrip(" .\n")}


def _render_report(text):
    """Convert the model's Markdown to HTML, without raw HTML, links or images."""
    report = markdown.markdown(html.escape(text, quote=False))
    soup = BeautifulSoup(report, "html.parser")
    for tag in soup(["a", "img"]):
        tag.unwrap()
    return str(soup)


def install_routes(app, templates):
    """Install routes to the FastAPI app."""

    @app.get("/ski", response_class=HTMLResponse)
    async def ski_page(request: Request):
        mode, target = ski_day(_now())
        return templates.TemplateResponse(
            "ski.html",
            {
                "request": request,
                "mode": mode,
                "target": _format_date(target),
                "kirkwood_cameras": KIRKWOOD_CAMERAS,
                "road_cameras": ROAD_CAMERAS,
            },
        )

    async def render_card(request, template, get_report):
        mode, target = ski_day(_now())
        try:
            data = await get_report(mode, target.isoformat())
        except SummaryFailed as e:
            print(f"[SKI] No summary for {template}: {e.__cause__!r}")
            data = e.data
        except Exception as e:
            print(f"Error generating {template}: {e}")
            traceback.print_exc()
            return HTMLResponse("<p>Error loading this report.</p>")
        report = data.get("report")
        return templates.TemplateResponse(
            template,
            {
                "request": request,
                **data,
                "mode": mode,
                "target": _format_date(target),
                "target_iso": target.isoformat(),
                "report_html": _render_report(report) if report else None,
            },
        )

    @app.get("/ski/kirkwood", response_class=HTMLResponse)
    async def ski_kirkwood(request: Request):
        return await render_card(request, "ski_kirkwood.html", get_kirkwood_card)

    @app.get("/ski/waterhouse", response_class=HTMLResponse)
    async def ski_waterhouse(request: Request):
        return await render_card(request, "ski_waterhouse.html", get_waterhouse_report)

    @app.get("/ski/roads", response_class=HTMLResponse)
    async def ski_roads(request: Request):
        return await render_card(request, "ski_roads.html", get_roads_card)
