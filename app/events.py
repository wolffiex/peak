from typing import AsyncGenerator, Any
import markdown

from app.email import get_beach_buzz
from .api import call_anthropic_api, stream_anthropic_api
from .event_sources import fetch_tahoe_com_events, fetch_visitlaketahoe_events
from .prompts import get_standard_system_prompt
from .cache import cached
from .utils import today_key
import asyncio

# Events context prompts
EVENTS_PREPROCESSING_PROMPT = """
Extract all upcoming events from these sources. ONLY include events in South Lake Tahoe, Meyers, or Stateline.
Strictly exclude events from North Lake Tahoe areas (Truckee, Tahoe City, Palisades Tahoe, Northstar, Incline Village, etc).
For each event, include: 1) Name of event 2) Date and time 3) Specific venue name and location 4) Brief description if available.
Format as a simple list with date, name, and venue. Do not add any introduction or conclusion text.
"""

EVENTS_PREPROCESSING_SYSTEM = """
You extract and list events from provided sources without adding commentary.
You know South Lake Tahoe geography well. South Lake Tahoe refers to the city on the California side 
and Stateline refers to the Nevada side with casinos (Harrah's, Harvey's, Hard Rock, and Bally's).
Meyers is just south of South Lake Tahoe.
Heavenly Village, Lakeview Commons, MontBleu, and the Shops at Heavenly are all in South Lake Tahoe/Stateline area.
When an event's location is listed as "Lake Tahoe" with no further specification, check the venue name to determine if it's in South Lake.
"""

EVENTS_FINAL_PROMPT = """
Create a casual, conversational list of the most interesting upcoming events in South Lake Tahoe.
There ARE events happening in South Lake Tahoe, Meyers, and Stateline - the casinos like Harrah's and Harvey's always have shows and entertainment.
Organize the events chronologically by date and include the specific venue for each.
Include at least 5 different events if available across different venues.
Focus on a diverse mix of entertainment, music, arts, and outdoor activities.
For each event, mention the day, date, name, venue, and a brief, casual description that captures what makes it fun or interesting.
Mention time but DON'T focus on ticket prices or technical details. Keep descriptions short, conversational and engaging.
Pick up to three top choices for each day with good options in the coming week.
Summarize the highlights of the following three weeks in a single section at the end.
End with an enthusiastic recommendation for your top pick of the events this week.
Format your response with markdown. Use some emojis for highlighted events.
"""


def get_sources():
    return [
        {
            "name": "Visit Lake Tahoe",
            "fetch": fetch_visitlaketahoe_events,
            "intro": "Here are upcoming events from the Visit Lake Tahoe calendar, "
            + "already filtered to the South Shore. Double-check locations and ONLY "
            + "keep events in South Lake Tahoe, Meyers, Stateline, or Zephyr Cove:",
        },
        {
            "name": "Tahoe Daily Tribune",
            "fetch": fetch_tahoe_com_events,
            "intro": "Here are events from the Tahoe Daily Tribune calendar, "
            + "already filtered to the South Shore. Double-check locations and ONLY "
            + "keep events in South Lake Tahoe, Meyers, Stateline, or Zephyr Cove:",
        },
    ]


def preprocess_events_data(intros, results):
    """
    Returns a list of awaitables that will extract and summarize events data
    using a smaller, faster model before passing to the main model for curation.
    """

    print("Preprocessing events data with Haiku...")

    # Build messages lists for each source
    awaitables = []
    MAX_CHARS_PER_SOURCE = 50000  # Conservative limit per source

    for intro, data in zip(intros, results):
        # Truncate data if it's too long
        if len(data) > MAX_CHARS_PER_SOURCE:
            truncated_data = (
                data[:MAX_CHARS_PER_SOURCE] + "\n\n[Content truncated due to length...]"
            )
        else:
            truncated_data = data

        # Create messages for this source
        messages = [
            {"role": "user", "content": intro},
            {"role": "user", "content": truncated_data},
            {"role": "user", "content": EVENTS_PREPROCESSING_PROMPT},
        ]

        # Create an actual coroutine for each source and add it to awaitables
        # This is key - we're creating a coroutine object, not calling the API yet
        coroutine = call_anthropic_api(
            model="claude-haiku-4-5",
            messages=messages,
            system=EVENTS_PREPROCESSING_SYSTEM,
            max_tokens=4000,
            temperature=0,
        )
        awaitables.append(coroutine)

    return awaitables


@cached(3 * 3600, key=today_key)
async def get_events() -> str:
    """Get full events content as a string."""
    # Fetch and parse each source into a compact text list of events.
    # A failed source is skipped rather than taking down the whole page.
    sources = get_sources()
    results = await asyncio.gather(
        *(source["fetch"]() for source in sources), return_exceptions=True
    )
    intros, texts = [], []
    for source, result in zip(sources, results):
        if isinstance(result, BaseException) or not result:
            print(f"Events source {source['name']} unavailable: {result!r}")
            continue
        intros.append(source["intro"])
        texts.append(result)

    # Get awaitables for preprocessing each source
    preprocessing_awaitables = preprocess_events_data(intros, texts)

    # Await all preprocessing tasks
    preprocessing_responses = await asyncio.gather(*preprocessing_awaitables)

    # Combine results from all sources
    raw_events_list = "\n\n".join(
        [response.content[0].text for response in preprocessing_responses]
    )
    print(raw_events_list)

    # Then pass this condensed list to the main model
    messages = [
        {
            "role": "user",
            "content": "Here's a processed list of upcoming events in Lake Tahoe:",
        },
        {"role": "user", "content": raw_events_list},
        {
            "role": "user",
            "content": "Here is a list of upcoming events at the Tahoe Beach Club:",
        },
        {"role": "user", "content": get_beach_buzz()},
        {"role": "user", "content": EVENTS_FINAL_PROMPT},
    ]

    # Use the non-streaming API to get the full response at once
    response = await call_anthropic_api(
        model="claude-sonnet-4-6",
        messages=messages,
        system=get_standard_system_prompt(),
        max_tokens=2048,
        temperature=0.0,
    )

    # Extract and return the content as a string
    return response.content[0].text


def markdown_to_html(md_content):
    """Convert markdown content to HTML."""
    # Convert Markdown to HTML
    html_content = markdown.markdown(md_content, extensions=["extra"])
    return html_content


def install_routes(app, templates):
    """Install routes to the FastAPI app."""
    from fastapi import Request
    from fastapi.responses import HTMLResponse

    @app.get("/events")
    async def get_events_html(request: Request):
        # Get the events content as markdown
        events_md = await get_events()

        # Convert markdown to HTML
        events_html = markdown_to_html(events_md)

        # Return the HTML directly
        return HTMLResponse(events_html)


async def main():
    """Run the events generator and print results when script is run directly."""
    events_content = await get_events()
    print(events_content)


if __name__ == "__main__":
    # Run the main function when script is executed directly
    asyncio.run(main())
