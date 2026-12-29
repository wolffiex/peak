"""Planets card: what to look at tonight from the backyard, in a short write-up."""

from datetime import datetime, timedelta, timezone

from .weather import get_meyers_weather_forecast
from .api import call_anthropic_api
from .cache import cached
from .prompts import get_standard_system_prompt
from .utils import (
    MOON,
    OBSERVER as observer,
    PLANETS as planets,
    TS as ts,
    get_moon_phase,
    get_moon_phase_name,
    get_sunrise_sunset,
    local_day_range,
    localize_time,
    today_key,
)

COMPASS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")


def get_report():
    """Height of the moon and planets each hour, from dusk (or now) to midnight."""
    now = localize_time(datetime.now(timezone.utc))
    today = now.date()
    _, sunset = get_sunrise_sunset(today)
    start = max(now, localize_time(sunset) + timedelta(hours=1))
    midnight = localize_time(local_day_range(today)[1].utc_datetime())
    hours = [start]
    hour = start.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    while hour <= midnight:
        hours.append(hour)
        hour += timedelta(hours=1)

    phase, illumination = get_moon_phase(ts.from_datetime(start))
    lines = [
        f"Sunset: {localize_time(sunset):%-I:%M %p}",
        f"Moon phase: {get_moon_phase_name(phase)}, {illumination:.0f}% lit",
        "Height above the horizon and direction, by time:",
    ]
    for name, body in {"Moon": MOON, **planets}.items():
        spots = []
        for hour in hours:
            sky = observer.at(ts.from_datetime(hour)).observe(body).apparent()
            altitude, azimuth, _ = sky.altaz()
            if altitude.degrees > 0:
                direction = COMPASS[round(azimuth.degrees / 45) % 8]
                spots.append(f"{hour:%-I:%M %p} {altitude.degrees:.0f}° {direction}")
        lines.append(f"{name}: {', '.join(spots) or 'not up before midnight'}")
    return "\n".join(lines)


def get_prompt():
    return f"""
Give a casual, friendly description of the opportunities for celestial viewing in the backyard in Meyers tonight.
The observations will be done with an 8" Dobsonian telescope with a 9mm 52° eyepiece.
Consider the weather forecast, as clouds or cold temps may impact viewing conditions.
There are some trees in the backyard, especially to the east and west, so bodies must be high overhead to be observed.
Just focus on night-time viewing. No early rising. Ignore what will happen after midnight.

People will read this up to an hour from now, so it must not depend on the time of reading:
- Give the clock times when each body is best seen, and when clouds or snow are forecast.
- Never write "now", "right now", "currently", "already" or "still", and don't tell anyone to hurry.

Here are the positions of the planets and moon. Leave out times before the first one listed.
{get_report()}
"""


@cached(3600, key=today_key)
async def get_planet_summary():
    """Generate a planet viewing summary that can be cached"""
    messages = [
        {
            "role": "user",
            "content": "Here's the current weather forecast for Meyers, near South Lake Tahoe:",
        },
        {"role": "user", "content": await get_meyers_weather_forecast()},
        {"role": "user", "content": get_prompt()},
    ]

    response = await call_anthropic_api(
        model="claude-sonnet-4-6",
        system=get_standard_system_prompt(),
        messages=messages,
        max_tokens=800,
        temperature=0.2,
    )

    # Extract and return the content as a string
    return response.content[0].text


async def gen_summary():
    """Stream the planet summary for compatibility with existing code"""
    summary = await get_planet_summary()
    # Yield the whole summary at once since we're not streaming anymore
    yield summary


def install_routes(app, templates):
    """Install routes to the FastAPI app"""
    import markdown
    from fastapi import Request
    from fastapi.responses import HTMLResponse
    import traceback

    @app.get("/planets")
    async def get_planets_html(request: Request):
        """Get planets info as HTML"""
        try:
            # Get the summary as markdown
            planets_md = await get_planet_summary()

            # Convert markdown to HTML
            planets_html = markdown.markdown(planets_md, extensions=["extra"])

            # Return the HTML directly
            return HTMLResponse(planets_html)
        except Exception as e:
            print(f"Error generating planets HTML: {e}")
            traceback.print_exc()
            return HTMLResponse(f"<p>Error loading planet data: {str(e)}</p>")


async def main():
    async for text_chunk in gen_summary():
        print(text_chunk, end="", flush=True)
    print()


if __name__ == "__main__":
    # Run the main function when script is executed directly
    import asyncio

    asyncio.run(main())
