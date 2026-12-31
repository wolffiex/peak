import os
import asyncio
from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse

# from fastapi.templating import Jinja2Templates
import httpx

HA_HOST = os.environ["HA_HOST"]
HA_API_URL = f"http://{HA_HOST}:8123/api"
HA_ACCESS_TOKEN = os.environ["HA_ACCESS_TOKEN"]
CONTROLS = {
    "Tree lights": "switch.living_switch_2",
    "Reading lamp": "switch.living_switch_1",
    "Candy cane lights": "switch.tahoe_media_extension_switch_1",
    "Snowflake lights": "switch.snowflake",
    "Icicle lights": "switch.front_porch_icicle_lights",
}


def _headers():
    return {"Authorization": f"Bearer {HA_ACCESS_TOKEN}"}


async def read_states(entity_ids):
    """State objects by entity id. Unavailable ones are None."""

    async def read(client, entity_id):
        response = await client.get(
            f"{HA_API_URL}/states/{entity_id}", headers=_headers()
        )
        if response.status_code == 404:
            return None
        response.raise_for_status()
        entity = response.json()
        return None if entity["state"] in ("unavailable", "unknown") else entity

    async with httpx.AsyncClient(timeout=5) as client:
        states = await asyncio.gather(*(read(client, i) for i in entity_ids))
    return dict(zip(entity_ids, states))


async def call_service(domain, service, data, refused, timeout=30):
    """Call a service, which waits for the device but only for so long.

    A timeout is not a failure: the page keeps waiting for the new state.
    Other failures raise HTTPException, with `refused` as the message when
    Home Assistant or the device turned the call down.
    """
    url = f"{HA_API_URL}/services/{domain}/{service}"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=5)) as c:
            response = await c.post(url, headers=_headers(), json=data)
            response.raise_for_status()
    except httpx.ReadTimeout:
        print(f"No reply yet from {domain}.{service} {data}")
    except httpx.HTTPStatusError as e:
        print(f"{domain}.{service} {data} failed: {e!r} {e.response.text[:300]}")
        raise HTTPException(502, refused)
    except httpx.HTTPError as e:
        print(f"{domain}.{service} {data} failed: {e!r}")
        raise HTTPException(502, "Can't reach Home Assistant.")


async def render_controls(request: Request, templates):
    controls = await ha_info()
    return templates.TemplateResponse(
        "controls.html", {"request": request, "controls": controls}
    )


def install_routes(app, templates):
    @app.get("/controls", response_class=HTMLResponse)
    async def get_controls(request: Request):
        return await render_controls(request, templates)

    @app.post("/controls", response_class=HTMLResponse)
    async def update_control(request: Request):
        data = await request.json()
        entity_id = data["entity_id"]
        desired_state = data["state"]

        # Convert state to HA action
        action = "turn_on" if desired_state == "on" else "turn_off"

        # Send request to HA
        url = f"{HA_API_URL}/services/switch/{action}"
        headers = {
            "Authorization": f"Bearer {HA_ACCESS_TOKEN}",
            "Content-Type": "application/json",
        }
        async with httpx.AsyncClient() as client:
            await client.post(url, headers=headers, json={"entity_id": entity_id})

        # Give HA a moment to process
        await asyncio.sleep(0.5)

        return await render_controls(request, templates)


async def ha_info():
    headers = {
        "Authorization": f"Bearer {HA_ACCESS_TOKEN}",
        "Content-Type": "application/json",
    }

    control_list = [
        {"name": name, "entity_id": entity_id} for name, entity_id in CONTROLS.items()
    ]

    try:
        async with httpx.AsyncClient() as client:
            responses = await asyncio.gather(
                *[
                    client.get(
                        f"{HA_API_URL}/states/{control['entity_id']}", headers=headers
                    )
                    for control in control_list
                ]
            )

            for control, response in zip(control_list, responses):
                if response.status_code == 200:
                    state = response.json()
                    control["state"] = state["state"]
                else:
                    control["state"] = "error"

            return control_list
    except Exception:
        return [
            {"name": name, "entity_id": id, "state": "error"}
            for name, id in CONTROLS.items()
        ]
