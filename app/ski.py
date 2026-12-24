"""Ski module: Kirkwood, Waterhouse Peak and the roads that lead to them.

Before noon the reports prepare for skiing today. From noon on they look ahead
to tomorrow. Safety facts (avalanche danger, chain controls, lift counts) are
shown straight from the source data, and the model writes the text around them.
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
from .traffic import TRAFFIC_CAMERAS
from .utils import LOCAL_TIMEZONE, localize_time

CACHE_SECONDS = 600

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

RULES_PROMPT = """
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

KIRKWOOD_PROMPT = """
Write a report on skiing at Kirkwood for the day named above.
Cover new snow and base depth, the weather and wind on the mountain, and lifts and terrain
(frontside, backside, Timber Creek and the bowls). Mention strong wind, because it can close
upper lifts, but do not predict that a particular lift will open or close.
Base depth and recent snowfall are separate measurements, so do not explain one by the other.
Lift counts are shown above your text, so do not list lifts one by one.
A lift with status "Scheduled" is due to open. It is not delayed.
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
"""

ROADS_PROMPT = """
Write a report on the drive from South Lake Tahoe to Kirkwood for the day named above:
US 50 to Meyers, SR 89 over Luther Pass, then SR 88 over Carson Pass.
Luther Pass is also the trailhead for Waterhouse Peak.
- If "conflicts" is not empty, begin with it: name the road, say that the Caltrans sources disagree
  and give both versions, using the page's own wording. Do not decide or hint which one is right,
  do not say whether either is current, and do not describe the route as clear or free of controls.
- Otherwise begin with the latest chain controls and closures on the route.
- "no chain controls" does not mean that the road is dry or clear.
- Then give an outlook for the drive on the day named above. Say that it is inferred from the
  weather forecast and is not a Caltrans prediction.
- Give the forecasts for Luther Pass and Kirkwood separately.
- Carson Spur is west of Kirkwood and not on this route. Mention it only if it is restricted.
- Do not predict chain controls or closures.
- Do not call the drive fine, easy or manageable, and do not advise when to travel.
- Do not describe the cameras.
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


async def get_forecast(grid, target):
    """NOAA forecast periods from now through the target day and its night."""
    forecast = (await _get(NWS_URL.format(grid=grid))).json()["properties"]
    periods = []
    covers_target = False
    for period in forecast["periods"]:
        start = datetime.fromisoformat(period["startTime"])
        if start.date() > target or datetime.fromisoformat(period["endTime"]) < _now():
            continue
        covers_target = covers_target or start.date() == target
        # A period that starts after midnight belongs to the night before
        is_overnight = not period["isDaytime"] and start.hour < 12
        day = _format_date(start.date() - timedelta(days=is_overnight))
        periods.append(
            {
                "when": day if period["isDaytime"] else f"Night of {day}",
                "forecast": period["detailedForecast"],
            }
        )
    if not covers_target:
        raise ValueError(f"forecast does not reach {target}")
    feet = round(forecast["elevation"]["value"] * 3.28084)
    return {"elevation_ft": feet, "periods": periods}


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
    """Lift and trail counts by area, from the resort's terrain feed."""
    feed = _embedded_json((await _get(TERRAIN_URL)).text, "FR.TerrainStatusFeed")
    lifts = feed["Lifts"]
    if not lifts:
        raise ValueError("no lifts in feed")

    areas = {}
    for lift in lifts:
        area = areas.setdefault(lift["Mountain"], {"open": 0, "total": 0})
        area["total"] += 1
        area["open"] += lift["Status"] == "Open"

    trails = {}
    for area in feed["GroomingAreas"]:
        if area["Trails"] and area["Name"] != "Cross Country Center":
            trails[area["Name"]] = {
                "open": sum(bool(t["IsOpen"]) for t in area["Trails"]),
                "groomed": sum(bool(t["IsGroomed"]) for t in area["Trails"]),
                "total": len(area["Trails"]),
            }

    return {
        "updated": _format_time(datetime.fromisoformat(feed["Date"])),
        "lifts_open": sum(lift["Status"] == "Open" for lift in lifts),
        "lifts_total": len(lifts),
        "lifts_by_area": areas,
        "lifts_not_open": [
            {"name": lift["Name"], "status": lift["Status"]}
            for lift in lifts
            if lift["Status"] != "Open"
        ],
        "hours": [
            f"{lift['Name']}: {lift['OpenTime'] or '?'} to {lift['CloseTime'] or '?'}"
            for lift in lifts
        ],
        "trails_by_area": trails,
    }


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


# Chain-control signs in driving order, by their index in the Caltrans feed.
# There is no sign between South Lake Tahoe and Meyers.
CHAIN_SEGMENTS = [
    {
        "name": "Christmas Valley",
        "road": "89",
        "signs": ["3-ED-89-5.8-S-236"],
    },
    {
        "name": "Luther Pass",
        "road": "89",
        "signs": ["3-ALP-89-23.6-N-237", "10-ALP-89-23.9-S-002S"],
    },
    {
        "name": "Picketts Junction",
        "road": "89",
        "signs": ["10-ALP-89-21.6-N-02N"],
    },
    {
        "name": "Picketts Junction",
        "road": "88",
        "signs": ["10-ALP-88-12.9-W-16W", "10-ALP-88-13.4-E-16E"],
    },
    {
        "name": "Carson Pass",
        "road": "88",
        "signs": [
            "10-ALP-88-8.1-W-15W",
            "10-ALP-88-8.11-W-2",
            "10-ALP-88-1.9-E-1",
        ],
    },
    {
        "name": "Kirkwood",
        "road": "88",
        "signs": [
            "10-ALP-88-0.1-E-14E",
            "10-AMA-88-71.2-W-12W",
            "10-AMA-88-71.3-E-13E",
        ],
    },
    {
        "name": "Meyers, westbound to Echo Summit",
        "road": "50",
        "signs": ["3-ED-50-70.42-W-175", "3-ED-50-70.42-W-175a"],
        "off_route": True,
    },
    {
        "name": "Carson Spur, west of Kirkwood",
        "road": "88",
        "signs": ["10-AMA-88-69.4-E-3", "10-AMA-88-71.35-W-4"],
        "off_route": True,
    },
]

# Feed statuses from most to least severe
CHAIN_STATUSES = {
    "ROAD CLOSED": "Closed",
    "R-3": "R-3: chains on all vehicles",
    "R-2": "R-2: chains, except 4WD/AWD with snow tires",
    "R-1": "R-1: chains or snow tires",
    "R-0": "No chain controls",
}

# Caltrans rewrites the feed every minute. An older one may miss new controls.
MAX_CHAIN_FEED_AGE = timedelta(hours=2)

# Places that put a notice from the Caltrans text page on or near the route.
# Other notices are still shown, separately.
ROUTE_PLACES = {
    "50": r"Meyers|South Lake Tahoe|State ?line",
    "89": r"Luther|Alpine/El Dorado|Pickett|US 50|SR 88|Meyers|Christmas Valley",
    "88": r"Kirkwood|Carson Pass|Pickett|SR 89|Caples|Red Lake|Alpine"
    r"|Carson Spur|Silver Lake|Hope Valley|Woodfords",
}

# Areas that contain the route: (south, north, west, east)
ROUTE_BOUNDS = {
    "US-50": (38.84, 38.97, -120.03, -119.93),
    "SR-89": (38.77, 38.86, -120.03, -119.91),
    "SR-88": (38.68, 38.79, -120.09, -119.915),
}


async def get_chain_signs(district):
    """Chain-control status by sign index for a Caltrans district."""
    feed = (await _get(CHAIN_CONTROL_URL.format(n=district))).json()
    signs = {}
    oldest = f"{_now() - MAX_CHAIN_FEED_AGE:%Y-%m-%d %H:%M:%S}"
    for item in feed["data"]:
        sign = item["cc"]
        recorded = sign["recordTimestamp"]
        updated = f"{recorded['recordDate']} {recorded['recordTime']}"
        if updated < oldest:
            raise ValueError(f"feed is out of date: {updated}")
        signs[sign["index"]] = {
            "status": sign["statusData"]["status"] or "Status not given"
            if sign["inService"] == "true"
            else "Sign out of service",
            "updated": updated,
        }
    return signs


def get_segments(signs):
    """Status of each road segment, worst first where its signs differ."""
    severity = list(CHAIN_STATUSES)
    segments = []
    for segment in CHAIN_SEGMENTS:
        found = {signs[i]["status"] for i in segment["signs"] if i in signs}
        statuses = sorted(
            found, key=lambda s: severity.index(s) if s in severity else -1
        )
        labels = [CHAIN_STATUSES.get(s, s) for s in statuses]
        if labels and any(i not in signs for i in segment["signs"]):
            labels.append("some signs unavailable")
        segments.append(
            {
                "name": segment["name"],
                "road": segment["road"],
                "off_route": segment.get("off_route", False),
                "status": " / ".join(labels) or "UNAVAILABLE",
                "restricted": any(s in severity and s != "R-0" for s in statuses),
                "known": any(s in severity for s in statuses),
            }
        )
    return segments


async def get_road_notices(road):
    """Notices for a highway from the Caltrans road conditions page."""
    soup = BeautifulSoup(
        (await _get(ROAD_TEXT_URL.format(road=road))).text, "html.parser"
    )
    paragraphs = soup.find("h3").find_next_siblings("p")
    notices = {"route": [], "other": []}
    found = False
    for paragraph in paragraphs:
        for heading in paragraph.find_all("strong"):
            heading.extract()
        text = " ".join(paragraph.get_text(" ").split())
        found = found or bool(text)
        if not text or text.startswith("No traffic restrictions"):
            continue
        on_route = re.search(ROUTE_PLACES[road], text, re.IGNORECASE)
        notices["route" if on_route else "other"].append(text)
    if not found:
        raise ValueError("no conditions in page")
    return notices


def find_conflicts(segments, notices):
    """Highways where only one Caltrans source reports chains or a closure."""
    conflicts = []
    for road, road_notices in notices.items():
        on_road = [s for s in segments if s["road"] == road]
        if road_notices is None or not any(s["known"] for s in on_road):
            continue
        in_text = [
            text
            for text in road_notices["route"]
            if re.search(r"chain|closed", text, re.IGNORECASE)
        ]
        in_feed = [s for s in on_road if s["restricted"]]
        if bool(in_text) != bool(in_feed):
            conflicts.append(
                {
                    "road": road,
                    "chain_control_feed": "; ".join(
                        f"{s['name']}: {s['status']}" for s in in_feed or on_road
                    ),
                    "road_conditions_page": " ".join(in_text)
                    or "No chain controls or closures near the route",
                }
            )
    return conflicts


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
    """Return data with the model's report added."""
    target = date.fromisoformat(target_iso)
    today = target if mode == "morning" else target - timedelta(days=1)
    day_prompt = MORNING_PROMPT if mode == "morning" else EVENING_PROMPT
    sources = {
        name: "UNAVAILABLE" if value is None else value for name, value in data.items()
    }
    content = "\n".join(
        [
            day_prompt.format(today=_format_date(today), target=_format_date(target)),
            prompt,
            RULES_PROMPT,
            "Data:",
            json.dumps(sources, ensure_ascii=False),
        ]
    )
    try:
        response = await call_anthropic_api(
            model="claude-sonnet-4-6",
            system=get_standard_system_prompt(),
            messages=[{"role": "user", "content": content}],
            max_tokens=800,
            temperature=0.2,
        )
        return {**data, "report": response.content[0].text}
    except Exception as e:
        traceback.print_exc()
        raise SummaryFailed(data) from e


def _day_key(mode, target_iso):
    return f"{mode}:{target_iso}"


@cached(CACHE_SECONDS, key=_day_key)
async def get_kirkwood_report(mode, target_iso):
    target = date.fromisoformat(target_iso)
    snow, terrain, forecast = await asyncio.gather(
        _load("Kirkwood snow report", get_snow_report()),
        _load("Kirkwood terrain", get_terrain()),
        _load("Kirkwood forecast", get_forecast(KIRKWOOD_GRID, target)),
    )
    data = {"snow_report": snow, "terrain": terrain, "forecast": forecast}
    return await _summarize(mode, target_iso, KIRKWOOD_PROMPT, data)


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
    return await _summarize(mode, target_iso, WATERHOUSE_PROMPT, data)


@cached(CACHE_SECONDS, key=_day_key)
async def get_roads_report(mode, target_iso):
    target = date.fromisoformat(target_iso)
    (
        signs3,
        signs10,
        closures3,
        closures10,
        us50,
        sr89,
        sr88,
        luther,
        kirkwood,
    ) = await asyncio.gather(
        _load("District 3 chain controls", get_chain_signs(3)),
        _load("District 10 chain controls", get_chain_signs(10)),
        _load("District 3 lane closures", get_lane_closures(3, target)),
        _load("District 10 lane closures", get_lane_closures(10, target)),
        _load("US 50 conditions", get_road_notices("50")),
        _load("SR 89 conditions", get_road_notices("89")),
        _load("SR 88 conditions", get_road_notices("88")),
        _load("Luther Pass forecast", get_forecast(LUTHER_PASS_GRID, target)),
        _load("Kirkwood forecast", get_forecast(KIRKWOOD_GRID, target)),
    )
    signs = {**(signs3 or {}), **(signs10 or {})}
    segments = get_segments(signs)
    notices = {"50": us50, "89": sr89, "88": sr88}
    data = {
        "chain_controls": segments,
        "chain_controls_updated": min(
            (s["updated"] for s in signs.values()), default=None
        ),
        "conflicts": find_conflicts(segments, notices),
        "road_conditions_page": {
            road: "UNAVAILABLE" if value is None else value
            for road, value in notices.items()
        },
        # Either district can hold part of the route, so both are needed
        "lane_closures": None
        if closures3 is None or closures10 is None
        else closures3 + closures10,
        "luther_pass_forecast": luther,
        "kirkwood_forecast": kirkwood,
    }
    return await _summarize(mode, target_iso, ROADS_PROMPT, data)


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
        return await render_card(request, "ski_kirkwood.html", get_kirkwood_report)

    @app.get("/ski/waterhouse", response_class=HTMLResponse)
    async def ski_waterhouse(request: Request):
        return await render_card(request, "ski_waterhouse.html", get_waterhouse_report)

    @app.get("/ski/roads", response_class=HTMLResponse)
    async def ski_roads(request: Request):
        return await render_card(request, "ski_roads.html", get_roads_report)
