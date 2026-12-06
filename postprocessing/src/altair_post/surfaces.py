"""Surface classes in drop images: superpixels, a rule baseline and a random forest."""

import cv2
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import ListedColormap
from skimage.segmentation import mark_boundaries, slic
from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import GroupKFold

from .contracts import CLASS_COLOURS, CLASS_IDS
from .images import rms_contrast
from .outputs import Recorder
from .satellite.classify import scores

WATER, BUILT, BARE, VEGETATION, OTHER, SHADE = (CLASS_IDS[n] for n in
                                                ["water", "built_up", "bare_reclaimed",
                                                 "vegetation", "other", "shade"])
NAMES = {v: k for k, v in CLASS_IDS.items()}
KEYS = {"w": WATER, "a": BUILT, "b": BARE, "v": VEGETATION, "s": SHADE, "o": OTHER}


def load_work_image(path, config):
    image = cv2.imread(str(path))
    if image is None:
        return None
    width = config["surfaces"]["work_width_px"]
    if image.shape[1] > width:
        image = cv2.resize(image, (width, round(image.shape[0] * width / image.shape[1])),
                           interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)


def superpixels(image, config):
    """Deterministic: the same image and settings give the same segment numbers."""
    s = config["surfaces"]
    return slic(image, n_segments=s["segments"], compactness=s["compactness"], start_label=0)


def segment_features(image, segments, vari_min_denominator=0.01):
    """Colour (RGB, HSV, excess green) and simple texture for each superpixel.

    Columns, in this order (rule_classes reads them by position, so only ever append):
    0-2 mean R, G, B | 3-5 mean H, S, V | 6 excess green | 7 gradient | 8 grey | 9 texture
    | 10 VARI = (G - R) / (G + R - B) from the mean R, G, B. NaN where the denominator is below
    vari_min_denominator (config analysis.vari_min_denominator).
    """
    rgb = image.astype(np.float32) / 255
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    hsv[:, :, 0] /= 360
    gray = rgb.mean(axis=2)
    total = rgb.sum(axis=2) + 1e-6
    excess = (2 * rgb[:, :, 1] - rgb[:, :, 0] - rgb[:, :, 2]) / total
    gradient = np.hypot(cv2.Sobel(gray, cv2.CV_32F, 1, 0), cv2.Sobel(gray, cv2.CV_32F, 0, 1))
    layers = [*np.moveaxis(rgb, 2, 0), *np.moveaxis(hsv, 2, 0), excess, gradient, gray]
    flat = segments.ravel()
    count = np.bincount(flat)
    means = [np.bincount(flat, layer.ravel()) / count for layer in layers]
    square = np.bincount(flat, (gray ** 2).ravel()) / count
    means.append(np.sqrt(np.maximum(square - means[-1] ** 2, 0)))  # texture
    red, green, blue = means[0], means[1], means[2]
    denominator = green + red - blue
    vari = np.where(np.abs(denominator) >= vari_min_denominator,
                    (green - red) / np.where(denominator == 0, 1, denominator), np.nan)
    means.append(vari)
    return np.column_stack(means)


VARI_COLUMN = 10


def rule_classes(features, config, vegetation="excess_green"):
    """Baseline from colour only. Column order follows segment_features.

    vegetation: "excess_green" (the default) or "vari", to report one against the other.
    """
    rules = config["surfaces"]["rules"]
    hue, value, excess = features[:, 3], features[:, 5], features[:, 6]
    out = np.full(len(features), BUILT)
    low, high = rules["bare_hue"]
    out[(hue >= low) & (hue <= high) & (value >= rules["bare_value"])] = BARE
    low, high = rules["water_hue"]
    out[(hue >= low) & (hue <= high) & (features[:, 4] > 0.2)] = WATER
    if vegetation == "vari":
        out[features[:, VARI_COLUMN] >= rules["vegetation_vari"]] = VEGETATION   # NaN is False
    else:
        out[excess >= rules["vegetation_excess_green"]] = VEGETATION
    out[value < rules["shadow_value"]] = SHADE   # too dark to see the surface
    return out


def load_labels(config):
    path = config["paths"]["labels"] / config["surfaces"]["labels_file"]
    return (pd.read_csv(path), path) if path.exists() else (None, None)


def training_data(config):
    """Features of every labelled superpixel from every run. Group = image."""
    labels, path = load_labels(config)
    if labels is None or labels.empty:
        return None
    x, y, groups, files = [], [], [], [path]
    excluded = []
    for number, ((run, file), part) in enumerate(labels.groupby(["run_id", "file"])):
        source = config["paths"]["runs"] / run / config["ingest"]["images_dir"] / file
        image = load_work_image(source, config) if source.exists() else None
        if image is None:
            continue
        s = config["surfaces"]
        if (part["segments"] != s["segments"]).any() or (part["compactness"] != s["compactness"]).any():
            raise ValueError(f"{file}: labels were made with other superpixel settings")
        if (config["surfaces"]["exclude_low_contrast_labels"]
                and rms_contrast(cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)) < config["images"]["min_contrast"]):
            excluded.append(file)                       # hazy or fogged: labels are not trusted
            continue
        features = segment_features(image, superpixels(image, config),
                                    config["analysis"]["vari_min_denominator"])
        x.append(features[part["segment"].to_numpy()])
        y.append(part["class"].map(CLASS_IDS).to_numpy())
        groups.append(np.full(len(part), number))
        files.append(source)
    if not x:
        return None
    return np.vstack(x), np.concatenate(y).astype(int), np.concatenate(groups), files, excluded


def forest(config):
    return RandomForestClassifier(n_estimators=config["surfaces"]["trees"],
                                  class_weight="balanced",
                                  random_state=config["surfaces"]["seed"])


def evaluate(x, y, groups, config):
    """Cross-validation split by image, never by pixel, with the rule baseline."""
    images = len(np.unique(groups))
    if images < 2 or len(np.unique(y)) < 2:
        return None
    predicted = np.zeros_like(y)
    for train, test in GroupKFold(min(config["surfaces"]["folds"], images)).split(x, y, groups):
        predicted[test] = forest(config).fit(x[train], y[train]).predict(x[test])
    classes = tuple(CLASS_IDS.values())
    return {"forest": scores(y, predicted, classes),
            "rules": scores(y, rule_classes(x, config), classes),
            "rules_vari": scores(y, rule_classes(x, config, "vari"), classes), "images": images,
            "too_few": images < config["surfaces"]["min_images"]}


def evaluation_text(result, version):
    lines = ["# Drop-image classification", "", f"- Code version: {version}",
             f"- Labelled images: {result['images']} (split by image)"]
    if result["too_few"]:
        lines.append("- TOO FEW IMAGES for these numbers to mean much.")
    if result.get("excluded"):
        lines.append(f"- Left out of training as low contrast (haze or fogged lens): "
                     f"{', '.join(result['excluded'])}")
    for method in ("forest", "rules", "rules_vari"):
        r = result[method]
        lines += ["", f"## {method}", "", f"Overall {r['overall']:.2f}, kappa {r['kappa']:.2f}", "",
                  "| truth \\ map | " + " | ".join(CLASS_IDS) + " | F1 | labelled |",
                  "|" + "---|" * (len(CLASS_IDS) + 3)]
        for i, (name, value) in enumerate(CLASS_IDS.items()):
            f1 = r["f1"][value]
            lines.append(f"| {name} | " + " | ".join(map(str, r["matrix"][i])) +
                         f" | {'not measured' if np.isnan(f1) else f'{f1:.2f}'} | "
                         f"{r['support'][value]} |")
    vegetation = CLASS_IDS["vegetation"]
    f1 = {m: result[m]["f1"][vegetation] for m in ("rules", "rules_vari")}
    show = lambda v: "not measured" if np.isnan(v) else f"{v:.2f}"
    lines += ["", "## Vegetation rule: excess green against VARI", "",
              f"- Vegetation F1 with excess green (the default rule): {show(f1['rules'])}",
              f"- Vegetation F1 with VARI (threshold provisional): {show(f1['rules_vari'])}",
              "- Excess green stays the default unless VARI is clearly better on labelled "
              "images, and the team is told before it is switched.",
              "- Humidity is never used to accept, reject or reclassify an image."]
    return "\n".join(lines) + "\n"


def run_surfaces(images_result, info, config):
    """Class map for every kept image. Without labels the rule baseline is used."""
    index, paths = images_result["index"], images_result["paths"]
    kept = [p for p, k in zip(paths, index["kept"]) if k]
    data = training_data(config)
    result = {"maps": {}, "method": None, "evaluation": None}
    if not kept:
        return result, []
    model, files = None, []
    if data is not None:
        x, y, groups, files, excluded = data
        result["excluded_low_contrast"] = excluded
        if len(np.unique(y)) > 1:
            model = forest(config).fit(x, y)
            result["evaluation"] = evaluate(x, y, groups, config)
            if result["evaluation"]:
                result["evaluation"]["excluded"] = excluded
    result["method"] = "random forest" if model else "colour rules (unvalidated baseline)"
    recorder = Recorder(config, [*info["inputs"], *kept, *files], {"surfaces": config["surfaces"]})
    run = info["run_id"]
    for path in kept:
        image = load_work_image(path, config)
        segments = superpixels(image, config)
        features = segment_features(image, segments, config["analysis"]["vari_min_denominator"])
        classes = model.predict(features) if model else rule_classes(features, config)
        result["maps"][path.name] = classes[segments].astype(np.uint8)
    colours = ListedColormap([CLASS_COLOURS[n] for n in CLASS_IDS])
    shown = list(result["maps"])[:6]
    fig, axes = plt.subplots(len(shown), 2, figsize=(9, 3.2 * len(shown)), squeeze=False)
    for row, name in zip(axes, shown):
        path = next(p for p in kept if p.name == name)
        row[0].imshow(load_work_image(path, config))
        row[1].imshow(result["maps"][name], cmap=colours, vmin=1, vmax=len(CLASS_IDS), interpolation="nearest")
        row[0].set_title(name, fontsize=8)
        row[1].set_title(result["method"], fontsize=8)
        for ax in row:
            ax.axis("off")
    fig.legend(handles=[plt.Rectangle((0, 0), 1, 1, color=CLASS_COLOURS[n], label=n)
                        for n in CLASS_IDS], loc="lower center", ncol=len(CLASS_IDS), frameon=False, fontsize=8)
    recorder.figure(fig, "figures", run, "surface_classes.png")
    if result["evaluation"]:
        recorder.text(evaluation_text(result["evaluation"], recorder.version),
                      "tables", run, "surface_accuracy.md")
    return result, recorder.written


def label_tool(run_id, file, config):
    """Interactive: point at a superpixel and press w, a, b, v, s or o. Close to save."""
    import matplotlib
    from .plotting import use_interactive_backend
    use_interactive_backend()
    import matplotlib.pyplot as plt

    path = config["paths"]["runs"] / run_id / config["ingest"]["images_dir"] / file
    image = load_work_image(path, config)
    if image is None:
        raise FileNotFoundError(f"cannot read image {path}")
    segments = superpixels(image, config)
    out = config["paths"]["labels"] / config["surfaces"]["labels_file"]
    old = pd.read_csv(out) if out.exists() else None
    chosen = {}
    if old is not None:
        mine = old[(old["run_id"] == run_id) & (old["file"] == file)]
        chosen = dict(zip(mine["segment"], mine["class"]))
    figure, ax = plt.subplots(figsize=(13, 9))
    overlay = mark_boundaries(image, segments)

    def draw():
        shown = overlay.copy()
        for segment, name in chosen.items():
            colour = np.array(matplotlib.colors.to_rgb(CLASS_COLOURS[name]))
            shown[segments == segment] = 0.45 * shown[segments == segment] + 0.55 * colour
        ax.clear()
        ax.imshow(shown)
        ax.set_title("point at a patch and press: w water, a artificial, b bare, v vegetation, "
                     "s shade, o other, x remove. Close the window to save.")
        figure.canvas.draw_idle()

    def pressed(event):
        if event.inaxes != ax or event.xdata is None:
            return
        segment = int(segments[int(event.ydata), int(event.xdata)])
        if event.key == "x":
            chosen.pop(segment, None)
        elif event.key in KEYS:
            chosen[segment] = NAMES[KEYS[event.key]]
        else:
            return
        draw()

    figure.canvas.mpl_connect("key_press_event", pressed)
    draw()
    plt.show()
    s = config["surfaces"]
    table = pd.DataFrame([{"run_id": run_id, "file": file, "segment": k, "class": v,
                           "segments": s["segments"], "compactness": s["compactness"]}
                          for k, v in sorted(chosen.items())])
    if old is not None:
        table = pd.concat([old[~((old["run_id"] == run_id) & (old["file"] == file))], table])
    out.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(out, index=False)
    return len(chosen)
