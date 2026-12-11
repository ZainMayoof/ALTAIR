"""Ground height at the tower from the Copernicus 30 m elevation model.

Needed to bring NASA POWER surface pressure (given at its grid cell's height) down to the
tower base before comparing it with the CanSat. Run once:

    python -m altair_post site-elevation

The Copernicus model is a surface model, so roofs and the tower itself can be in it. We
therefore take the median of land pixels (above site_elevation.min_m, which drops the sea)
and below site_elevation.max_m (which drops buildings) within site_elevation.radius_m of
the tower. The result and the tile used go to tables/satellite/site_elevation.json; copy
the value into environment.site_elevation_m.
"""

import json
from datetime import datetime, timezone

import numpy as np

COLLECTION = "cop-dem-glo-30"


def measure(config):
    import planetary_computer
    import pystac_client
    import rasterio
    from rasterio.windows import from_bounds

    settings = config["site_elevation"]
    tower = config["tower"]
    lat, lon = float(tower["lat"]), float(tower["lon"])
    catalog = pystac_client.Client.open(config["satellite"]["stac_url"],
                                        modifier=planetary_computer.sign_inplace)
    items = list(catalog.search(collections=[COLLECTION],
                                intersects={"type": "Point", "coordinates": [lon, lat]}).items())
    if not items:
        raise RuntimeError(f"no {COLLECTION} tile covers the tower")
    item = items[0]
    radius = settings["radius_m"]
    d_lat = radius / 111320
    d_lon = radius / (111320 * np.cos(np.radians(lat)))
    with rasterio.open(item.assets["data"].href) as source:
        window = from_bounds(lon - d_lon, lat - d_lat, lon + d_lon, lat + d_lat, source.transform)
        heights = source.read(1, window=window).astype(float)
        transform = source.window_transform(window)
    rows, columns = np.indices(heights.shape)
    xs, ys = rasterio.transform.xy(transform, rows.ravel(), columns.ravel())
    east = (np.asarray(xs) - lon) * 111320 * np.cos(np.radians(lat))
    north = (np.asarray(ys) - lat) * 111320
    inside = (east ** 2 + north ** 2 <= radius ** 2).reshape(heights.shape)
    land = inside & (heights > settings["min_m"]) & (heights < settings["max_m"])
    if land.sum() < settings["min_pixels"]:
        raise RuntimeError(f"only {int(land.sum())} land pixels near the tower "
                           f"(need {settings['min_pixels']})")
    values = heights[land]
    return {"site_elevation_m": round(float(np.median(values)), 1),
            "spread_iqr_m": [round(float(v), 1) for v in np.percentile(values, [25, 75])],
            "pixels": int(land.sum()), "collection": COLLECTION, "item": item.id,
            "tower": {"lat": lat, "lon": lon}, "settings": settings,
            "note": "Copernicus GLO-30 surface model (EGM2008 heights, about sea level); "
                    "median of land pixels near the tower, buildings excluded by max_m.",
            "measured_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def run_site_elevation(config):
    result = measure(config)
    path = config["paths"]["tables"] / "satellite" / "site_elevation.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"Ground at the tower: {result['site_elevation_m']} m "
          f"(middle half {result['spread_iqr_m'][0]} to {result['spread_iqr_m'][1]} m, "
          f"{result['pixels']} pixels, {result['item']}).")
    print(f"Written {path}. Put this value in config.yaml environment.site_elevation_m.")
    return result
