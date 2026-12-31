"""Movie time button: some lights off, and the downstairs heat to 60°F."""

import asyncio

import httpx
from fastapi import HTTPException, Response

from . import ha
from .thermostats import THERMOSTATS, read_thermostat

LIGHTS_OFF = ["Reading lamp", "Snowflake lights", "Candy cane lights"]
DOWNSTAIRS = "hallway"  # the thermostat downstairs
HEAT_TARGET = 60  # °F
CONFIRM_SECONDS = 10


async def _confirm(is_done):
    for _ in range(CONFIRM_SECONDS):
        if await is_done():
            return True
        await asyncio.sleep(1)
    return False


async def _light_off(name):
    entity_id = ha.CONTROLS[name]

    async def state():
        entity = (await ha.read_states([entity_id]))[entity_id]
        return entity["state"] if entity else None

    async def is_off():
        return await state() == "off"

    before = await state()
    if before is None:
        raise HTTPException(409, f"{name}: offline.")
    if before == "off":
        return
    failure = f"{name}: did not turn off."
    await ha.call_service(
        "switch", "turn_off", {"entity_id": entity_id}, refused=failure
    )
    if not await _confirm(is_off):
        raise HTTPException(504, failure)


async def _lower_heat():
    name, entity_id = THERMOSTATS[DOWNSTAIRS]

    async def target():
        thermostat = await read_thermostat(DOWNSTAIRS)
        if not thermostat["online"]:
            raise HTTPException(409, f"{name} thermostat: offline.")
        return thermostat["confirmed"]["heat_target"]

    async def is_set():
        return await target() == HEAT_TARGET

    before = await target()
    if before is None:
        raise HTTPException(409, f"{name} thermostat: not in Heat mode, left as it is.")
    if before == HEAT_TARGET:
        return
    failure = f"{name} thermostat: did not change to {HEAT_TARGET}°F."
    await ha.call_service(
        "climate",
        "set_temperature",
        {"entity_id": entity_id, "temperature": HEAT_TARGET},
        refused=failure,
    )
    if not await _confirm(is_set):
        raise HTTPException(504, failure)


def install_routes(app):
    @app.post("/movie-time", status_code=204)
    async def movie_time():
        # Each step runs even if another one fails
        results = await asyncio.gather(
            *map(_light_off, LIGHTS_OFF), _lower_heat(), return_exceptions=True
        )
        failures = []
        for result in results:
            if isinstance(result, HTTPException):
                failures.append(result.detail)
            elif isinstance(result, (httpx.HTTPError, ValueError)):
                print(f"Movie time failed: {result!r}")
                failures.append("Can't reach Home Assistant.")
            elif isinstance(result, BaseException):
                raise result
        if failures:
            raise HTTPException(502, " ".join(dict.fromkeys(failures)))
        return Response(status_code=204)
