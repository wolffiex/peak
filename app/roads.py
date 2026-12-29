from collections import defaultdict
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

# Caltrans cameras with live video, in driving order from South Lake Tahoe to SF.
# "url" is the still image shown until the video in "stream" starts playing.
# Caltrans offers no working video between Fairfield and the Yolo Causeway.
TRAFFIC_CAMERAS = [
    # Sierra
    {
        "name": "US-50 at Ski Run",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/hwy50atskirun/hwy50atskirun.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/50_Ski_Run_Blvd_ED50_EB.stream/playlist.m3u8",
        "description": "South Lake Tahoe - Ski Run Blvd",
        "segment": "Sierra",
    },
    {
        "name": "US-50 at Hwy 89",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/hwy50athwy89/hwy50athwy89.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/50_JCT89N_ED50_EB.stream/playlist.m3u8",
        "description": "South Lake Tahoe - the Y",
        "segment": "Sierra",
    },
    {
        "name": "US-50 at Pioneer Trail",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/pioneertrailed50eb2/pioneertrailed50eb2.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/50_Pioneer_Trail_ED50_EB_2.stream/playlist.m3u8",
        "description": "Pioneer Trail roundabout, looking west",
        "segment": "Sierra",
    },
    {
        "name": "US-50 at Meyers",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/hwy50atmeyers/hwy50atmeyers.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/50_Meyers_ED50_WB.stream/playlist.m3u8",
        "description": "Meyers traffic circle",
        "segment": "Sierra",
    },
    {
        "name": "US-50 at Echo Summit",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/hwy50atechosummit/hwy50atechosummit.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/50_Echo_Summit_ED50_EB.stream/playlist.m3u8",
        "description": "Echo Summit (7,382 ft)",
        "segment": "Sierra",
    },
    {
        "name": "US-50 at Sierra-at-Tahoe",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/hwy50atsierraeb/hwy50atsierraeb.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/50_Sierra_at_Tahoe_Rd_ED50_EB.stream/playlist.m3u8",
        "description": "Sierra-at-Tahoe Road intersection",
        "segment": "Sierra",
    },
    {
        "name": "US-50 at Twin Bridges",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/hwy50attwinbridges/hwy50attwinbridges.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/50_Twin_bridges_ED50_WB.stream/playlist.m3u8",
        "description": "Twin Bridges, below Sierra-at-Tahoe",
        "segment": "Sierra",
    },
    {
        "name": "US-50 at Wrights Lake",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/hwy50atwrightslake1/hwy50atwrightslake1.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/50_Wrights_Lake_ED50_EB_1.stream/playlist.m3u8",
        "description": "Wrights Lake Road, near Kyburz",
        "segment": "Sierra",
    },
    {
        "name": "US-50 at Ice House",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/hwy50aticehouse/hwy50aticehouse.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/50_Ice_House_Rd_JEO_ED50_EB.stream/playlist.m3u8",
        "description": "Ice House Road - eastbound message sign, shows chain controls",
        "segment": "Sierra",
    },
    {
        "name": "US-50 at Riverton",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/hwy50atrivertonsandhouse/hwy50atrivertonsandhouse.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/50_Riverton_Sandhouse_ED50_EB.stream/playlist.m3u8",
        "description": "Riverton sand house",
        "segment": "Sierra",
    },
    {
        "name": "US-50 at Sly Park",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/slyparked50eb1/slyparked50eb1.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/50_Sly_Park_ED50_EB_1.stream/playlist.m3u8",
        "description": "Pollock Pines - Sly Park Road",
        "segment": "Sierra",
    },
    {
        "name": "US-50 at Snows Road",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/snowed50eb1/snowed50eb1.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/50_Snows_Rd_ED50_EB_1.stream/playlist.m3u8",
        "description": "Camino - Snows Road",
        "segment": "Sierra",
    },
    # Foothills
    {
        "name": "US-50 at Bedford",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/hwy50atbedford/hwy50atbedford.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/50_Bedford_Ave_ED50_WB.stream/playlist.m3u8",
        "description": "Placerville - Bedford Avenue",
        "segment": "Foothills",
    },
    {
        "name": "US-50 at Spring",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/hwy50atspring/hwy50atspring.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/50_Spring_St_ED50_EB.stream/playlist.m3u8",
        "description": "Placerville - Spring Street traffic light",
        "segment": "Foothills",
    },
    {
        "name": "US-50 at Missouri Flat",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/hwy50atmissouriflat1/hwy50atmissouriflat1.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/50_Missouri_Flat_OC_ED50_EB_1.stream/playlist.m3u8",
        "description": "Placerville - Missouri Flat Road",
        "segment": "Foothills",
    },
    {
        "name": "US-50 at Greenstone",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/hwy50atgreenstone2/hwy50atgreenstone2.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/50_Greenstone_Rd_JEO_ED50_EB_2.stream/playlist.m3u8",
        "description": "Greenstone Road - eastbound message sign",
        "segment": "Foothills",
    },
    {
        "name": "US-50 at Ponderosa",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/hwy50atponderosa1/hwy50atponderosa1.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/50_Ponderosa_Rd_ED50_WB_1.stream/playlist.m3u8",
        "description": "Shingle Springs - Ponderosa Road",
        "segment": "Foothills",
    },
    {
        "name": "US-50 at Bass Lake",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/basslakeed50wb/basslakeed50wb.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/50_Bass_Lake_Rd_ED50_WB.stream/playlist.m3u8",
        "description": "Bass Lake Road",
        "segment": "Foothills",
    },
    {
        "name": "US-50 at El Dorado Hills",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/hwy50ateldoradoed50wb1/hwy50ateldoradoed50wb1.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/50_El_Dorado_Hills_ED50_WB_1.stream/playlist.m3u8",
        "description": "El Dorado Hills Boulevard",
        "segment": "Foothills",
    },
    # Sacramento Valley
    {
        "name": "US-50 at East Bidwell",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/hwy50atebidwellstsac50wb2/hwy50atebidwellstsac50wb2.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/50_E_Bidwell_St_SAC50_WB_2.stream/playlist.m3u8",
        "description": "Folsom - East Bidwell Street",
        "segment": "Sacramento Valley",
    },
    {
        "name": "US-50 at Hazel",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/hwy50athazelaveocwowb3/hwy50athazelaveocwowb3.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/50_Hazel_Ave_OC_WO_SAC50_WB_3.stream/playlist.m3u8",
        "description": "Rancho Cordova - Hazel Avenue",
        "segment": "Sacramento Valley",
    },
    {
        "name": "US-50 at Zinfandel",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/hwy50atzinfandeldreoeb1/hwy50atzinfandeldreoeb1.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/50_Zinfandel_Dr_EO_SAC50_EB_1.stream/playlist.m3u8",
        "description": "Rancho Cordova - Zinfandel Drive",
        "segment": "Sacramento Valley",
    },
    {
        "name": "US-50 at Bradshaw",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/hwy50atbradshawrd2/hwy50atbradshawrd2.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/50_Bradshaw_Rd_SAC50_EB_2.stream/playlist.m3u8",
        "description": "Sacramento - Bradshaw Road",
        "segment": "Sacramento Valley",
    },
    {
        "name": "US-50 at Howe",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/hwy50athoweave/hwy50athoweave.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/50_Howe_Ave_SAC50_WB.stream/playlist.m3u8",
        "description": "Sacramento - Howe Avenue",
        "segment": "Sacramento Valley",
    },
    {
        "name": "US-50 at Hwy 51/99",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/hwy50atjct51992/hwy50atjct51992.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/50_Jct_51_99_SAC50_WB_2.stream/playlist.m3u8",
        "description": "Sacramento - Business 80 and Hwy 99 junction",
        "segment": "Sacramento Valley",
    },
    {
        "name": "US-50 at 15th Street",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/hwy50at15thst/hwy50at15thst.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/50_15th_St_WO_SAC50_WB.stream/playlist.m3u8",
        "description": "Downtown Sacramento",
        "segment": "Sacramento Valley",
    },
    {
        "name": "US-50 at Jefferson",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/hwy50atjeffersonblvd1/hwy50atjeffersonblvd1.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/50_Jefferson_Blvd_YOL50_EB_1.stream/playlist.m3u8",
        "description": "West Sacramento - Jefferson Boulevard",
        "segment": "Sacramento Valley",
    },
    {
        "name": "US-50 at I-80",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/jct80yol50wb2/jct80yol50wb2.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/50_JCT80_YOL50_WB_2.stream/playlist.m3u8",
        "description": "West Sacramento - US-50 and I-80 junction",
        "segment": "Sacramento Valley",
    },
    # Central Valley
    {
        "name": "I-80 at Enterprise",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/hwy80atenterpriseeb1/hwy80atenterpriseeb1.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/80_Enterprise_Blvd_YOL80_EB_1.stream/playlist.m3u8",
        "description": "West Sacramento - Enterprise Boulevard",
        "segment": "Central Valley",
    },
    {
        "name": "I-80 at Chiles Road",
        "url": "https://cwwp2.dot.ca.gov/data/d3/cctv/image/hwy80atchilesrdjeoeb1/hwy80atchilesrdjeoeb1.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D3/80_Chiles_Rd_JEO_YOL80_EB_1.stream/playlist.m3u8",
        "description": "Yolo Causeway, east of Davis",
        "segment": "Central Valley",
    },
    {
        "name": "I-80 at Green Valley",
        "url": "https://cwwp2.dot.ca.gov/data/d4/cctv/image/tv790i80westofgreenvalleyroad/tv790i80westofgreenvalleyroad.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D4/W80_WOF_Green_Valley_Rd.stream/playlist.m3u8",
        "description": "Fairfield - west of Green Valley Road",
        "segment": "Central Valley",
    },
    # Bay Area
    {
        "name": "I-80 at Hwy 29",
        "url": "https://cwwp2.dot.ca.gov/data/d4/cctv/image/tv965i80sr29/tv965i80sr29.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D4/W80_at_JCT_29.stream/playlist.m3u8",
        "description": "Vallejo - near the Carquinez Bridge toll plaza",
        "segment": "Bay Area",
    },
    {
        "name": "I-80 at Hwy 4",
        "url": "https://cwwp2.dot.ca.gov/data/d4/cctv/image/tv969i80sr4/tv969i80sr4.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D4/E80_at_Hwy_4_JCT.stream/playlist.m3u8",
        "description": "Hercules - Hwy 4 junction",
        "segment": "Bay Area",
    },
    {
        "name": "I-80 at Sycamore",
        "url": "https://cwwp2.dot.ca.gov/data/d4/cctv/image/tvh37i80beforesycamoreavenue/tvh37i80beforesycamoreavenue.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D4/W80_Before_Sycamore_Av.stream/playlist.m3u8",
        "description": "Hercules - before Sycamore Avenue",
        "segment": "Bay Area",
    },
    {
        "name": "I-80 at Gilman",
        "url": "https://cwwp2.dot.ca.gov/data/d4/cctv/image/tv515i80gilmanstreet/tv515i80gilmanstreet.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D4/W80_at_Gilman_St.stream/playlist.m3u8",
        "description": "Berkeley - Gilman Street",
        "segment": "Bay Area",
    },
    {
        "name": "I-80 at Ashby",
        "url": "https://cwwp2.dot.ca.gov/data/d4/cctv/image/tv516i80westofashbyavenue/tv516i80westofashbyavenue.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D4/E80_JWO_ASHBY_Av.stream/playlist.m3u8",
        "description": "Emeryville - west of Ashby Avenue",
        "segment": "Bay Area",
    },
    {
        "name": "Bay Bridge Incline",
        "url": "https://cwwp2.dot.ca.gov/data/d4/cctv/image/tvd36i80sfobbatincline/tvd36i80sfobbatincline.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D4/W80_at_SFOBB_Incline.stream/playlist.m3u8",
        "description": "Oakland end of the Bay Bridge",
        "segment": "Bay Area",
    },
    {
        "name": "Bay Bridge Tower",
        "url": "https://cwwp2.dot.ca.gov/data/d4/cctv/image/tvd33i80baybridgesastowerwest/tvd33i80baybridgesastowerwest.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D4/E80_at_SAS_Tower.stream/playlist.m3u8",
        "description": "Bay Bridge east span at Yerba Buena Island",
        "segment": "Bay Area",
    },
    {
        "name": "I-80 at Fremont Street",
        "url": "https://cwwp2.dot.ca.gov/data/d4/cctv/image/tvd01i80fremont/tvd01i80fremont.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D4/W80_at_Fremont_St_Ofr.stream/playlist.m3u8",
        "description": "San Francisco - Fremont Street exit",
        "segment": "Bay Area",
    },
    {
        "name": "I-80 at 6th Street",
        "url": "https://cwwp2.dot.ca.gov/data/d4/cctv/image/tv316i806thstreet/tv316i806thstreet.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D4/E80_at_6th_St.stream/playlist.m3u8",
        "description": "San Francisco - 6th Street",
        "segment": "Bay Area",
    },
    {
        "name": "I-80 at US-101",
        "url": "https://cwwp2.dot.ca.gov/data/d4/cctv/image/tv304i80us101/tv304i80us101.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D4/E80_at_JCT_101.stream/playlist.m3u8",
        "description": "San Francisco - US-101 merge",
        "segment": "Bay Area",
    },
    {
        "name": "US-101 at 23rd Street",
        "url": "https://cwwp2.dot.ca.gov/data/d4/cctv/image/tv313us101at23rdst/tv313us101at23rdst.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D4/N101_at_23rd_St.stream/playlist.m3u8",
        "description": "San Francisco - 23rd Street",
        "segment": "Bay Area",
    },
    {
        "name": "I-280 at Monterey",
        "url": "https://cwwp2.dot.ca.gov/data/d4/cctv/image/tv320i280onmontereybl/tv320i280onmontereybl.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D4/S280_on_Monterey_Bl.stream/playlist.m3u8",
        "description": "San Francisco - Monterey Boulevard",
        "segment": "Bay Area",
    },
    {
        "name": "I-280 at Sickles",
        "url": "https://cwwp2.dot.ca.gov/data/d4/cctv/image/tv323i280atsicklesav/tv323i280atsicklesav.jpg",
        "stream": "https://wzmedia.dot.ca.gov/D4/N280_at_Sickles_Av.stream/playlist.m3u8",
        "description": "San Francisco - Sickles Avenue, near Daly City",
        "segment": "Bay Area",
    },
]


def get_sections(to="sf"):
    """Group cameras by segment, in driving order toward "sf" or "tahoe"."""
    cameras = TRAFFIC_CAMERAS if to == "sf" else reversed(TRAFFIC_CAMERAS)
    sections = defaultdict(list)
    for cam in cameras:
        sections[cam["segment"]].append(cam)
    return sections


def install_routes(app, templates):
    router = APIRouter()

    @router.get("/roads", response_class=HTMLResponse)
    async def roads_page(request: Request, to: Literal["sf", "tahoe"] = "sf"):
        sections = get_sections(to)
        return templates.TemplateResponse(
            "roads.html", {"request": request, "sections": sections, "to": to}
        )

    @router.get("/traffic")
    async def old_traffic_page(request: Request):
        # Relative, so it also works when proxied under a path prefix
        query = request.url.query
        return RedirectResponse(f"roads?{query}" if query else "roads")

    if app:
        app.include_router(router)
