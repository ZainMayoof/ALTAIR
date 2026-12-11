"""Every index on our planning form, accounted for. Report only: nothing here changes a result.

NDWI and MNDWI both get a water mask by the same per-scene Otsu method for the recent
Sentinel-2 year. How much of the disagreement falls on ESA WorldCover built-up (code 50)
is the evidence for using MNDWI. WorldCover is a reference, not truth, and its 2021 map is
older than the imagery.
"""

import numpy as np
import pandas as pd

from ..outputs import Recorder, markdown_table
from .classify import index_water_mask, indices
from .preprocess import REFLECTIVE, read_dn
from .stacks import Archive

BUILT_UP_CODE = 50

FORM = [   # index on our planning form, formula, bands, how it is used
    ("True colour", "red, green, blue shown as colour", "B04 B03 B02",
     "visual only: the quick-looks and the dashboard banner"),
    ("False colour", "NIR, red, green shown as colour", "B08 B04 B03",
     "visual, not computed (optional quick-look, only if asked)"),
    ("NDVI", "(NIR - red) / (NIR + red)", "B08 B04",
     "classification feature and the vegetation rule"),
    ("Moisture index", "(NIR - SWIR1) / (NIR + SWIR1)", "B08 B11",
     "identical to minus NDBI, so not used separately"),
    ("SWIR composite", "SWIR1, NIR, red shown as colour", "B11 B08 B04",
     "visual, not computed"),
    ("NDWI", "(green - NIR) / (green + NIR)", "B03 B08",
     "report only: compared with MNDWI in this file"),
    ("NDSI", "(green - SWIR1) / (green + SWIR1)", "B03 B11",
     "identical to MNDWI for Sentinel-2, and snow does not occur here"),
    ("VARI", "(green - red) / (green + red - blue)", "B03 B04 B02",
     "report only (visible bands only, like the CanSat camera)"),
    ("NDBI", "(SWIR1 - NIR) / (SWIR1 + NIR)", "B11 B08",
     "classification feature"),
    ("MNDWI", "(green - SWIR1) / (green + SWIR1)", "B03 B11",
     "classification feature and the per-scene Otsu water mask"),
]


def scene_masks(stack, settings):
    """Per-scene water masks from NDWI and MNDWI, and the thresholds used."""
    masks = {"ndwi": [], "mndwi": []}
    thresholds = {"ndwi": [], "mndwi": []}
    for scene in stack.bands:
        bands = dict(zip(REFLECTIVE, scene))
        valid = np.isfinite(scene).all(axis=0)
        found = indices(bands, settings["vari_min_denominator"])
        for name in masks:
            mask, threshold = index_water_mask(found[name], valid, settings)
            masks[name].append(np.where(valid, mask, np.nan))
            thresholds[name].append(threshold)
    return {k: np.stack(v).astype(np.float32) for k, v in masks.items()}, thresholds


def occurrence_map(masks, share):
    """Water where at least `share` of the observations were water; NaN where never observed."""
    count = np.isfinite(masks).sum(axis=0)
    fraction = np.where(count > 0, np.nansum(masks, axis=0) / np.maximum(count, 1), np.nan)
    return np.where(np.isfinite(fraction), (fraction >= share) * 1.0, np.nan)


def compare_masks(ndwi, mndwi, codes, pixel_ha):
    """Areas in hectares. codes: WorldCover map on the same grid, or None."""
    both = np.isfinite(ndwi) & np.isfinite(mndwi)
    a, m = ndwi == 1, mndwi == 1
    disagree = both & (a != m)
    built = None if codes is None else codes == BUILT_UP_CODE
    rows = [("water by NDWI", float((a & both).sum() * pixel_ha)),
            ("water by MNDWI", float((m & both).sum() * pixel_ha)),
            ("water by NDWI only", float((a & ~m & both).sum() * pixel_ha)),
            ("water by MNDWI only", float((m & ~a & both).sum() * pixel_ha)),
            ("disagreement, total", float(disagree.sum() * pixel_ha))]
    if built is not None:
        rows += [("disagreement on WorldCover built-up", float((disagree & built).sum() * pixel_ha)),
                 ("WorldCover built-up flagged as water by NDWI", float((a & built & both).sum() * pixel_ha)),
                 ("WorldCover built-up flagged as water by MNDWI", float((m & built & both).sum() * pixel_ha))]
    return rows


COVER_NAMES = {10: "tree cover", 20: "shrubland", 30: "grassland", 40: "cropland", 50: "built-up",
               60: "bare or sparse", 70: "snow and ice", 80: "water", 90: "herbaceous wetland",
               95: "mangroves", 100: "moss and lichen"}


def disagreement_by_cover(ndwi, mndwi, codes, pixel_ha):
    """What WorldCover calls the pixels where only one index says water (hectares)."""
    both = np.isfinite(ndwi) & np.isfinite(mndwi)
    rows = []
    for label, pick in [("NDWI only", (ndwi == 1) & (mndwi != 1) & both),
                        ("MNDWI only", (mndwi == 1) & (ndwi != 1) & both)]:
        found, count = np.unique(codes[pick], return_counts=True)
        for code, n in sorted(zip(found, count), key=lambda p: -p[1])[:4]:
            rows.append({"water by": label, "WorldCover class": COVER_NAMES.get(int(code), f"code {code}"),
                         "area_ha": round(float(n * pixel_ha), 1)})
    return pd.DataFrame(rows, columns=["water by", "WorldCover class", "area_ha"])


def identity_errors(composite, settings):
    """Largest difference between indices that should be identical, on a real composite."""
    bands = dict(zip(REFLECTIVE, composite))
    green, nir, swir = bands["green"], bands["nir"], bands["swir1"]
    ok = np.isfinite(green) & np.isfinite(nir) & np.isfinite(swir) & (np.minimum(
        np.minimum(green, nir), swir) > 1e-4)
    found = indices(bands, settings["vari_min_denominator"])
    moisture = (nir - swir) / (nir + swir)
    ndsi = (green - swir) / (green + swir)
    return {"moisture + NDBI": float(np.abs(moisture + found["ndbi"])[ok].max()) if ok.any() else None,
            "NDSI - MNDWI": float(np.abs(ndsi - found["mndwi"])[ok].max()) if ok.any() else None}


def report_text(rows, years, scenes, thresholds, identity, cover_note, version, by_cover=None):
    comparison = pd.DataFrame(rows, columns=["quantity", "area_ha"])
    lines = ["# Index check", "", f"- Code version: {version}",
             f"- Sentinel-2, {years[0]} to {years[1]}, {scenes} scenes, per-scene Otsu threshold "
             "on each index (the same method for both).",
             f"- WorldCover: {cover_note}", "",
             "## NDWI against MNDWI water", "", markdown_table(comparison.round(1)), ""]
    lines += [f"- Median Otsu threshold: NDWI {np.median(thresholds['ndwi']):.2f}, "
              f"MNDWI {np.median(thresholds['mndwi']):.2f}."]
    lookup = dict(rows)
    total = lookup["disagreement, total"]
    if "disagreement on WorldCover built-up" in lookup and total > 0:
        lines.append(f"- {lookup['disagreement on WorldCover built-up'] / total:.0%} of the disagreement "
                     "lies on WorldCover built-up, "
                     f"where NDWI flags {lookup['WorldCover built-up flagged as water by NDWI']:.1f} ha "
                     f"as water and MNDWI {lookup['WorldCover built-up flagged as water by MNDWI']:.1f} ha. "
                     "WorldCover is a reference, not truth: its 2021 map is older than this imagery.")
    if by_cover is not None and len(by_cover):
        lines += ["", "What WorldCover calls the pixels where only one index says water "
                  "(largest four classes each):", "", markdown_table(by_cover)]
    if "water by NDWI only" in lookup and lookup["water by NDWI only"] > 0 and by_cover is not None:
        only = by_cover[(by_cover["water by"] == "NDWI only") & (by_cover["WorldCover class"] == "water")]
        share = float(only["area_ha"].sum()) / lookup["water by NDWI only"]
        lines += ["", f"- {share:.0%} of the area that only NDWI calls water is WorldCover water. "
                  "NDWI finds "
                  f"{lookup['water by NDWI only']:.0f} ha more water than MNDWI; MNDWI finds "
                  f"{lookup['water by MNDWI only']:.0f} ha that NDWI does not. This check does not "
                  "change the classification: the satellite features stay as they are."]
    lines += ["", "## Identities", "",
              "Two form indices are algebraically the same as ones we already use. Largest "
              "absolute difference on the recent median composite:", ""]
    lines += [f"- {k}: {'not measured' if v is None else f'{v:.2e}'}" for k, v in identity.items()]
    lines += ["", "## Every index on the planning form", "",
              markdown_table(pd.DataFrame(FORM, columns=["index", "formula", "bands", "use"]))]
    return "\n".join(lines) + "\n"


def run_index_check(config):
    settings = config["analysis"]
    check = config["index_check"]
    archive = Archive.from_disk(config)
    stack = archive.stack(check["sensor"], tuple(check["years"]))
    recorder = Recorder(config, [config["paths"]["tables"] / "satellite" / "scene_log.csv"],
                        {"index_check": check, "otsu_limits": settings["otsu_limits"],
                         "water_occurrence": settings["water_occurrence"]})
    if stack is None:
        text = ("# Index check\n\nnot measured: no used Sentinel-2 scenes in "
                f"{check['years'][0]} to {check['years'][1]}.\n")
        recorder.text(text, "tables", "satellite", "index_check.md")
        return recorder.written
    recorder.inputs += archive.paths(stack.ids)
    masks, thresholds = scene_masks(stack, settings | {
        "vari_min_denominator": settings["vari_min_denominator"]})
    ndwi = occurrence_map(masks["ndwi"], settings["water_occurrence"])
    mndwi = occurrence_map(masks["mndwi"], settings["water_occurrence"])
    year = check["worldcover_year"]
    codes = read_dn(archive.covers[year])["map"] if year in archive.covers else None
    if codes is not None:
        recorder.inputs.append(archive.covers[year])
    pixel_ha = (config["satellite"]["sentinel2"]["resolution_m"] ** 2) / 10000
    rows = compare_masks(ndwi, mndwi, codes, pixel_ha)
    note = (f"{year} map, code {BUILT_UP_CODE} is built-up" if codes is not None
            else f"not measured: no WorldCover {year} map in the cache")
    text = report_text(rows, check["years"], len(stack.ids), thresholds,
                       identity_errors(stack.composite(), settings), note, recorder.version,
                       None if codes is None else disagreement_by_cover(ndwi, mndwi, codes, pixel_ha))
    recorder.text(text, "tables", "satellite", "index_check.md")
    recorder.table(pd.DataFrame(rows, columns=["quantity", "area_ha"]), "tables", "satellite",
                   "index_check_water.csv")
    return recorder.written
