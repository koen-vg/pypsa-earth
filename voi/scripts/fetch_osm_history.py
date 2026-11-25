# SPDX-FileCopyrightText: Open Energy Transition gGmbH
#
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
How the OSM snapshots in voi/data/osm_history were made. Not part of the
workflow: the snapshots are shipped, and a fresh download does not reproduce
them exactly (see voi/README.md).

Each snapshot holds the OSM power=line/cable ways in Zambia's bounding box
with a voltage tag >= 35 kV (the ones PyPSA-Earth uses), as they were on the
given date, with their voltage/circuits/cables tags and geometry.

  --source overpass  Overpass API attic query (used for 2014-2020). Queries for
                     later dates timed out.
  --source ohsome    ohsome API full-history extraction (HeiGIT; used for
                     2022-01-01, 2024-01-01 and 2026-07-01). The download is
                     tiled, and ohsome clips geometries at tile borders, so a
                     way crossing tiles is kept as several fragments. Matching
                     to model lines is geometric, so this hardly matters, but
                     the capacity scaling of a few lines differs by up to ~6 %
                     from the Overpass version of the same date.

  python voi/scripts/fetch_osm_history.py --source ohsome 2022-01-01 2024-01-01
"""

import argparse
import gzip
import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "data" / "osm_history"
BBOX = (21.9, -18.1, 33.8, -8.2)  # lon/lat, Zambia
UA = "pypsa-zambia-voi/1.0 (research)"
V_MIN = 35  # kV


def get(url, data=None, timeout=900):
    for attempt in range(6):
        try:
            req = urllib.request.Request(url, data=data, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except Exception as e:  # noqa: BLE001
            wait = 30 * 2**attempt
            print(
                f"{url[:60]}... attempt {attempt + 1} failed ({e}); retry in {wait}s",
                flush=True,
            )
            time.sleep(wait)
    raise RuntimeError(f"giving up on {url}")


def overpass(date: str) -> list[dict]:
    x0, y0, x1, y1 = BBOX
    q = (
        f'[out:json][timeout:300][date:"{date}T00:00:00Z"];'
        f'way["power"~"^(line|cable)$"]({y0},{x0},{y1},{x1});out tags geom;'
    )
    data = urllib.parse.urlencode({"data": q}).encode()
    return get("https://overpass-api.de/api/interpreter", data)["elements"]


def ohsome_versions(step=2.0) -> list[dict]:
    """Every version of every power way with a voltage tag, 2007 - Jul 2026, in 2-degree tiles."""
    x0, y0, x1, y1 = BBOX
    feats, x = [], x0
    while x < x1:
        y = y0
        while y < y1:
            b = (
                round(x, 3),
                round(y, 3),
                round(min(x + step, x1), 3),
                round(min(y + step, y1), 3),
            )
            q = urllib.parse.urlencode(
                dict(
                    bboxes=",".join(map(str, b)),
                    time="2007-10-08,2026-07-27",
                    properties="tags",
                    filter="type:way and power in (line,cable) and voltage=*",
                )
            )
            feats += get(f"https://api.ohsome.org/v1/elementsFullHistory/geometry?{q}")[
                "features"
            ]
            y += step
        x += step
    return feats


def ohsome(feats: list[dict], date: str) -> list[dict]:
    """The way versions valid at `date`, in Overpass's element format."""
    t, els = f"{date}T00:00:00Z", []
    for f in feats:
        p = f["properties"]
        if not (p["@validFrom"] <= t < p["@validTo"]):
            continue
        g = f["geometry"]
        parts = (
            [g["coordinates"]]
            if g["type"] == "LineString"
            else g["coordinates"] if g["type"] == "MultiLineString" else []
        )
        tags = {k: v for k, v in p.items() if not k.startswith("@")}
        for coords in parts:
            els.append(
                dict(
                    type="way",
                    id=int(p["@osmId"].split("/")[1]),
                    tags=tags,
                    geometry=[dict(lon=c[0], lat=c[1]) for c in coords],
                )
            )
    return els


def first_number(x):
    try:
        return float(str(x).split(";")[0])
    except (TypeError, ValueError):
        return float("nan")


def write(date: str, elements: list[dict], source: str):
    keep = [
        dict(
            type="way",
            id=e["id"],
            tags={
                k: e["tags"][k]
                for k in ("power", "voltage", "circuits", "cables")
                if k in e["tags"]
            },
            geometry=e["geometry"],
        )
        for e in elements
        if len(e.get("geometry", [])) > 1
        and first_number(e.get("tags", {}).get("voltage")) / 1e3 >= V_MIN
    ]
    out = dict(
        date=date,
        source=source,
        note="OSM power=line/cable ways with voltage >= 35 kV in Zambia's bbox. "
        "(c) OpenStreetMap contributors, ODbL 1.0",
        elements=keep,
    )
    raw = json.dumps(out, separators=(",", ":")).encode()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{date}.json.gz").write_bytes(gzip.compress(raw, 9, mtime=0))
    print(f"{date}: {len(keep)} ways ({source})")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--source", choices=["overpass", "ohsome"], required=True)
    ap.add_argument("dates", nargs="+")
    a = ap.parse_args()
    if a.source == "overpass":
        for d in a.dates:
            write(d, overpass(d), "Overpass attic query")
    else:
        feats = ohsome_versions()
        for d in a.dates:
            write(d, ohsome(feats, d), "ohsome elementsFullHistory")
