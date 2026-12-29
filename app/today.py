"""Today module: daily almanac for South Lake Tahoe.

Shows sunrise/sunset, moonrise/moonset, and moon phase. The home page
loads /today/content into the Today card.

Icons are from Weather Icons (https://erikflowers.github.io/weather-icons/),
SIL OFL 1.1, saved under app/static/icons/.
"""

from datetime import timedelta

from skyfield.almanac import (
    find_discrete,
    moon_phases,
    risings_and_settings,
    seasons,
)

from .cache import cached
from .utils import (
    EPH as eph,
    LOCATION as location,
    MOON,
    TS as ts,
    get_moon_phase,
    get_moon_phase_name,
    get_sunrise_sunset,
    local_day_range,
    localize_time,
    today_key,
)

# The moon icons in phase order, where phase runs 0.0 (new) -> 0.5 (full)
# -> 1.0 (new again). The icon for a phase is the nearest entry in the cycle.
MOON_ICON_SEQUENCE = (
    ["wi-moon-new"]
    + [f"wi-moon-waxing-crescent-{n}" for n in range(1, 7)]
    + ["wi-moon-first-quarter"]
    + [f"wi-moon-waxing-gibbous-{n}" for n in range(1, 7)]
    + ["wi-moon-full"]
    + [f"wi-moon-waning-gibbous-{n}" for n in range(1, 7)]
    + ["wi-moon-third-quarter"]
    + [f"wi-moon-waning-crescent-{n}" for n in range(1, 7)]
)


def moon_phase_icon(phase):
    """Pick the moon icon for a phase value (0.0-1.0)."""
    index = round(phase * len(MOON_ICON_SEQUENCE)) % len(MOON_ICON_SEQUENCE)
    return MOON_ICON_SEQUENCE[index]


# The season that each skyfield season event starts
SEASONS = ("spring", "summer", "autumn", "winter")

# Traditional full moon names by month. September/October are overridden by
# the Harvest Moon: the full moon nearest the autumnal equinox.
FULL_MOON_NAMES = {
    1: "Wolf Moon",
    2: "Snow Moon",
    3: "Worm Moon",
    4: "Pink Moon",
    5: "Flower Moon",
    6: "Strawberry Moon",
    7: "Buck Moon",
    8: "Sturgeon Moon",
    9: "Corn Moon",
    10: "Hunter's Moon",
    11: "Beaver Moon",
    12: "Cold Moon",
}


def _season_day(today):
    """Return (current season name, day of the season). It starts on day 1."""
    _, end = local_day_range(today)
    times, events = find_discrete(end - timedelta(days=100), end, seasons(eph))
    start_date = localize_time(times[-1].utc_datetime()).date()
    return SEASONS[events[-1]], (today - start_date).days + 1


def _ordinal(n):
    """1 -> "1st", 12 -> "12th", 23 -> "23rd"."""
    teen = n % 100 in (11, 12, 13)
    return f"{n}{'th' if teen else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _next_full_moon(t_now, today):
    """Return (traditional name, days away) for the next full moon."""
    times, events = find_discrete(t_now, t_now + timedelta(days=40), moon_phases(eph))
    full_t = next(t for t, e in zip(times, events) if e == 2)
    full_local = localize_time(full_t.utc_datetime())

    name = FULL_MOON_NAMES[full_local.month]
    if full_local.month in (9, 10) and _is_harvest_moon(full_t):
        name = "Harvest Moon"
    return name, (full_local.date() - today).days


def _is_harvest_moon(full_t):
    """True if this full moon is the one nearest the autumnal equinox."""
    year = full_t.utc_datetime().year
    t0, t1 = ts.utc(year, 8, 1), ts.utc(year, 11, 15)
    season_times, season_events = find_discrete(t0, t1, seasons(eph))
    equinox = next(t for t, e in zip(season_times, season_events) if e == 2)
    moon_times, moon_events = find_discrete(t0, t1, moon_phases(eph))
    fulls = [t for t, e in zip(moon_times, moon_events) if e == 2]
    nearest = min(fulls, key=lambda t: abs(t.tt - equinox.tt))
    # Same-event check between two searches; full moons are ~29.5 days apart
    return abs(nearest.tt - full_t.tt) < 0.5


def _format_time(utc_dt):
    """Format a UTC datetime as a local clock time, or em dash if None."""
    local = localize_time(utc_dt)
    return local.strftime("%-I:%M %p") if local else "—"


@cached(3 * 3600, key=today_key)
def get_today_data():
    """Compute sun/moon events for today's local calendar day."""
    t_now = ts.now()
    now_local = localize_time(t_now.utc_datetime())
    today = now_local.date()

    # Sunrise and sunset (helper returns UTC datetimes)
    sunrise_utc, sunset_utc = get_sunrise_sunset(today)

    # Moonrise and moonset within the local day; either can be absent
    t0, t1 = local_day_range(today)
    f_rise_set = risings_and_settings(eph, MOON, location)
    times, events = find_discrete(t0, t1, f_rise_set)
    moonrise = next(
        (t.utc_datetime() for t, e in zip(times, events) if e == 1), None
    )
    moonset = next(
        (t.utc_datetime() for t, e in zip(times, events) if e == 0), None
    )

    season, season_day = _season_day(today)
    full_moon_name, full_moon_days = _next_full_moon(t_now, today)
    phase, illumination = get_moon_phase(t_now)

    return {
        "date": now_local.strftime("%A, %B %-d"),
        "season": season,
        "season_day": _ordinal(season_day),
        "full_moon_name": full_moon_name,
        "full_moon_days": full_moon_days,
        "sunrise": _format_time(sunrise_utc),
        "sunset": _format_time(sunset_utc),
        "moonrise": _format_time(moonrise),
        "moonset": _format_time(moonset),
        "moon_icon": moon_phase_icon(phase),
        "phase_name": get_moon_phase_name(phase),
        "illumination": round(illumination),
    }


def install_routes(app, templates):
    """Install routes to the FastAPI app."""
    from fastapi import Request
    from fastapi.responses import HTMLResponse

    # Sync handler on purpose: the skyfield math and cache round trip are
    # blocking, so let Starlette run this in its threadpool.
    @app.get("/today/content", response_class=HTMLResponse)
    def today_content(request: Request):
        data = get_today_data()
        return templates.TemplateResponse(
            "today_content.html", {"request": request, **data}
        )
