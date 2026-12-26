"""Hot Tub card: a Hot Spring spa, through Home Assistant's hotspring integration.

Home Assistant has no control for the clean cycle, so that one command goes
straight to the spa's indoor network module.
"""

import asyncio
import json
import time
from typing import Literal

import httpx
from fastapi import BackgroundTasks, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, StrictInt, StrictStr

from . import ha
from .cache import postgres_cache

SPA = "connectedspa_72fd44"
ENTITIES = {
    "water": f"sensor.{SPA}_current_temperature",
    "target": f"number.{SPA}_target_temperature",
    "heating": f"binary_sensor.{SPA}_heating",
    "connected": f"binary_sensor.{SPA}_spa_connected",
    "problem": f"binary_sensor.{SPA}_problem",
    "jet_1": f"select.{SPA}_jet_1",
    "jet_2": f"select.{SPA}_jet_2",
}
LIGHTS = [f"light.{SPA}_light_zone_{zone}" for zone in range(1, 5)]

# Every command the card can send, with its allowed values
MIN_TARGET, MAX_TARGET = 80, 104
ALLOWED = {
    "target": range(MIN_TARGET, MAX_TARGET + 1),
    "jet_1": ("off", "high"),
    "jet_2": ("off", "low", "high"),
    "lights": ("on", "off"),
    "clean": ("start", "stop"),
}

# The indoor module (HNA), not the one in the tub. It has one slow HTTP worker
# that Home Assistant also polls, so send it single commands and never retry.
MODULE_URL = "http://10.1.1.244"

# The module's status does not say whether a clean cycle is running: its
# cleanCycle field reads "enable" even when idle. So remember when we started
# one, and call it running while the jets are on.
CLEAN_KEY = "hot_tub.clean_cycle"
CLEAN_SECONDS = 11 * 60  # 10 minutes per the owner's manual, plus polling delay
CONFIRM_SECONDS = 90  # Home Assistant polls the spa every 60 seconds


class Command(BaseModel):
    action: Literal["target", "jet_1", "jet_2", "lights", "clean"]
    value: StrictInt | StrictStr


def _headers():
    return {"Authorization": f"Bearer {ha.HA_ACCESS_TOKEN}"}


async def _read_states():
    """State objects by entity id. Unavailable ones are None."""

    async def read(client, entity_id):
        response = await client.get(
            f"{ha.HA_API_URL}/states/{entity_id}", headers=_headers()
        )
        if response.status_code == 404:
            return None
        response.raise_for_status()
        entity = response.json()
        return None if entity["state"] in ("unavailable", "unknown") else entity

    ids = [*ENTITIES.values(), *LIGHTS]
    async with httpx.AsyncClient(timeout=5) as client:
        return dict(zip(ids, await asyncio.gather(*(read(client, i) for i in ids))))


def _fahrenheit(entity):
    """Whole degrees, or None if missing or in another unit."""
    if not entity or entity["attributes"].get("unit_of_measurement") != "°F":
        return None
    return round(float(entity["state"]))


async def read_tub():
    """What the card shows. Has only online=False if the tub can't be reached."""
    try:
        states = await _read_states()
        entities = {name: states[entity_id] for name, entity_id in ENTITIES.items()}

        def state(name):
            return entities[name]["state"] if entities[name] else None

        # When disconnected, the other entities keep their last values
        if state("connected") != "on":
            return {"online": False}

        water = _fahrenheit(entities["water"])
        target = _fahrenheit(entities["target"])
        zones = [states[light]["state"] if states[light] else None for light in LIGHTS]
        on_count = zones.count("on")
        if None in zones:
            lights = None
        else:
            lights = {0: "off", len(zones): "on"}.get(on_count, "some")
    except (httpx.HTTPError, ValueError, KeyError) as e:
        print(f"Hot tub read failed: {e!r}")
        return {"online": False}

    if state("heating") == "on":
        status = "Heating"
    elif state("heating") is None or water is None or target is None:
        status = "Heater status unknown"
    else:
        status = "Ready" if water >= target - 1 else "Not heating"

    jets = {"jet_1": state("jet_1"), "jet_2": state("jet_2")}
    clean, clean_failed = _clean_state(any(j in ("low", "high") for j in jets.values()))
    return {
        "online": True,
        "water": water,
        "status": status,
        # The integration reports "unknown", never "on", for anything but OK
        "problem": {"on": "on", "off": None}.get(state("problem"), "unknown"),
        "clean": clean,
        "clean_failed": clean_failed,
        # Compared by the page with the values it asked for
        "confirmed": {"target": target, **jets, "lights": lights},
    }


def _clean_state(jets_on):
    """(idle, starting or running; whether a start was never confirmed)"""
    record = postgres_cache.get(CLEAN_KEY)
    if not record:
        return "idle", False
    age = time.time() - record["started"]
    if jets_on:
        if not record["seen"]:
            _save_clean({**record, "seen": True}, CLEAN_SECONDS - age)
        return "running", False
    if not record["seen"] and age < CONFIRM_SECONDS:
        return "starting", False
    _save_clean(None, 0)
    return "idle", not record["seen"]


def _save_clean(record, ttl):
    return postgres_cache.set(CLEAN_KEY, record, ttl)


async def _call_service(domain, service, data, timeout=30):
    """Call Home Assistant, which waits for the spa but only for so long.

    A timeout is not a failure: the page keeps waiting for the new state.
    """
    url = f"{ha.HA_API_URL}/services/{domain}/{service}"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=5)) as c:
            response = await c.post(url, headers=_headers(), json=data)
            response.raise_for_status()
    except httpx.ReadTimeout:
        print(f"Hot tub: no reply yet from {domain}.{service}")
    except httpx.HTTPStatusError as e:
        print(f"Hot tub {domain}.{service} failed: {e!r}")
        raise HTTPException(502, "The tub did not accept that change.")
    except httpx.HTTPError as e:
        print(f"Hot tub {domain}.{service} failed: {e!r}")
        raise HTTPException(502, "Can't reach Home Assistant.")


async def _send_clean(value):
    """Send the clean cycle command, as the hotspring library does.

    Raises HTTPException 502 if it failed, or 504 if it may have worked.
    """
    body = {"cleanCycle": {"control": {"cleanCycle": value}}}
    headers = {
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "application/json",
        "Connection": "close",
    }
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                f"{MODULE_URL}/spaManager", content=json.dumps(body), headers=headers
            )
            response.raise_for_status()
            if not isinstance(response.json(), dict):
                raise ValueError("reply is not a JSON object")
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.HTTPStatusError) as e:
        print(f"Hot tub clean cycle failed: {e!r}")
        raise HTTPException(502, "The tub did not accept the clean cycle command.")
    except (httpx.HTTPError, ValueError) as e:
        print(f"Hot tub clean cycle reply unclear: {e!r}")
        raise HTTPException(
            504, "No clear reply about the clean cycle. Check the tub's jets."
        )


async def _set_clean(value, state):
    if value == "stop":
        await _send_clean("off")
        _save_clean(None, 0)
        return
    if state != "idle":
        return  # already started, perhaps from another screen
    # Record it first: without the record the card could not offer to stop it
    if not _save_clean({"started": time.time(), "seen": False}, CLEAN_SECONDS):
        raise HTTPException(500, "Couldn't start the clean cycle.")
    try:
        await _send_clean("on")
    except HTTPException as e:
        if e.status_code == 502:
            _save_clean(None, 0)
        raise


async def _refresh_jets():
    """Have Home Assistant poll the spa now, once a clean command has landed."""
    await asyncio.sleep(4)
    try:
        await _call_service(
            "homeassistant", "update_entity", {"entity_id": ENTITIES["jet_1"]}
        )
    except HTTPException:
        pass  # the next regular poll will do


def install_routes(app, templates):
    async def render(request):
        context = {
            "request": request,
            "tub": await read_tub(),
            "min_target": MIN_TARGET,
            "max_target": MAX_TARGET,
        }
        return templates.TemplateResponse("hot_tub.html", context)

    @app.get("/hot-tub", response_class=HTMLResponse)
    async def get_hot_tub(request: Request):
        return await render(request)

    @app.post("/hot-tub", response_class=HTMLResponse)
    async def command_hot_tub(
        request: Request, command: Command, background: BackgroundTasks
    ):
        action, value = command.action, command.value
        if value not in ALLOWED[action]:
            raise HTTPException(422, "That setting is not available.")
        tub = await read_tub()
        if not tub["online"]:
            raise HTTPException(409, "The tub is offline.")

        if action == "clean":
            await _set_clean(value, tub["clean"])
            background.add_task(_refresh_jets)
        elif tub["confirmed"][action] is None:
            raise HTTPException(409, "That control is unavailable right now.")
        elif action == "target":
            data = {"entity_id": ENTITIES["target"], "value": value}
            await _call_service("number", "set_value", data)
        elif action == "lights":
            await _call_service("light", f"turn_{value}", {"entity_id": LIGHTS})
        else:
            data = {"entity_id": ENTITIES[action], "option": value}
            await _call_service("select", "select_option", data)
        return await render(request)
