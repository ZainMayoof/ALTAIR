"""Land-cover classes from satellite reflectance.

Water is decided the same way for both methods: a per-scene Otsu threshold on
MNDWI, then "water in at least half of the scenes". Land is then split by
method A (rules on indices) or method B (random forest trained on WorldCover).
"""

import numpy as np
from rasterio.enums import Resampling
from rasterio.warp import reproject
from scipy import ndimage
from skimage.filters import threshold_otsu
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import cohen_kappa_score, confusion_matrix, f1_score
from sklearn.model_selection import GroupKFold

from .preprocess import REFLECTIVE

WATER, BUILT, BARE, VEGETATION = 1, 2, 3, 4
CLASSES = {WATER: "water", BUILT: "built-up", BARE: "bare/reclaimed", VEGETATION: "vegetation"}
CLASS_KEYS = {"water": "water", "built-up": "built_up", "bare/reclaimed": "bare_reclaimed",
              "vegetation": "vegetation"}
# colour-blind-safe (Okabe-Ito)
COLOURS = {0: "#bdbdbd", WATER: "#0072b2", BUILT: "#d55e00", BARE: "#f0e442",
           VEGETATION: "#009e73"}
WORLDCOVER_CLASSES = {80: WATER, 50: BUILT, 60: BARE, 10: VEGETATION, 20: VEGETATION,
                      30: VEGETATION, 40: VEGETATION, 90: VEGETATION, 95: VEGETATION}


def safe_ratio(a, b):
    """Normalised difference. Slightly negative reflectance is clipped first."""
    a, b = np.maximum(a, 1e-4), np.maximum(b, 1e-4)
    return (a - b) / (a + b)


# The classifier learns from these three only. NDWI and VARI are computed for reports and
# checks, and must not enter features(): the change results have to stay reproducible.
FEATURE_INDICES = ("mndwi", "ndvi", "ndbi")


def indices(bands, vari_min_denominator=0.01):
    """bands: dict of reflectance arrays (blue, green, red, nir, swir1).

    VARI = (green - red) / (green + red - blue) divides by something that can reach zero over
    water and shadow: pixels with a denominator below vari_min_denominator are NaN (the value
    is config.yaml analysis.vari_min_denominator, 0.01 reflectance).
    """
    denominator = bands["green"] + bands["red"] - bands["blue"]
    vari = np.where(np.abs(denominator) >= vari_min_denominator,
                    (bands["green"] - bands["red"]) / np.where(denominator == 0, 1, denominator),
                    np.nan)
    return {"mndwi": safe_ratio(bands["green"], bands["swir1"]),
            "ndvi": safe_ratio(bands["nir"], bands["red"]),
            "ndbi": safe_ratio(bands["swir1"], bands["nir"]),
            "ndwi": safe_ratio(bands["green"], bands["nir"]),    # McFeeters NDWI
            "vari": vari}


def index_water_mask(values, valid, settings):
    """Per-scene Otsu water mask of any water index. Returns (mask, threshold used)."""
    low, high = settings["otsu_limits"]
    found = values[valid & np.isfinite(values)]
    threshold = threshold_otsu(found) if found.size and np.ptp(found) > 0 else 0.0
    if not low <= threshold <= high:
        threshold = 0.0
    return (values > threshold) & valid, float(threshold)


def water_mask(green, swir1, valid, settings):
    """Per-scene Otsu water mask from MNDWI. Returns (mask, threshold used)."""
    return index_water_mask(safe_ratio(green, swir1), valid, settings)


def features(composite):
    """(pixels, features) array from a composite of shape (bands, rows, columns)."""
    bands = dict(zip(REFLECTIVE, composite))
    found = indices(bands)
    layers = [*composite, *(found[name] for name in FEATURE_INDICES)]
    return np.stack([layer.ravel() for layer in layers], axis=1)


def worldcover_labels(codes):
    labels = np.zeros(codes.shape, np.uint8)
    for code, value in WORLDCOVER_CLASSES.items():
        labels[codes == code] = value
    return labels


def class_fractions(labels, source, target):
    """Share of each class inside every pixel of the target grid.

    labels: class values on the source grid (WorldCover on the 10 m grid). Each class is
    averaged onto the target grid (Landsat, 30 m), so a 30 m pixel gets the area share of
    every class under it. The two grids are not aligned (Landsat edges fall on 15 m), which
    averaging handles. Returns (classes, rows, columns) in the order of CLASSES.
    """
    out = np.zeros((len(CLASSES), target.height, target.width), np.float32)
    for i, value in enumerate(CLASSES):
        reproject((labels == value).astype(np.float32), out[i],
                  src_transform=source.transform, src_crs=source.crs,
                  dst_transform=target.transform, dst_crs=target.crs,
                  resampling=Resampling.average)
    return out


def pure_labels(fractions, purity):
    """Majority class of each coarse pixel, or 0 when no class fills at least `purity`.

    Mixed pixels (a road beside sand, a shore) are left out of training, because a
    30 m pixel that is 40% roof and 60% sand has no single correct label.
    """
    values = np.array(list(CLASSES), np.uint8)
    labels = values[fractions.argmax(axis=0)]
    labels[fractions.max(axis=0) < purity] = 0
    return labels


def erode_classes(labels, pixels):
    """Drop pixels near class edges, where reference labels are least reliable."""
    if not pixels:
        return labels.copy()
    out = np.zeros_like(labels)
    for value in CLASSES:
        out[ndimage.binary_erosion(labels == value, iterations=pixels)] = value
    return out


def sample_training(labels, composite, resolution, settings):
    rng = np.random.default_rng(settings["seed"])
    data = features(composite)
    flat = erode_classes(labels, settings["edge_erosion_px"]).ravel()
    usable = np.isfinite(data).all(axis=1)
    chosen = []
    for value in CLASSES:
        pool = np.flatnonzero((flat == value) & usable)
        size = min(len(pool), settings["samples_per_class"])
        chosen.append(rng.choice(pool, size, replace=False))
    chosen = np.concatenate(chosen)
    if len(np.unique(flat[chosen])) < 2:
        raise ValueError("training needs at least two classes")
    rows, columns = np.unravel_index(chosen, labels.shape)
    block = max(round(settings["block_m"] / resolution), 1)
    groups = (rows // block) * 10000 + columns // block
    return data[chosen], flat[chosen], groups


def new_forest(settings):
    return RandomForestClassifier(n_estimators=settings["trees"],
                                  min_samples_leaf=settings["min_leaf"],
                                  class_weight="balanced", random_state=settings["seed"],
                                  n_jobs=-1)


def block_cross_validation(x, y, groups, settings):
    """Predict each spatial block with a model that never saw that block."""
    folds = min(settings["folds"], len(np.unique(groups)))
    predicted = np.zeros_like(y)
    for train, test in GroupKFold(folds).split(x, y, groups):
        predicted[test] = new_forest(settings).fit(x[train], y[train]).predict(x[test])
    return predicted


def scores(truth, predicted, classes=tuple(CLASSES)):
    """Confusion matrix (rows = truth), overall accuracy, kappa and F1."""
    classes = list(classes)
    matrix = confusion_matrix(truth, predicted, labels=classes)
    present = [c for c in classes if (np.asarray(truth) == c).any()]
    f1 = f1_score(truth, predicted, labels=classes, average=None, zero_division=0)
    return {"matrix": matrix,
            "overall": float(np.mean(np.asarray(truth) == np.asarray(predicted))),
            "kappa": float(cohen_kappa_score(truth, predicted)) if len(present) > 1 else np.nan,
            "f1": {c: float(v) if c in present else np.nan for c, v in zip(classes, f1)},
            "support": {c: int((np.asarray(truth) == c).sum()) for c in classes}}


def classify_rules(composite, water, settings):
    bands = dict(zip(REFLECTIVE, composite))
    rules = settings["rules"]
    brightness = (bands["blue"] + bands["green"] + bands["red"]) / 3
    out = np.where(brightness >= rules["bare_brightness"], BARE, BUILT).astype(np.uint8)
    out[indices(bands)["ndvi"] >= rules["vegetation_ndvi"]] = VEGETATION
    return finish(out, composite, water)


def classify_forest(model, composite, water):
    """Water comes from occurrence; the forest chooses among the land classes."""
    data = features(composite)
    usable = np.isfinite(data).all(axis=1)
    out = np.zeros(len(data), np.uint8)
    if usable.any():
        probability = model.predict_proba(data[usable])
        land = model.classes_ != WATER
        out[usable] = model.classes_[land][probability[:, land].argmax(axis=1)]
    return finish(out.reshape(composite.shape[1:]), composite, water)


def finish(out, composite, water):
    """water: 1 water, 0 land, NaN never observed."""
    out[water == 1] = WATER
    out[~np.isfinite(water) | ((water == 0) & ~np.isfinite(composite).all(axis=0))] = 0
    return out
