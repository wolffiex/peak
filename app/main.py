from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse
from sse_starlette.sse import EventSourceResponse
from datetime import datetime
import asyncio
import traceback
from app import ha
from app import heat_tape
from app import hot_tub
from app import movie_time
from app import thermostats
from app import weather
from app import roads
from app import events
from app import planets
from app import today
from app import ski

# Create a FastAPI app and set up routes
BASE_PATH = Path(__file__).resolve().parent
DIST_PATH = BASE_PATH.parent / "dist"
templates = Jinja2Templates(directory=str(BASE_PATH / "templates"))


def asset_version(filename):
    """Cache-busting stamp for a dist asset, from its mtime."""
    try:
        return int((DIST_PATH / filename).stat().st_mtime)
    except OSError:
        return 0


templates.env.globals["asset_version"] = asset_version
app = FastAPI()
app.mount("/dist", StaticFiles(directory="dist"), name="dist")
app.mount("/static", StaticFiles(directory=str(BASE_PATH / "static")), name="static")

ha.install_routes(app, templates)
heat_tape.install_routes(app, templates)
hot_tub.install_routes(app, templates)
thermostats.install_routes(app, templates)
movie_time.install_routes(app)
weather.install_routes(app, templates)
roads.install_routes(app, templates)
events.install_routes(app, templates)
planets.install_routes(app, templates)
today.install_routes(app, templates)
ski.install_routes(app, templates)


@app.get("/", response_class=HTMLResponse)
async def root(request: Request):
    return templates.TemplateResponse("home.html", {"request": request})


@app.get("/haus", response_class=HTMLResponse)
async def haus(request: Request):
    return templates.TemplateResponse("haus.html", {"request": request})


# @app.get("/kirkwood", response_class=HTMLResponse)
# async def kirkwood(request: Request):
#     return templates.TemplateResponse(
#         "kirkwood.html", {"request": request, "contexts_data": get_contexts()}
#     )
