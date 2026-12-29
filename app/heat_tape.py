"""Heat tape card: one Lutron switch, through Home Assistant."""

import asyncio
from typing import Literal

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict

from . import ha

ENTITY = "switch.heat_tape_control_switch_heat_tape_control_switch"
CONFIRM_SECONDS = 6


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The wanted state, not a toggle, so an old page can't do the opposite
    state: Literal["on", "off"]


async def read_state():
    """ "on", "off", or None if it can't be reached."""
    try:
        entity = (await ha.read_states([ENTITY]))[ENTITY]
    except (httpx.HTTPError, ValueError) as e:
        print(f"Heat tape read failed: {e!r}")
        return None
    return entity["state"] if entity else None


def install_routes(app, templates):
    def render(request, state):
        context = {"request": request, "state": state}
        return templates.TemplateResponse("heat_tape.html", context)

    @app.get("/heat-tape", response_class=HTMLResponse)
    async def get_heat_tape(request: Request):
        return render(request, await read_state())

    @app.post("/heat-tape", response_class=HTMLResponse)
    async def set_heat_tape(request: Request, command: Command):
        if await read_state() is None:
            raise HTTPException(409, "The heat tape is offline.")
        await ha.call_service(
            "switch",
            f"turn_{command.state}",
            {"entity_id": ENTITY},
            refused="The heat tape did not accept that change.",
        )
        for _ in range(CONFIRM_SECONDS * 2):
            if await read_state() == command.state:
                return render(request, command.state)
            await asyncio.sleep(0.5)
        raise HTTPException(504, "The heat tape did not confirm the change.")
