# SPDX-FileCopyrightText: Open Energy Transition gGmbH
#
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Snapshot of the OSM power lines in Zambia's bounding box as they were on a
past date, from the ohsome API (HeiGIT's full-history OSM database).

Used only for a date in `value-of-grid-info: osm_dates` without a shipped
snapshot in value-of-grid-info/data/osm_history; the download goes to
resources/<run>/osm_history/. To pin it, copy it to the shipped snapshots.

ohsome's full-history endpoint returns every version of a way that was valid
in a time window, with its validity (@validFrom, @validTo). The query asks
for a one-day window starting at the date and keeps the versions valid at
its start. Geometries are not clipped to the bounding box; should a way still
arrive in several fragments, they are merged.

Only what the method uses is kept: power=line/cable ways with a voltage tag
>= the threshold of clean_osm_data, with their power, voltage, circuits and
cables tags. Each way becomes one element with its id, tags and geometry (a
list of lat/lon points).
"""

import gzip
import json
import time
import urllib.parse
import urllib.request
from collections import defaultdict

import pandas as pd
import value_of_grid_info as lib
from shapely import line_merge
from shapely.geometry import LineString, MultiLineString, shape
from shapely.ops import unary_union

URL = "https://api.ohsome.org/v1/elementsFullHistory/geometry"
UA = "pypsa-zambia-value-of-grid-info/1.0 (research)"
FILTER = "type:way and power in (line,cable) and voltage=*"
TAGS = ("power", "voltage", "circuits", "cables")


def download(date: str, bbox) -> list[dict]:
    """ohsome features of the way versions valid at some point on `date`."""
    end = (pd.Timestamp(date) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    q = urllib.parse.urlencode(
        dict(
            bboxes=",".join(map(str, bbox)),
            time=f"{date},{end}",
            filter=FILTER,
            properties="tags",
            clipGeometry="false",
        )
    )
    for attempt in range(6):
        try:
            req = urllib.request.Request(f"{URL}?{q}", headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=900) as r:
                return json.loads(r.read())["features"]
        except Exception as e:  # noqa: BLE001
            wait = 30 * 2**attempt
            print(
                f"ohsome {date}: attempt {attempt + 1} failed ({e}); retry in {wait}s"
            )
            time.sleep(wait)
    raise RuntimeError(f"ohsome: giving up on {date}")


def snapshot(features: list[dict], date: str, v_min_kV: float) -> list[dict]:
    """The usable ways valid at the start of `date`, one element per way (or per piece)."""
    t = f"{date}T00:00:00Z"
    parts, tags = defaultdict(list), {}
    for f in features:
        p = f["properties"]
        if not (p["@validFrom"] <= t < p["@validTo"]):
            continue
        if not lib.first_number(p.get("voltage")) / 1e3 >= v_min_kV:  # also drops NaN
            continue
        g = shape(f["geometry"])
        if isinstance(g, (LineString, MultiLineString)) and not g.is_empty:
            way = int(p["@osmId"].split("/")[1])
            parts[way].append(g)
            tags[way] = {k: p[k] for k in TAGS if k in p}
    elements = []
    for way in sorted(parts):
        g = (
            parts[way][0]
            if len(parts[way]) == 1
            else line_merge(unary_union(parts[way]))
        )
        for line in getattr(g, "geoms", [g]):
            elements.append(
                dict(
                    type="way",
                    id=way,
                    tags=tags[way],
                    geometry=[dict(lat=y, lon=x) for x, y in line.coords],
                )
            )
    return elements


def write(path, date: str, elements: list[dict], source: str, v_min_kV: float):
    out = dict(
        date=date,
        source=source,
        note=f"OSM power=line/cable ways with a voltage tag >= {v_min_kV:g} kV in Zambia's "
        "bbox. (c) OpenStreetMap contributors, ODbL 1.0",
        elements=elements,
    )
    raw = json.dumps(out, separators=(",", ":")).encode()
    with open(path, "wb") as f:
        f.write(gzip.compress(raw, 9, mtime=0))


if __name__ == "__main__":
    sm = snakemake  # noqa: F821
    date = sm.wildcards.date
    features = download(date, sm.params.bbox)
    stamp = pd.Timestamp.now("UTC").strftime("%Y-%m-%d")
    write(
        sm.output[0],
        date,
        snapshot(features, date, sm.params.v_min_kV),
        f"ohsome API elementsFullHistory, downloaded {stamp}",
        sm.params.v_min_kV,
    )
