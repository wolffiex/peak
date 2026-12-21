"""
Save every camera listed on https://cwwp2.dot.ca.gov/vm/nomap.htm to
samples/caltrans-cameras.json.

That page fills its dropdown from one JSON file per Caltrans district, so this
reads those files directly instead of driving a browser.

Usage: .venv/bin/python scripts/pull_caltrans_cameras.py
"""

import json
from pathlib import Path

import httpx

# The districts offered in the page's region dropdown
DISTRICTS = {
    3: "Sacramento / Tahoe",
    4: "San Francisco / Oakland / Bay Area",
    5: "Monterey / Santa Cruz / San Luis Obispo / Santa Barbara",
    6: "Fresno / Bakersfield / Grapevine",
    8: "San Bernardino / Riverside",
    10: "Stockton / Modesto / Tracy / Merced",
}
OUTPUT = Path(__file__).parent.parent / "samples" / "caltrans-cameras.json"


def reported(value):
    """Caltrans writes "Not Reported" or an empty string for missing values."""
    return None if value in ("", "Not Reported") else value


def parse_camera(cctv, region):
    location = cctv["location"]
    images = cctv["imageData"]
    index = cctv["index"]
    image_url = reported(images["static"]["currentImageURL"])
    stream_url = reported(images["streamingVideoURL"])
    # Sites with several views number them "12-0", "12-1", ...; the page lists
    # only the first view, and only cameras with both an image and a stream.
    first_view = "-" not in index or "-0" in index
    return {
        "district": int(location["district"]),
        "region": region,
        "name": location["locationName"],
        "place": location["nearbyPlace"],
        "county": location["county"],
        "route": location["route"],
        "direction": location["direction"],
        "milepost": location["milepost"],
        "latitude": location["latitude"],
        "longitude": location["longitude"],
        "in_service": cctv["inService"] == "true",
        "image_url": image_url,
        "stream_url": stream_url,
        "listed_on_page": bool(first_view and image_url and stream_url),
    }


def main():
    cameras = []
    with httpx.Client(timeout=60) as client:
        for district, region in DISTRICTS.items():
            url = (
                f"https://cwwp2.dot.ca.gov/data/d{district}/cctv/"
                f"cctvStatusD{district:02d}.json"
            )
            response = client.get(url)
            response.raise_for_status()
            found = [
                parse_camera(row["cctv"], region) for row in response.json()["data"]
            ]
            listed = sum(camera["listed_on_page"] for camera in found)
            print(f"{region}: {len(found)} cameras, {listed} listed on the page")
            cameras.extend(found)

    OUTPUT.parent.mkdir(exist_ok=True)
    OUTPUT.write_text(json.dumps(cameras, indent=2))
    print(f"Saved {len(cameras)} cameras to {OUTPUT}")


if __name__ == "__main__":
    main()
