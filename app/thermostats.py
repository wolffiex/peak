"""Thermostats card: two Nest thermostats, through Home Assistant's nest integration."""

import asyncio
import math
from typing import Literal

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, StrictInt, StrictStr

from . import ha

# Also listed in thermostats.html, for the loading view
THERMOSTATS = {
    "master_bedroom": ("Master Bedroom", "climate.master_bedroom_master_bedroom"),
    "hallway": ("Hallway", "climate.hallway_hallway"),
}
MODES = {"heat": "Heat", "cool": "Cool", "heat_cool": "Heat/Cool", "off": "Off"}
STATUSES = {"heating": "Heating", "cooling": "Cooling", "idle": "Idle", "off": "Off"}

# Least °F between the two heat_cool targets. The integration requires 1.66667°C
# and moves one of the targets when they are closer.
MIN_GAP = 3


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")

    thermostat: Literal["master_bedroom", "hallway"]
    # Each target action works in one mode only, so that a page showing an old
    # mode can't set, say, a heating target as the cooling one
    action: Literal["heat_target", "cool_target", "range", "mode", "eco"]
    value: StrictInt | StrictStr | list[StrictInt]


async def read_thermostat(key):
    """What the card shows. Has online=False if it can't be reached."""
    name, entity_id = THERMOSTATS[key]
    offline = {"key": key, "name": name, "online": False}
    try:
        entity = (await ha.read_states([entity_id]))[entity_id]
        if not entity:
            return offline
        attributes = entity["attributes"]
        if attributes["temperature_unit"] != "°F":
            raise ValueError("temperatures are not in °F")

        def whole(attribute):
            value = attributes.get(attribute)
            return None if value is None else round(float(value))

        mode = entity["state"]
        eco = attributes.get("preset_mode") == "eco"
        if mode == "heat_cool":
            targets = [whole("target_temp_low"), whole("target_temp_high")]
        elif mode in ("heat", "cool"):
            targets = [whole("temperature")]
        else:
            targets = []
        settable = not eco and None not in targets
        return {
            "key": key,
            "name": name,
            "online": True,
            "current": whole("current_temperature"),
            "humidity": whole("current_humidity"),
            "status": STATUSES.get(attributes.get("hvac_action"), "Status unknown"),
            "eco": eco,
            "modes": [m for m in MODES if m in attributes["hvac_modes"]],
            "min": math.ceil(attributes["min_temp"]),
            "max": math.floor(attributes["max_temp"]),
            "targets": targets,
            # By action. Compared by the page with the values it asked for;
            # None means that the action isn't possible now.
            "confirmed": {
                "heat_target": targets[0] if settable and mode == "heat" else None,
                "cool_target": targets[0] if settable and mode == "cool" else None,
                "range": targets if settable and mode == "heat_cool" else None,
                "mode": mode,
                "eco": "on" if eco else "off",
            },
        }
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
        print(f"Thermostat {key} read failed: {e!r}")
        return offline


def _is_valid(action, value, thermostat):
    """Whether the value is one that this thermostat can be set to."""
    limits = range(thermostat["min"], thermostat["max"] + 1)
    if action == "mode":
        return value in thermostat["modes"]
    if action == "eco":
        return value == "off"
    if action == "range":
        return (
            isinstance(value, list)
            and len(value) == 2
            and all(v in limits for v in value)
            and value[1] - value[0] >= MIN_GAP
        )
    return isinstance(value, int) and value in limits


def _service_call(action, value):
    """(climate service, its data) for a valid action and value"""
    if action == "mode":
        return "set_hvac_mode", {"hvac_mode": value}
    if action == "eco":
        return "set_preset_mode", {"preset_mode": "none"}
    if action == "range":
        low, high = value
        return "set_temperature", {"target_temp_low": low, "target_temp_high": high}
    return "set_temperature", {"temperature": value}


def install_routes(app, templates):
    async def render(request):
        context = {
            "request": request,
            "thermostats": await asyncio.gather(*map(read_thermostat, THERMOSTATS)),
            "mode_names": MODES,
            "min_gap": MIN_GAP,
        }
        return templates.TemplateResponse("thermostats.html", context)

    @app.get("/thermostats", response_class=HTMLResponse)
    async def get_thermostats(request: Request):
        return await render(request)

    @app.post("/thermostats", response_class=HTMLResponse)
    async def command_thermostat(request: Request, command: Command):
        action, value = command.action, command.value
        name, entity_id = THERMOSTATS[command.thermostat]
        thermostat = await read_thermostat(command.thermostat)
        if not thermostat["online"]:
            raise HTTPException(409, f"{name} is offline.")
        if not _is_valid(action, value, thermostat):
            raise HTTPException(422, "That setting is not available.")
        if thermostat["confirmed"][action] is None:
            raise HTTPException(409, f"The {name} target can't be set now.")
        service, data = _service_call(action, value)
        await ha.call_service(
            "climate",
            service,
            {"entity_id": entity_id, **data},
            refused=f"{name} did not accept that change.",
        )
        return await render(request)
