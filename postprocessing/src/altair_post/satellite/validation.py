"""Points for humans to label, and the accuracy computed from their labels.

The label files live in data/labels/ and are never overwritten. The map class
of each point is kept in a separate file so that labellers are not influenced.
"""

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from rasterio.warp import transform as warp_points

from .classify import BARE, BUILT, CLASSES, scores

LABEL_NAMES = {name: value for value, name in CLASSES.items()}


def point_files(config, name):
    labels = config["paths"]["labels"]
    return labels / f"points_{name}.csv", labels / f"points_{name}_strata.csv"


def make_points(class_map, grid, config, name):
    """Stratified random points over the map classes (created once)."""
    points_path, strata_path = point_files(config, name)
    if points_path.exists():
        return points_path
    settings = config["analysis"]["validation"]
    rng = np.random.default_rng(settings["seed"])
    present = [c for c in CLASSES if (class_map == c).any()]
    weights = {c: (class_map == c).sum() / np.isin(class_map, present).sum() for c in present}
    spare = max(settings["points_per_epoch"] - settings["min_per_class"] * len(present), 0)
    rows = []
    for value in present:
        pool = np.flatnonzero(class_map.ravel() == value)
        size = min(len(pool), settings["min_per_class"] + round(spare * weights[value]))
        for index in rng.choice(pool, size, replace=False):
            row, column = np.unravel_index(index, class_map.shape)
            rows.append({"row": row, "column": column, "stratum": value,
                         "stratum_weight": weights[value]})
    table = pd.DataFrame(rows).sample(frac=1, random_state=settings["seed"]).reset_index(drop=True)
    table["id"] = [f"P{i + 1:03d}" for i in range(len(table))]
    table["x"] = grid.left + (table["column"] + 0.5) * grid.resolution
    table["y"] = grid.top - (table["row"] + 0.5) * grid.resolution
    lon, lat = warp_points(grid.crs, "EPSG:4326", list(table["x"]), list(table["y"]))
    table["lat"], table["lon"] = np.round(lat, 6), np.round(lon, 6)
    points_path.parent.mkdir(parents=True, exist_ok=True)
    sheet = table[["id", "x", "y", "lat", "lon"]].assign(label="", labeller="", note="")
    sheet.to_csv(points_path, index=False)
    table[["id", "stratum", "stratum_weight"]].to_csv(strata_path, index=False)
    return points_path


def rgb(composite, maximum):
    """True-colour picture (rows, columns, 3) of a composite; never observed = white."""
    image = np.dstack([composite[2], composite[1], composite[0]]) / maximum
    return np.nan_to_num(np.clip(image, 0, 1), nan=1.0)


LANDSAT_PIXEL_M = 30  # the pink box always marks one Landsat pixel, the unit that is labelled


def chip(image, grid, x, y, half_m):
    """Square picture centred near (x, y), and where (x, y) falls in it (chip pixel units).

    Returns (picture, column, row, box) with box the width of one Landsat pixel in chip pixels.
    """
    half = round(half_m / grid.resolution)
    padded = np.pad(image, ((half, half), (half, half), (0, 0)), constant_values=1)
    column = int((x - grid.left) // grid.resolution)
    row = int((grid.top - y) // grid.resolution)
    # exact position of the point, with pixel centres at whole numbers
    at_column = (x - grid.left) / grid.resolution - 0.5 - column + half
    at_row = (grid.top - y) / grid.resolution - 0.5 - row + half
    return (padded[row:row + 2 * half + 1, column:column + 2 * half + 1], at_column, at_row,
            LANDSAT_PIXEL_M / grid.resolution)


def draw_chip(ax, picture, at_column, at_row, box, title):
    ax.imshow(picture, interpolation="nearest")
    ax.add_patch(plt.Rectangle((at_column - box / 2, at_row - box / 2), box, box, fill=False,
                               edgecolor="#cc79a7", linewidth=1.5))
    ax.set_title(title, fontsize=8)
    ax.axis("off")


def chips_of_point(point, pictures, half_m):
    """[(picture, column, row, box, title)] for one point, one per source."""
    return [(*chip(image, grid, point.x, point.y, half_m), f"{point.id} {name}")
            for name, (image, grid) in pictures.items()]


def maps_link(lat, lon):
    return f"https://www.google.com/maps/@{lat:.6f},{lon:.6f},300m/data=!3m1!1e3"


def chip_pages(pictures, config, name, title, recorder, after_epoch):
    """Labelling pictures, a link sheet and an offline HTML page for one epoch.

    pictures: {"Landsat 30 m": (composite, grid), "Sentinel-2 10 m": (composite, grid)}; the
    Sentinel-2 entry is given for the after epoch only (Sentinel-2 starts in 2015).
    Labels are still typed into data/labels/points_<name>.csv by people.
    """
    settings = config["analysis"]["validation"]
    maximum = config["satellite"]["quicklook_max_reflectance"]
    shown = {k: (rgb(c, maximum), g) for k, (c, g) in pictures.items()}
    points = pd.read_csv(point_files(config, name)[0])
    half_m = settings["chip_half_size_m"]
    per_page = settings.get("points_per_page", 12)
    sources = len(shown)
    columns = 3 * sources if sources > 1 else 5
    for page, start in enumerate(range(0, len(points), per_page), 1):
        batch = points.iloc[start:start + per_page]
        lines = -(-len(batch) * sources // columns)
        fig, axes = plt.subplots(lines, columns, figsize=(2.3 * columns, 2.5 * lines + 0.6),
                                 squeeze=False)
        for ax in axes.flat:
            ax.axis("off")
        cells = iter(axes.flat)
        for point in batch.itertuples():
            for *drawn, label in chips_of_point(point, shown, half_m):
                draw_chip(next(cells), *drawn, label)
        fig.suptitle(f"{title}: label the pixel in the pink box (pictures {2 * half_m:.0f} m wide, "
                     "north up)", fontsize=10)
        fig.tight_layout()
        recorder.figure(fig, "figures", "satellite", "labelling", f"{name}_{page:02d}.png", dpi=100)

    links = points[["id", "lat", "lon"]].copy()
    if after_epoch:
        links["google_maps_satellite"] = [maps_link(a, b) for a, b in zip(links["lat"], links["lon"])]
        links["how_to_check"] = "Google Maps satellite view (recent imagery)"
    else:
        links["google_maps_satellite"] = ""
        links["how_to_check"] = ("Google Earth Pro: fly to lat, lon, open Historical Imagery and pick "
                                 "a date in the epoch if one exists; otherwise use the Landsat picture")
    links[["lat", "lon"]] = links[["lat", "lon"]].map("{:.6f}".format)  # tables round to 4 places
    recorder.table(links, "tables", "satellite", "labelling", f"points_{name}_links.csv")
    page = labelling_html(points, shown, half_m, title, name, after_epoch, recorder.version)
    path = recorder.path("figures", "satellite", "labelling", f"labelling_{name}.html")
    path.write_text(page, encoding="utf-8")
    recorder.done(path)


def labelling_html(points, shown, half_m, title, name, after_epoch, version):
    """One self-contained page: pictures, coordinates and map links for every point."""
    import base64
    import io

    rows = []
    for point in points.itertuples():
        cells = []
        for *drawn, label in chips_of_point(point, shown, half_m):
            fig, ax = plt.subplots(figsize=(2.2, 2.4))
            draw_chip(ax, *drawn, label)
            buffer = io.BytesIO()
            fig.savefig(buffer, format="png", dpi=80, bbox_inches="tight")
            plt.close(fig)
            encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
            cells.append(f'<img alt="{label}" src="data:image/png;base64,{encoded}">')
        link = (f'<a href="{maps_link(point.lat, point.lon)}" target="_blank">Google Maps satellite</a>'
                if after_epoch else "Google Earth Pro, Historical Imagery")
        rows.append(f"<tr><td><b>{point.id}</b></td><td>{point.lat:.6f}, {point.lon:.6f}<br>{link}"
                    f"</td><td>{''.join(cells)}</td></tr>")
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Labelling {name}</title>
<style>body{{font-family:sans-serif;margin:1.5em;max-width:70em}}
td{{border-bottom:1px solid #ccc;padding:.4em;vertical-align:top}} img{{margin-right:.4em}}</style>
</head><body>
<h1>Labelling points: {title}</h1>
<p>For each point, decide what covers the pixel in the pink box: <b>water</b>, <b>built-up</b>,
<b>bare/reclaimed</b>, <b>vegetation</b> or <b>unsure</b>. Type it into the <code>label</code> column
of <code>data/labels/points_{name}.csv</code> (same id), with your name in <code>labeller</code>.
Read <code>docs/labelling_guide.md</code> first. Do not look at the class maps while labelling.</p>
<p>{"Pictures: Landsat 30 m (what the map used) and Sentinel-2 10 m, both medians of the epoch. The map link shows today's imagery: check it matches the epoch." if after_epoch else "Pictures: Landsat 30 m median of the epoch. For a sharper view use Google Earth Pro historical imagery from the epoch years where it exists. If nothing is clear, write unsure."}</p>
<table>{''.join(rows)}</table>
<p style="color:#777">code {version}</p></body></html>
"""


def accuracy(class_map, grid, config, name):
    """Accuracy of a map against human labels; None if nobody has labelled yet."""
    points_path, strata_path = point_files(config, name)
    if not points_path.exists():
        return None
    points = pd.read_csv(points_path, dtype={"label": str})
    points["label"] = points["label"].fillna("").str.strip().str.lower()
    points = points[points["label"] != ""]
    unknown = set(points["label"]) - set(LABEL_NAMES) - {"unsure"}
    if unknown:
        raise ValueError(f"{points_path.name}: unknown labels {sorted(unknown)}; "
                         f"use {sorted(LABEL_NAMES)} or unsure")
    points = points[points["label"] != "unsure"].merge(pd.read_csv(strata_path), on="id")
    if points.empty:
        return None
    column = ((points["x"] - grid.left) // grid.resolution).astype(int)
    row = ((grid.top - points["y"]) // grid.resolution).astype(int)
    predicted = class_map[row, column]
    truth = points["label"].map(LABEL_NAMES).to_numpy()
    result = scores(truth, predicted)
    # weight each stratum by its share of the map (points were not drawn evenly)
    correct = pd.Series(truth == predicted, index=points.index)
    by_stratum = correct.groupby(points["stratum"]).mean()
    share = points.groupby("stratum")["stratum_weight"].first()
    result["area_weighted_overall"] = float((by_stratum * share).sum() / share.sum())
    result["points"] = len(points)
    return result


GROUPS = {"built-up + bare/reclaimed": (BUILT, BARE)}  # developed land


def labelled_points(class_map, grid, config, name):
    """Labelled points with their stratum, map class and label value; None if none labelled."""
    points_path, strata_path = point_files(config, name)
    if not points_path.exists() or not strata_path.exists():
        return None
    points = pd.read_csv(points_path, dtype={"label": str})
    points["label"] = points["label"].fillna("").str.strip().str.lower()
    points = points[~points["label"].isin(["", "unsure"])]
    unknown = set(points["label"]) - set(LABEL_NAMES)
    if unknown:
        raise ValueError(f"{points_path.name}: unknown labels {sorted(unknown)}; "
                         f"use {sorted(LABEL_NAMES)} or unsure")
    points = points.merge(pd.read_csv(strata_path), on="id")
    if points.empty:
        return None
    column = ((points["x"] - grid.left) // grid.resolution).astype(int)
    row = ((grid.top - points["y"]) // grid.resolution).astype(int)
    points["mapped"] = class_map[row, column]
    points["truth"] = points["label"].map(LABEL_NAMES)
    return points


def stratified_mean(points, values, weights):
    """Estimate of a share over the whole map, and its standard error.

    The points were drawn at random inside strata (the map classes when they were made), so
    each stratum's mean is weighted by its share of the map (Stehman 2014; for a map whose
    classes are the strata this is the estimator of Olofsson et al. 2014). Strata with fewer
    than two labelled points give no variance: the standard error is then NaN.
    """
    estimate, variance, enough = 0.0, 0.0, True
    for stratum, weight in weights.items():
        inside = values[points["stratum"].to_numpy() == stratum]
        if inside.size == 0:
            return np.nan, np.nan
        estimate += weight * inside.mean()
        if inside.size < 2:
            enough = False
        else:
            variance += weight ** 2 * inside.var(ddof=1) / inside.size
    return float(estimate), float(np.sqrt(variance)) if enough else np.nan


def area_estimates(class_map, grid, config, name):
    """Area of each class corrected with human labels, with a 95% interval.

    Returns None when nobody has labelled the points yet. 'unsure' labels are left out, which
    can bias the result if unsure points are mostly one class: their number is reported.
    """
    points = labelled_points(class_map, grid, config, name)
    if points is None:
        return None
    all_points = pd.read_csv(point_files(config, name)[0], dtype={"label": str})
    unsure = int((all_points["label"].fillna("").str.strip().str.lower() == "unsure").sum())
    weights = (pd.read_csv(point_files(config, name)[1]).groupby("stratum")["stratum_weight"]
               .first())
    weights = weights / weights.sum()
    observed_ha = (class_map > 0).sum() * grid.resolution ** 2 / 10000
    hectares = grid.resolution ** 2 / 10000
    truth, mapped = points["truth"].to_numpy(), points["mapped"].to_numpy()
    overall, overall_se = stratified_mean(points, (truth == mapped).astype(float), weights)
    rows = []
    targets = {n: (v,) for v, n in CLASSES.items()} | GROUPS
    for label, values in targets.items():
        share, se = stratified_mean(points, np.isin(truth, values).astype(float), weights)
        mapped_share, _ = stratified_mean(points, np.isin(mapped, values).astype(float), weights)
        both, _ = stratified_mean(points, (np.isin(truth, values) & np.isin(mapped, values))
                                  .astype(float), weights)
        rows.append({"class": label, "points": int(np.isin(truth, values).sum()),
                     "mapped_ha": float(np.isin(class_map, values).sum() * hectares),
                     "adjusted_ha": share * observed_ha, "se_ha": se * observed_ha,
                     "ci_low_ha": (share - 1.96 * se) * observed_ha,
                     "ci_high_ha": (share + 1.96 * se) * observed_ha,
                     "users_accuracy": both / mapped_share if mapped_share else np.nan,
                     "producers_accuracy": both / share if share else np.nan})
    same = bool((points["stratum"] == points["mapped"]).all())
    return {"table": pd.DataFrame(rows), "overall": overall, "overall_se": overall_se,
            "points": len(points), "unsure": unsure, "observed_ha": float(observed_ha),
            "estimator": ("Olofsson et al. 2014 (strata are this map's classes)" if same else
                          "Stehman 2014 (points were drawn from an earlier map's classes)")}
