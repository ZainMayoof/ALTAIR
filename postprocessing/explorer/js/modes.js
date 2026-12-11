// The five modes. Each mode has two jobs:
//   scene(app)  -> what the map draws (layers, swipe, overlays)
//   side(app)   -> the plain text in the side column (built with el())
// One fact lives in one mode only, so nothing is repeated between modes.

import { lineChart, rangeStrip, shareChart, yearColumns, yearLine } from "./chart.js";
import { CLASS_COLOURS } from "./note.js";
import { NOT_MEASURED } from "./data.js";

// ------------------------------------------------------------- small helpers

export function el(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attributes)) {
    if (key === "onclick") node.addEventListener("click", value);
    else if (value !== null && value !== undefined && value !== false) node.setAttribute(key, value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function findLayer(data, match) {
  return data.layers.find(layer => Object.entries(match).every(([k, v]) => layer[k] === v)) || null;
}

// Numbers with their unit; missing values say so instead of showing 0.
export function show(value, unit = "", digits = 1) {
  if (value === null || value === undefined || Number.isNaN(value)) return "not measured";
  const text = Math.abs(value) >= 100 ? Math.round(value).toLocaleString("en-GB")
                                      : Number(value).toFixed(digits);
  return unit === "%" ? `${text}%` : unit ? `${text} ${unit}` : text;
}

function signed(value, unit, digits = 1) {
  if (value === null || value === undefined) return "not measured";
  return (value > 0 ? "+" : value < 0 ? "−" : "") + show(Math.abs(value), unit, digits);
}

function range(low, high, unit, digits = 1) {
  if (low === null || high === null || low === undefined || high === undefined) return null;
  return `${show(low, "", digits)} to ${show(high, unit, digits)}`;
}

// A row of words acting as a switch; the chosen word is underlined.
function choice(options, current, onPick) {
  return el("p", { class: "choice" }, options.map(([value, label]) =>
    el("button", { type: "button", class: value === current ? "chosen" : null,
                   "aria-pressed": String(value === current), onclick: () => onPick(value) }, label)));
}

function legend(layer) {
  if (!layer || !layer.legend) return null;
  const l = layer.legend;
  if (l.type === "categorical") {
    return el("ul", { class: "legend" }, l.items.map(item =>
      el("li", {}, el("span", { class: "swatch", style: `background:${item.colour}` }), item.label)));
  }
  const ramp = `linear-gradient(to right, ${l.colours.join(", ")})`;
  return el("div", { class: "ramp" },
    el("span", { class: "ramp-bar", style: `background:${ramp}` }),
    el("span", { class: "ramp-low" }, show(l.min, l.unit, Math.abs(l.max) < 5 ? 1 : 0)),
    el("span", { class: "ramp-high" }, show(l.max, l.unit, Math.abs(l.max) < 5 ? 1 : 0)));
}

function heading(title, question) {
  return [el("h2", {}, title), el("p", { class: "question" }, question)];
}

// Rows of "name ........ value" without a table border.
function rows(entries) {
  return el("dl", { class: "rows" }, entries.flatMap(([name, value, hint]) =>
    [el("dt", {}, name), el("dd", { title: hint || null }, value)]));
}

const CLASS_KEYS = { water: "water", built_up: "built-up", bare_reclaimed: "bare or reclaimed", vegetation: "vegetation" };

// ------------------------------------------------------------- then and now

function classLayer(data, year) {
  const years = data.layers.filter(l => l.group === "classes" && l.year !== null).map(l => l.year);
  const usable = years.filter(y => y <= year);
  const chosen = usable.length ? Math.max(...usable) : Math.min(...years);
  return findLayer(data, { group: "classes", year: chosen });
}

function latestClassYear(data) {
  return Math.max(...data.layers.filter(l => l.group === "classes" && l.year !== null).map(l => l.year));
}

const thenNow = {
  id: "then_now", title: "Then and now", key: "1",
  scene(app) {
    const { data, state } = app;
    const view = state.view;
    const year = app.ruler.year;
    const projected = app.ruler.projected.has(year);
    if (view === "change") {
      const layer = findLayer(data, { group: "change" });
      return { left: layer };
    }
    if (view === "indices") return indexScene(app, { lines: shorelineLines(data) });
    if (view === "photo") {
      return { left: findLayer(data, { group: "true_colour", epoch: "before" }),
               right: findLayer(data, { group: "true_colour", epoch: "after" }),
               swipe: { left: epochText(data, "before"), right: epochText(data, "after") },
               lines: shorelineLines(data) };
    }
    const latest = latestClassYear(data);
    const left = classLayer(data, projected ? latest : year);
    const right = findLayer(data, { group: "classes", year: latest });
    const scene = { left, right: year === latest || projected ? null : right,
                    swipe: year === latest || projected ? null : { left: String(left.year), right: String(latest) } };
    if (projected) {
      scene.caption = projectionCaption(data, year);
      scene.overlay = changedOutline(data, firstProjectionYear(data), latest);
    }
    else if (left && left.reliable === false) scene.dim = `unreliable: ${left.caveat || "see notes"}`;
    return scene;
  },
  side(app) {
    const { data, state } = app;
    const year = app.ruler.year;
    const pick = view => { state.view = view; app.render(); };
    const options = [["classes", "Land cover"], ["photo", "Photo"], ["change", "What changed"],
                     ...(findLayer(data, { group: "index" }) ? [["indices", "Indices"]] : [])];
    const out = [...heading("Then and now", "How much water became land, and what is it now?"),
                 choice(options, state.view, pick)];
    if (state.view === "change") {
      out.push(legend(findLayer(data, { group: "change" })), changeNote(data));
      return out;
    }
    if (state.view === "indices") {
      out.push(...indexBlock(app));
      return out;
    }
    if (state.view === "photo") {
      out.push(el("p", { class: "quiet" }, "Landsat median image of each period. Drag the line to compare."));
      if (data.shorelines) out.push(el("p", { class: "quiet" }, "Lines: shoreline then (dashed) and now."));
      return out;
    }
    out.push(legend(classLayer(data, latestClassYear(data))));
    out.push(app.ruler.projected.has(year) ? projectionBlock(data, year, app) : areaBlock(data, year));
    return out;
  },
};

function epochText(data, key) {
  const years = data.grid.epochs && data.grid.epochs[key];
  return years ? `${years[0]}–${years[1]}` : key;
}

function shorelineLines(data) {
  if (!data.shorelines) return [];
  return data.shorelines.features.filter(f => f.geometry && f.geometry.type === "LineString").map(f => ({
    points: f.geometry.coordinates,
    colour: f.properties.epoch === "before" ? "#13213C" : "accent",
    dash: f.properties.epoch === "before" ? [4, 3] : [],
    width: 1.4,
  }));
}

function areaBlock(data, year) {
  const table = data.tables.area_timeseries;
  if (!table) return el("p", { class: "quiet" }, "Areas: not measured (no area table exported).");
  const study = table.filter(r => r.year === year && (r.aoi === "study" || r.aoi === data.grid.aoi_name));
  if (!study.length) return el("p", { class: "quiet" }, `${year}: no usable satellite scenes.`);
  const scenes = study[0].n_scenes;
  return el("div", {}, el("h3", {}, `${year}, ${scenes} scene${scenes === 1 ? "" : "s"}`),
    rows(study.map(r => [CLASS_KEYS[r.class] || r.class, `${show(r.area_ha, "ha", 0)}  ${show(100 * r.fraction, "%", 0)}`,
                         range(r.ci_low, r.ci_high, "ha", 0) ? `95% range ${range(r.ci_low, r.ci_high, "ha", 0)}` : null])));
}

// The words above the map in a projected year: what it is and what the map shows.
function projectionCaption(data, year) {
  const first = firstProjectionYear(data), last = latestClassYear(data);
  return { title: `${year ? year + ": " : ""}prediction from the trend, shares only`,
           detail: `Map: ${last}, the last real year. Dark outline: land that changed class ${first}–${last}, ` +
                   "where the trend comes from." };
}

function firstProjectionYear(data) {
  const table = data.tables.projection_shares;
  const observed = (table || []).filter(r => r.kind === "observed").map(r => r.year);
  return observed.length ? Math.min(...observed) : null;
}

// Navy edge around pixels whose class changed between two real years (built-up and
// bare count as one, "developed", because the two are often confused). Cached.
const outlineCache = {};
function changedOutline(data, from, to) {
  const pixels = data.pixels;
  if (!pixels || !pixels.classes || from === null) return null;
  const key = `${from}-${to}`;
  if (outlineCache[key]) return outlineCache[key];
  const { width, height } = data.grid, size = width * height;
  const a = pixels.years.indexOf(from), b = pixels.years.indexOf(to);
  if (a < 0 || b < 0) return null;
  const group = v => (v === 3 ? 2 : v);
  const changed = new Uint8Array(size);
  for (let i = 0; i < size; i++) {
    const p = pixels.classes[a * size + i], q = pixels.classes[b * size + i];
    changed[i] = p > 0 && q > 0 && group(p) !== group(q) ? 1 : 0;
  }
  const canvas = document.createElement("canvas");
  canvas.width = width; canvas.height = height;
  const context = canvas.getContext("2d");
  const image = context.createImageData(width, height);
  const at = (c, r) => c >= 0 && r >= 0 && c < width && r < height && changed[r * width + c] === 1;
  for (let r = 0; r < height; r++) {
    for (let c = 0; c < width; c++) {
      if (!at(c, r)) continue;
      if (at(c - 1, r) && at(c + 1, r) && at(c, r - 1) && at(c, r + 1)) continue;
      image.data.set([19, 33, 60, 255], (r * width + c) * 4);
    }
  }
  context.putImageData(image, 0, 0);
  outlineCache[key] = canvas;
  return canvas;
}

const SHARE_COLOURS = { water: "#0072b2", "built-up": "#d55e00", "bare/reclaimed": "#b59a00",
                        "developed (built-up + bare)": "#d55e00", vegetation: "#009e73" };
const projectionArea = { value: null };

// Line chart of class shares, real years then the projection, for one area.
function shareBlock(data, year, scheme, app) {
  const table = data.tables.projection_shares;
  const areas = [...new Set(table.map(r => r.area))];
  const area = areas.includes(projectionArea.value) ? projectionArea.value : areas[0];
  const here = table.filter(r => r.area === area && r.scheme === scheme);
  const classes = [...new Set(here.map(r => r.class))];
  const series = classes.map(name => ({
    name, colour: SHARE_COLOURS[name] || "#586378",
    points: here.filter(r => r.class === name).sort((p, q) => p.year - q.year).map(r => ({
      year: r.year, share: r.share, low: r.ci_low, high: r.ci_high, projected: r.kind === "projected" })),
  }));
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "chart share-chart");
  svg.setAttribute("aria-label", `share of each class over the years, ${area}`);
  requestAnimationFrame(() => shareChart(svg, { series, year, label: `Share of ${area}, solid real, dashed trend` }));
  return [areas.length > 1 ? choice(areas.map(x => [x, x]), area, v => { projectionArea.value = v; app.render(); }) : null,
          svg];
}

// Per class: share now (last mapped year), share in the projected year, and the
// change. Shares of the whole area only: the trend cannot say which spot changes.
const projectionScheme = { value: "3 classes" };

function projectionBlock(data, year, app) {
  const table = data.tables.projection_shares;
  if (!table) return el("p", { class: "quiet" }, "Projection: not measured.");
  const hectaresPerPixel = data.grid.resolution_m ** 2 / 10000;
  const schemes = [...new Set(table.map(r => r.scheme))];
  const scheme = schemes.includes(projectionScheme.value) ? projectionScheme.value : schemes[0];
  const blocks = [el("p", { class: "quiet" }, `Share of each class in ${year} if the 2013–2026 trend continues.`),
    schemes.length > 1 ? choice(schemes.map(x => [x, x]), scheme,
                                v => { projectionScheme.value = v; app.render(); }) : null,
    ...shareBlock(data, year, scheme, app)];
  for (const area of [...new Set(table.map(r => r.area))]) {
    const rowsHere = table.filter(r => r.area === area && r.scheme === scheme);
    const future = rowsHere.filter(r => r.year === year && r.kind === "projected");
    const observedYears = rowsHere.filter(r => r.kind === "observed").map(r => r.year);
    if (!future.length || !observedYears.length) continue;
    const now = Math.max(...observedYears);
    const reliable = String(future[0].reliable).trim().toLowerCase() === "reliable";
    blocks.push(el("h3", { class: reliable ? null : "unreliable" },
                   `${area}${reliable ? "" : " (not reliable: failed its backtest)"}`));
    const cells = [el("span", {}), el("span", { class: "head" }, String(now)),
                   el("span", { class: "head" }, String(year)), el("span", { class: "head" }, "change")];
    for (const r of future) {
      const before = rowsHere.find(x => x.year === now && x.class === r.class && x.kind === "observed");
      const points = before ? 100 * (r.share - before.share) : null;
      const hectares = before && r.pixels != null ? (r.share - before.share) * r.pixels * hectaresPerPixel : null;
      const spread = range(r.ci_low != null ? 100 * r.ci_low : null, r.ci_high != null ? 100 * r.ci_high : null, "%", 0);
      cells.push(el("span", { class: "name" }, r.class),
                 el("span", {}, before ? show(100 * before.share, "%", 0) : "not measured"),
                 el("span", { title: spread ? `95% range ${spread}` : null }, show(100 * r.share, "%", 0)),
                 el("span", { class: points === null ? "nm" : points > 0.5 ? "up" : points < -0.5 ? "down" : null,
                              title: hectares !== null ? `${signed(hectares, "ha", 0)}` : null },
                    points === null ? "not measured" : signed(points, "pts", 1)));
    }
    blocks.push(el("div", { class: "columns four" }, cells));
  }
  return el("div", {}, blocks);
}

function changeNote(data) {
  const pixels = data.pixels;
  if (!pixels || !pixels.transition) return null;
  const hectares = data.grid.resolution_m ** 2 / 10000;
  const count = value => pixels.transition.reduce((n, v) => n + (v === value ? 1 : 0), 0) * hectares;
  return rows([["water to built-up", show(count(3), "ha", 0)], ["water to bare", show(count(4), "ha", 0)],
               ["water to vegetation", show(count(5), "ha", 0)], ["land to water", show(count(6), "ha", 0)]]);
}

// ------------------------------------------------------------- heat

const HEAT_ALPHA = 0.75;   // heat colours stay readable, streets and coast show through

const heat = {
  id: "heat", title: "Heat", key: "2",
  scene(app) {
    const { data, state } = app;
    const group = state.measure;
    const pick = epoch => findLayer(data, { group, season: state.season, epoch });
    const markers = (data.tables.transect_stops || []).filter(r => r.lat != null && r.lon != null)
      .map(r => ({ lat: r.lat, lon: r.lon, label: `${r.site_type}: air ${show(r.temp_c, "°C")}` }));
    // Heat is measured in 100 m Landsat pixels. It is drawn see-through on a sharper photo of the
    // same time: Landsat 30 m for the old years, Sentinel-2 10 m for today.
    const photoThen = findLayer(data, { group: "true_colour", epoch: "before" });
    const photoNow = findLayer(data, { id: "true_colour_now" }) || findLayer(data, { group: "true_colour", epoch: "after" });
    const seeThrough = { leftBase: photoThen, rightBase: photoNow, alpha: HEAT_ALPHA };
    if (group === "priority") return { left: findLayer(data, { group: "priority" }), markers, leftBase: photoNow, alpha: HEAT_ALPHA };
    if (group === "index") return indexScene(app, { markers, ...seeThrough, alpha: INDEX_ALPHA });
    return { left: pick("before"), right: pick("after"), swipe: { left: "then", right: "now" }, markers, ...seeThrough };
  },
  side(app) {
    const { data, state } = app;
    const redraw = () => app.render();
    const out = [...heading("Surface heat", "How much hotter is the ground where the water used to be?"),
      choice([["aug_oct", "August–October"], ["december", "December"]], state.season,
             v => { state.season = v; redraw(); }),
      choice([["heat", "Surface °C"], ["relative_heat", "Above open water"],
              ...(findLayer(data, { group: "priority" }) ? [["priority", "Where to look first"]] : []),
              ...(findLayer(data, { group: "index" }) ? [["index", "Indices"]] : [])], state.measure,
             v => { state.measure = v; redraw(); })];
    if (state.measure === "index") {
      out.push(...indexBlock(app), heatIndexBlock(data));
      return out;
    }
    out.push(legend(state.measure === "priority" ? findLayer(data, { group: "priority" })
             : findLayer(data, { group: state.measure, season: state.season, epoch: "after" })));
    if (state.measure === "priority") {
      out.push(el("p", { class: "quiet" }, "Reclaimed land only, Aug–Oct, recent years. Hottest third: look here first. Coolest third: a benchmark of what reclaimed land can be. One indicator, surface heat; not a score and not a plan."));
    }
    out.push(classTemperatures(data, state.season), transitionBlock(data, state.season));
    out.push(heatIndexBlock(data));
    out.push(transectBlock(data, state.season));
    out.push(el("p", { class: "quiet" }, "Landsat land surface at about 10:30 local time. Not air temperature. " +
      "Heat is measured in 100 m pixels, so it looks soft; the photo under it is sharper (Landsat 30 m then, Sentinel-2 10 m now)."));
    return out;
  },
};

// What the surface is like on the hottest and coolest third of reclaimed land (indices).
function heatIndexBlock(data) {
  const table = findLayer(data, { group: "priority" })?.index_by_third;
  if (!table || !Object.keys(table).length) return null;
  const words = INDEX_WORDS;
  return el("div", {}, el("h3", {}, "Hottest vs coolest reclaimed land, indices"),
    rows([["", "hottest → coolest third"],
          ...Object.entries(table).map(([name, v]) => [`${name.toUpperCase()} (${words[name]})`,
            `${show(v.hottest, "", 2)} → ${show(v.coolest, "", 2)}`])]),
    el("p", { class: "quiet" }, "Medians, recent Landsat period, Aug–Oct. How to read: higher NDVI = more plants; higher NDBI = more roofs and dry fill; lower MNDWI or NDWI = a drier surface. Small differences mean the index does not explain the heat gap."));
}

// The team's own ground stops, beside the satellite surface at the same place.
function transectBlock(data, season) {
  const stops = data.tables.transect_stops;
  if (!stops || !stops.length) return el("p", { class: "quiet" }, "Ground transect: not measured.");
  const key = season === "december" ? "lst_december_c" : "lst_aug_oct_c";
  return el("div", {}, el("h3", {}, "Our ground stops"),
    el("div", { class: "columns" },
      el("span", {}), el("span", { class: "head" }, "air at 1.5 m"),
      el("span", { class: "head" }, "ground surface at about 10:30"),
      stops.flatMap(r => [el("span", { class: "name", title: r.note || null }, r.site_type),
                          el("span", {}, show(r.temp_c, "°C")),
                          el("span", { title: r[`satellite_note_${season}`] || null }, show(r[key], "°C"))])),
    el("p", { class: "quiet" }, "Air read by hand; ground surface from Landsat, a median over many days. Different things, side by side."));
}

function classTemperatures(data, season) {
  const table = data.tables.thermal_class_summary;
  if (!table) return el("p", { class: "quiet" }, "Temperature by land cover: not measured.");
  const here = table.filter(r => r.area === "study" && r.season === season);
  const classes = [...new Set(here.map(r => r.class))];
  const value = (cls, epoch) => here.find(r => r.class === cls && r.epoch === epoch) || {};
  const cellFor = r => r.lst_median_c === null || r.lst_median_c === undefined
    ? el("span", { class: "nm", title: "too few pixels of this class to measure" }, "not measured")
    : el("span", { title: range(r.ci_low_c, r.ci_high_c, "°C") ? `95% range ${range(r.ci_low_c, r.ci_high_c, "°C")}` : null },
                          show(r.lst_median_c, "°C"));
  return el("div", {}, el("h3", {}, "Median surface by land cover"),
    el("div", { class: "columns" },
      el("span", {}), el("span", { class: "head" }, "then"), el("span", { class: "head" }, "now"),
      classes.flatMap(cls => [el("span", { class: "name" }, CLASS_KEYS[cls] || cls),
                              cellFor(value(cls, "before")), cellFor(value(cls, "after"))])));
}

const GROUP_NAMES = { water_to_built: "water to built-up", water_to_bare: "water to bare",
  water_to_vegetation: "water to vegetation", stable_water: "stable water", stable_land: "stable land" };

function transitionBlock(data, season) {
  const table = data.tables.thermal_transitions;
  if (!table) return null;
  const here = table.filter(r => r.area === "study" && r.season === season && r.group !== "stable_land");
  if (!here.length) return null;
  return el("div", {}, el("h3", {}, "Warming beyond land that stayed land"),
    rows(here.map(r => [GROUP_NAMES[r.group] || r.group, signed(r.change_vs_stable_land_c, "°C"),
                         range(r.vs_stable_ci_low_c, r.vs_stable_ci_high_c, "°C")
                           ? `95% range ${range(r.vs_stable_ci_low_c, r.vs_stable_ci_high_c, "°C")}, ${r.n_pixels} pixels` : null])));
}

// ------------------------------------------------------------- what if

const TARGET_NAMES = { vegetation: "Vegetation", built_up: "Buildings", bare_reclaimed: "Bare fill" };

const whatIf = {
  id: "what_if", title: "What if", key: "3",
  scene(app) {
    const { data } = app;
    const base = findLayer(data, { group: "heat", season: "aug_oct", epoch: "after" });
    // Same as Heat: the 100 m heat see-through on today's 10 m Sentinel-2 photo.
    const photo = findLayer(data, { id: "true_colour_now" }) || findLayer(data, { group: "true_colour", epoch: "after" });
    const under = { leftBase: photo, alpha: HEAT_ALPHA };
    if (data.whatif.status !== "ok") return { left: base, ...under };
    return { left: base, overlay: app.paint.canvas(), paint: true, ...under };
  },
  side(app) {
    const { data } = app;
    const out = heading("What if", "Paint a land use on reclaimed land and see the surface respond.");
    if (data.whatif.status !== "ok") {
      out.push(el("p", { class: "unavailable" }, data.whatif.status.replace(/^not run: /, "Not available: ")));
      return out;
    }
    const paint = app.paint;
    out.push(choice(data.whatif.targets.map(t => [t, TARGET_NAMES[t] || t]), paint.target,
                    t => { paint.setTarget(t); app.render(); }));
    out.push(choice([[1, "Fine"], [3, "Medium"], [6, "Broad"]], paint.brush,
                    b => { paint.brush = b; app.render(); }));
    const result = paint.summary();
    out.push(rows([
      ["Painted", show(result.hectares, "ha", 1)],
      ["Mean change there", result.count ? signed(result.mean, "°C") : "paint to see"],
      ["Over all reclaimed land", result.count && result.reclaimedMean !== null ? signed(result.reclaimedMean, "°C", 2) : "—"],
      ["Typical model error", `± ${show(data.whatif.rmse_k ?? data.whatif.model.cv_rmse_k, "°C")} per pixel`],
    ]));
    if (data.pixels?.index) {
      const reclaimed = data.pixels.reclaimed;
      const where = result.count ? i => paint.painted[i] === 1 : i => !reclaimed || reclaimed[i] === 1;
      out.push(el("h3", {}, result.count ? "The painted area today, indices" : "Reclaimed land today, indices"),
        rows(["ndvi", "ndbi", "mndwi", "vari"].map(n => [`${INDEX_INFO[n][0]} (${INDEX_WORDS[n]})`,
          show(indexMedian(data, n, where), "", 2)])),
        el("p", { class: "quiet" }, "Medians, Landsat 2022–2026, Aug–Oct. Low NDVI and VARI: few plants now, so painting vegetation is a real change. Maps: Heat › Indices."));
    }
    out.push(el("p", { class: "choice" }, el("button", { type: "button", onclick: () => { paint.clear(); app.render(); } },
                                           "Clear painting")));
    const m = data.whatif.model || {};
    out.push(el("p", { class: "quiet", title: m.note || null },
      `Model: ${m.kind}, explains ${show(m.cv_r2 == null ? null : 100 * m.cv_r2, "%", 0)} of the differences between places (tested on unseen blocks). ` +
      "Aug–Oct surface, not air."));
    out.push(el("p", { class: "hint" }, "Paint inside the gold outline (reclaimed land). Hold Shift to move the map."));
    return out;
  },
};

// Painting state lives outside the modes so it survives switching modes.
export class Painter {
  constructor(data) {
    this.data = data;
    const { width, height } = data.grid;
    this.painted = new Uint8Array(width * height);
    this.target = (data.whatif.targets || [])[0];
    this.brush = 3;
    this.offscreen = document.createElement("canvas");
    this.offscreen.width = width;
    this.offscreen.height = height;
  }
  delta() { return this.data.whatif.delta[this.target]; }
  // Painting is allowed on reclaimed land where the model gives a change.
  allowed(i) {
    const reclaimed = this.data.pixels && this.data.pixels.reclaimed;
    return this.delta()[i] !== -32768 && (!reclaimed || reclaimed[i] === 1);
  }
  setTarget(target) { this.target = target; }
  clear() { this.painted.fill(0); }

  // Paint a round brush; only pixels where the model allows the change count.
  paintAt(column, row) {
    const { width, height } = this.data.grid;
    const delta = this.delta();
    const r = this.brush;
    for (let dy = -r; dy <= r; dy++) {
      for (let dx = -r; dx <= r; dx++) {
        const c = Math.floor(column) + dx, w = Math.floor(row) + dy;
        if (dx * dx + dy * dy > r * r || c < 0 || w < 0 || c >= width || w >= height) continue;
        const i = w * width + c;
        if (this.allowed(i)) this.painted[i] = 1;
      }
    }
  }

  summary() {
    const delta = this.delta();
    const reclaimed = this.data.pixels && this.data.pixels.reclaimed;
    // "Over all reclaimed land": the painted change spread over every reclaimed pixel
    // (unpainted reclaimed pixels count as no change).
    let count = 0, sum = 0, reclaimedCount = 0;
    for (let i = 0; i < this.painted.length; i++) {
      if (reclaimed && reclaimed[i]) reclaimedCount++;
      if (this.painted[i] && this.allowed(i)) { count++; sum += delta[i] / 100; }
    }
    const hectares = count * this.data.grid.resolution_m ** 2 / 10000;
    return { count, hectares, mean: count ? sum / count : null,
             reclaimedMean: reclaimedCount ? sum / reclaimedCount : null };
  }

  // Where painting is allowed: a faint tint, with its edge drawn firmly so the
  // reclaimed land reads as an outlined shape. Painted pixels show their change.
  canvas() {
    const { width, height } = this.data.grid;
    const context = this.offscreen.getContext("2d");
    const image = context.createImageData(width, height);
    const delta = this.delta();
    const allowed = i => i >= 0 && i < delta.length && this.allowed(i);
    for (let i = 0; i < delta.length; i++) {
      if (!allowed(i)) continue;
      const column = i % width;
      const edge = (column === 0 || !allowed(i - 1)) || (column === width - 1 || !allowed(i + 1)) ||
                   !allowed(i - width) || !allowed(i + width);
      const [r, g, b, a] = this.painted[i] ? changeColour(delta[i] / 100)
                         : edge ? [229, 174, 65, 235] : [229, 174, 65, 55];
      image.data.set([r, g, b, a], i * 4);
    }
    context.putImageData(image, 0, 0);
    return this.offscreen;
  }
}

// Blue = cooler, orange = hotter (PuOr-like, colour-blind safe), 0 = pale.
function changeColour(value) {
  const t = Math.max(-1, Math.min(1, value / 6));
  const cool = [45, 0, 75], warm = [179, 88, 6], pale = [247, 247, 247];
  const end = t < 0 ? cool : warm;
  const f = Math.abs(t);
  return [...pale.map((p, i) => Math.round(p + (end[i] - p) * f)), 235];
}

// ------------------------------------------------------------- the drop

const drop = {
  id: "drop", title: "The drop", key: "4",
  scene(app) {
    const { data } = app;
    const base = findLayer(data, { id: "true_colour_now" }) || findLayer(data, { group: "true_colour", epoch: "after" }) ||
                 findLayer(data, { group: "classes", year: latestClassYear(data) });
    const lines = (data.footprints?.features || []).filter(f => f.geometry?.type === "Polygon")
      .map(f => ({ points: f.geometry.coordinates[0], colour: "accent", width: 1.5 }));
    // The area whose land-cover history is shown in the panel.
    const site = data.dropHistory?.ground?.site;
    if (site && site.radius_m) lines.push({ points: circle(site.lat, site.lon, site.radius_m), colour: "#0072b2", width: 1.5, dash: [5, 4] });
    const markers = [];
    const tower = data.grid.tower;
    if (tower && tower.lat != null && tower.lon != null) {
      markers.push({ ...tower, label: !data.grid.tower_confirmed ? "tower (position not confirmed)"
        : "Four Seasons tower" });
    }
    const fix = lastFix(data.tables.telemetry);
    if (fix) markers.push({ ...fix, label: "last GPS fix" });
    const { zones } = landingZones(data);
    zones.forEach(z => lines.push({ points: z.ring, colour: "accent", width: 1.5 }));
    // Zoom to the tower and the landing rings (with room around them).
    let focus = null;
    const points = [...zones.flatMap(z => z.ring), ...markers.map(m => [m.lon, m.lat])];
    if (points.length) {
      const lons = points.map(p => p[0]), lats = points.map(p => p[1]);
      const padLon = Math.max(Math.max(...lons) - Math.min(...lons), 0.01) * 0.6;
      const padLat = Math.max(Math.max(...lats) - Math.min(...lats), 0.01) * 0.6;
      focus = [Math.min(...lons) - padLon, Math.min(...lats) - padLat,
               Math.max(...lons) + padLon, Math.max(...lats) + padLat];
    }
    const scene = { left: base, lines, markers, labels: zones.map(z => z.label), focus };
    return { ...scene, ...landingView(app, base) };
  },
  side(app) {
    const { data } = app;
    const f = data.flight || {};
    const dropped = f.flight_detected === true;
    const day = (f.start_utc || "").slice(0, 10);
    if (adding.open) return [addBlock(app)];
    const noTelemetry = f.kind === "no_telemetry";
    const out = heading(dropped ? "The drop" : noTelemetry ? "No telemetry came back" : "Ground test, no drop",
                        dropped ? `Run ${f.run_id}, ${day}`
                        : noTelemetry ? `Run ${f.run_id}. Height, descent and in-can readings: not measured. Satellite results and ground stops still stand.`
                        : `Run ${f.run_id || "not recorded"}, ${day}. No release was detected.`);
    // Say what this page is for, before any numbers.
    out.push(el("p", { class: "purpose" }, dropped
      ? "Our CanSat's fall from the tower: how high it was released, how fast it came down, what its sensors read on the way" +
        ((app.data.images || []).length ? ", and the photos it took" : "") + ". Drag along the chart to replay it. " +
        "It has no GPS, so where it landed is estimated from the wind model (rings), not measured."
      : "This page will replay our CanSat's drop from the tower: release height, descent speed and sensor readings, plus photos if the camera takes any. " +
        "Everything here works from temperature, humidity and pressure alone; the maps come from satellites. " +
        "The CanSat has no GPS, so where it lands is estimated from the wind model, not measured. " +
        `There is no drop yet, so it shows the ground test of ${day || "an earlier day"} to prove the pipeline works, and the rings show where the can may land.`));
    const later = [];   // charts drawn once the column has its size
    out.push(...crossCheckBlock(app, later));
    out.push(...descentNote(data));
    const telemetry = data.tables.telemetry || [];
    // SVG elements need the SVG namespace, so this one is not made with el().
    const chartBox = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    chartBox.setAttribute("class", "chart");
    chartBox.setAttribute("aria-label", "time series; drag to scrub");
    const readout = el("p", { class: "readout" }, "Drag along the chart.");
    const photo = el("figure", { class: "photo" });
    out.push(chartBox, readout, photo, ...airBlock(data, later), ...groundHistoryBlock(data, later));
    if (dropped) {
      out.push(rows([
        ["Release height", withUncertainty(f.release_height_m, "m")],
        ["Descent rate", withUncertainty(f.descent_rate_ms, "m/s"), "Team target 5 to 7.37 m/s (CDR)"],
        ["Packets", f.packet_delivery?.value != null ? show(100 * f.packet_delivery.value, "%", 0) : `not measured${f.packet_delivery?.reason ? ": " + f.packet_delivery.reason : ""}`],
      ]));
    }
    const placed = (data.footprints?.features || []).length;
    out.push(el("p", { class: "quiet" }, placed
      ? `${placed} photo footprint${placed === 1 ? "" : "s"} outlined on the map.`
      : "Photos on the map: not placed (no georeferenced photos)."));
    const landing = landingZones(data);
    if (landing.zones.length) {
      out.push(el("p", { class: "quiet" },
        `Rings: where 90% of modelled landings fall for a ${landing.heights.join(", ")} m release ` +
        `(December wind, ${landing.spots} model runs${data.grid.tower?.release_offset_m ? `, released from any side within ${data.grid.tower.release_offset_m} m of the tower centre` : ""}). ` +
        `Where it may land, not where it landed: the CanSat has no GPS.`));
    }
    out.push(groundBlock(data), referenceBlock(data), profileBlock(data), linkBlock(data));
    // The chart needs its final size, so draw it after the column is on screen.
    requestAnimationFrame(() => { drawDropChart(app, chartBox, readout, photo, telemetry, dropped); later.forEach(draw => draw()); });
    return out;
  },
};

// Landing zones from the wind-drift model, around the tower. For each release
// height, the ellipse that holds 90% of the modelled landing spots (from their
// mean and spread). Only the measured height is shown once the drop gives one.
const ZONE_SHARE = 0.9;
function landingZones(data) {
  const table = data.tables.twin_landing_points;
  const tower = data.grid.tower;
  if (!table || !table.length || !tower || tower.lat == null) return { zones: [], heights: [], spots: 0 };
  const option = table[0].option;
  const rows = table.filter(r => r.option === option && r.east_m != null && r.north_m != null);
  let heights = [...new Set(rows.map(r => r.height_m))].sort((a, b) => a - b);
  const measured = data.flight?.release_height_m?.value;
  if (measured != null && heights.length) {
    heights = [heights.reduce((a, b) => Math.abs(b - measured) < Math.abs(a - measured) ? b : a)];
  }
  const perDegree = 111320, cosLat = Math.cos(tower.lat * Math.PI / 180);
  const toLonLat = (e, n) => [tower.lon + e / (perDegree * cosLat), tower.lat + n / perDegree];
  const scale = Math.sqrt(-2 * Math.log(1 - ZONE_SHARE));   // 90% of a 2-D normal spread
  const zones = heights.map(height => {
    const here = rows.filter(r => r.height_m === height);
    const n = here.length;
    const me = here.reduce((s, r) => s + r.east_m, 0) / n, mn = here.reduce((s, r) => s + r.north_m, 0) / n;
    let see = 0, snn = 0, sen = 0;
    for (const r of here) { const e = r.east_m - me, q = r.north_m - mn; see += e * e; snn += q * q; sen += e * q; }
    see /= n; snn /= n; sen /= n;
    // Unknown release side: a start anywhere on a circle of this radius adds r²/2 to each axis.
    const offset = tower.release_offset_m || 0;
    see += offset * offset / 2; snn += offset * offset / 2;
    const mid = (see + snn) / 2, gap = Math.sqrt(((see - snn) / 2) ** 2 + sen ** 2);
    const major = Math.sqrt(mid + gap) * scale, minor = Math.sqrt(Math.max(mid - gap, 0)) * scale;
    const angle = 0.5 * Math.atan2(2 * sen, see - snn);
    const ring = [];
    for (let k = 0; k <= 64; k++) {
      const t = 2 * Math.PI * k / 64;
      const e = me + major * Math.cos(t) * Math.cos(angle) - minor * Math.sin(t) * Math.sin(angle);
      const q = mn + major * Math.cos(t) * Math.sin(angle) + minor * Math.sin(t) * Math.cos(angle);
      ring.push(toLonLat(e, q));
    }
    // label at the ring's southern-most point, where it does not cover the tower
    const low = ring.reduce((a, b) => b[1] < a[1] ? b : a);
    return { height, ring, label: { lon: low[0], lat: low[1], text: `${height} m` }, spots: n };
  });
  return { zones, heights, spots: zones.reduce((s, z) => s + z.spots, 0) };
}

// ------------------------------------------------------------- adding drop files
// A quiet link at the foot of The drop. The files are checked by the explorer's own
// server on this computer (python -m altair_post explore), then saved as a new run
// folder and analysed. Nothing leaves the computer; an existing run is never replaced.

// ?add in the address opens this straight away (handy to bookmark for drop day).
const adding = { open: new URLSearchParams(location.search).has("add"), files: [], check: null, busy: false, result: null,
                 runId: defaultRunId() };

// DROP-<date>-<hour minute>, in this computer's local time (Bahrain on drop day).
function defaultRunId() {
  const d = new Date(), two = n => String(n).padStart(2, "0");
  return `DROP-${d.getFullYear()}${two(d.getMonth() + 1)}${two(d.getDate())}-${two(d.getHours())}${two(d.getMinutes())}`;
}

function readAsBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",")[1] || "");
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

async function post(route) {
  const files = await Promise.all(adding.files.map(async f => ({ name: f.name, data: await readAsBase64(f) })));
  const response = await fetch(route, { method: "POST", headers: { "Content-Type": "application/json" },
                                        body: JSON.stringify({ run_id: adding.runId, files }) });
  if (!response.ok) throw new Error(response.status === 404
    ? "this page was not opened with 'python -m altair_post explore', so it cannot save files"
    : `the explorer server answered ${response.status}`);
  return response.json();
}

async function recheck(app) {
  adding.check = adding.files.length ? { checking: true } : null;
  app.render();
  if (!adding.files.length) return;
  try { adding.check = await post("api/check"); }
  catch (error) { adding.check = { ok: false, files: [], problems: [error.message] }; }
  app.render();
}

// Open the panel (from the top bar or by dropping files anywhere on the page).
export function openAdding(app, files = []) {
  adding.open = true;
  if (files.length) { adding.files = [...adding.files, ...files]; adding.result = null; }
  app.state.mode = "drop";
  app.render();
  if (files.length) recheck(app);
}

function addBlock(app) {
  const box = el("div", { class: "add" }, ...heading("Add drop data", "The files from today's drop. Checked first, then saved and analysed."));
  const name = el("input", { type: "text", value: adding.runId, spellcheck: "false",
                             "aria-label": "Run name", class: "run-name" });
  name.addEventListener("change", () => { adding.runId = name.value.trim(); recheck(app); });
  const picker = el("input", { type: "file", multiple: "multiple", class: "file-picker",
    accept: ".zip,.csv,.txt,.log,.json,.yaml,.yml,.jpg,.jpeg,.png" });
  picker.addEventListener("change", () => { adding.files = [...picker.files]; adding.result = null; recheck(app); });
  box.append(el("label", { class: "quiet" }, "Run name ", name));
  box.append(el("button", { type: "button", class: "drop-target", onclick: () => picker.click() },
    el("strong", {}, "Drop files here"), el("span", {}, "or click to choose"),
    el("span", { class: "quiet" }, "Mission Control ZIP (or telemetry CSV, SD log), flight_log.yaml, photos")), picker);

  const check = adding.check;
  if (check && check.checking) box.append(el("p", { class: "quiet" }, "Checking ..."));
  if (check && check.files) {
    const images = check.files.filter(f => f.kind === "image" && f.ok).length;
    const listed = check.files.filter(f => !(f.kind === "image" && f.ok));
    box.append(rows([...listed.map(f => [f.name, f.ok ? f.text : el("span", { class: "bad" }, f.text)]),
                     ...(images ? [["photos", `${images}`]] : [])]));
    box.append(el("p", { class: "choice" }, el("button", { type: "button",
      onclick: () => { adding.files = []; adding.check = null; adding.result = null; app.render(); } }, "Start again")));
  }
  if (check && check.problems && check.problems.length) {
    box.append(el("ul", { class: "problems" }, check.problems.map(p => el("li", {}, p))));
  }
  if (adding.busy) box.append(el("p", { class: "quiet" }, "Saving and analysing. This takes a minute or two."));
  if (adding.result) {
    box.append(el("p", { class: adding.result.ok ? "quiet" : "bad" },
      adding.result.ok ? `Saved as ${adding.runId} and analysed.` : (adding.result.problems || []).join("; ")));
    if (adding.result.log) box.append(el("pre", { class: "log" }, adding.result.log));
    if (adding.result.ok) {
      box.append(el("p", { class: "choice" }, el("button", { type: "button", onclick: () => location.reload() }, "Show the new results")));
    }
  }
  const ready = check && check.ok && !adding.busy && !(adding.result && adding.result.saved);
  box.append(el("p", { class: "choice" },
    el("button", { type: "button", disabled: ready ? null : "disabled", class: ready ? "go" : null, onclick: async () => {
      adding.busy = true; app.render();
      try { adding.result = await post("api/add-run"); }
      catch (error) { adding.result = { ok: false, problems: [error.message] }; }
      adding.busy = false; app.render();
    } }, "Save and analyse"),
    el("button", { type: "button", onclick: () => { Object.assign(adding, { open: false, files: [], check: null, result: null }); app.render(); } }, "Close")));
  return box;
}

function withUncertainty(entry, unit) {
  if (!entry || entry.value === null || entry.value === undefined) return `not measured${entry?.reason ? ": " + entry.reason : ""}`;
  return entry.uncertainty ? `${show(entry.value, unit)} ± ${show(entry.uncertainty, "", 1)}` : show(entry.value, unit);
}

function lastFix(telemetry) {
  if (!telemetry) return null;
  const fixed = telemetry.filter(r => typeof r.lat === "number" && typeof r.lon === "number" && r.lat !== 0);
  return fixed.length ? { lat: fixed[fixed.length - 1].lat, lon: fixed[fixed.length - 1].lon } : null;
}

function drawDropChart(app, svg, readout, photo, telemetry, dropped) {
  let rowsShown = telemetry;
  const fl = app.data.flight || {}, margin = app.data.dropHistory?.plot_margin_s;
  if (dropped && fl.release_utc && fl.landing_utc && margin != null) {
    // Only the fall (with a margin), so the descent is not a sliver of a long run.
    const t0 = (Date.parse(fl.release_utc) - Date.parse(fl.start_utc)) / 1000 - margin;
    const t1 = (Date.parse(fl.landing_utc) - Date.parse(fl.start_utc)) / 1000 + margin;
    rowsShown = telemetry.filter(r => r.t_rel_s >= t0 && r.t_rel_s <= t1);
  }
  const series = rowsShown.map(r => ({ t: r.t_rel_s, value: dropped ? r.height_m : r.temp_c, row: r }));
  const label = dropped ? "Height above landing point, m" : "Air in the can (BMP180), °C";
  const f = app.data.flight || {};
  const start = Date.parse(f.start_utc);
  const marks = [];
  if (dropped && f.release_utc) marks.push({ t: (Date.parse(f.release_utc) - start) / 1000, label: "release" });
  if (dropped && f.landing_utc) marks.push({ t: (Date.parse(f.landing_utc) - start) / 1000, label: "landed" });
  const images = app.data.images || [];
  // Design descent speeds drawn as dashed falls from the release point.
  const guides = [];
  const releaseT = dropped && f.release_utc ? (Date.parse(f.release_utc) - start) / 1000 : null;
  const releaseH = f.release_height_m?.value;
  if (releaseT !== null && releaseH != null) {
    const speeds = new Set();
    for (const ref of app.data.dropHistory?.descent_references || []) { speeds.add(ref.low); speeds.add(ref.high); }
    [...speeds].sort((a, b) => b - a).forEach(speed =>
      guides.push({ t: releaseT, value: releaseH, speed, label: `${show(speed, "", speed % 1 ? 1 : 0)} m/s` }));
  }
  lineChart(svg, { series, label, marks, guides, onScrub: t => {
    const near = series.reduce((best, p) => Math.abs(p.t - t) < Math.abs(best.t - t) ? p : best, series[0]);
    const r = near.row;
    readout.textContent = `${Math.round(near.t)} s   ${show(r.height_m, "m")}   ${show(r.temp_c, "°C")} air in can   ${show(r.pressure_hpa, "hPa")}`;
    showPhoto(photo, images, start + t * 1000, app.data.root);
  } });
}

function showPhoto(figure, images, when, root) {
  figure.replaceChildren();
  if (Number.isNaN(when)) return;
  const timed = images.filter(i => i.time_utc && i.kept);
  if (!timed.length) return;
  const best = timed.reduce((a, b) => Math.abs(Date.parse(a.time_utc) - when) < Math.abs(Date.parse(b.time_utc) - when) ? a : b);
  if (Math.abs(Date.parse(best.time_utc) - when) > 2000) return;
  figure.append(el("img", { src: root + (best.thumb || best.file), alt: "drop photo" }),
                el("figcaption", {}, `${show(best.height_m, "m")} above ground`));
}

// ------------------------------------------------------------- spectral indices (Then and now)

const INDEX_WORDS = { ndvi: "plants", ndwi: "water", mndwi: "water", ndbi: "built-up / bare", vari: "plants (visible)" };

const INDEX_INFO = {
  ndvi: ["NDVI", "(NIR − red) / (NIR + red)", "Vegetation presence. High (green) = plants; near 0 = bare ground or roofs; below 0 = water."],
  ndwi: ["NDWI", "(green − NIR) / (green + NIR)", "Water identification. Above 0 (blue) is usually open water."],
  mndwi: ["MNDWI", "(green − SWIR1) / (green + SWIR1)", "Water, and water-to-land change. Uses short-wave infrared, so it separates water from wet sand and roofs better than NDWI. This is the index our classification uses."],
  ndbi: ["NDBI", "(SWIR1 − NIR) / (SWIR1 + NIR)", "Built-up indicator. Higher for roofs, roads and dry bare ground; bright sand also scores high. Left blank over water, where it has no meaning."],
  vari: ["VARI", "(green − red) / (green + red − blue)", "Vegetation from visible colours only (no infrared). Noisy over water and shadow, where it is left blank."],
};

// Index maps are drawn mostly solid on the photo, so the streets still show through a little.
const INDEX_ALPHA = 0.85;

// Then | now swipe of the chosen index (shared by Then and now, and Heat).
function indexScene(app, extra = {}) {
  const { data, state } = app;
  const name = state.index || "ndvi";
  return { left: findLayer(data, { group: "index", index: name, epoch: "before" }),
           right: findLayer(data, { group: "index", index: name, epoch: "after" }),
           swipe: { left: epochText(data, "before"), right: epochText(data, "after") }, ...extra };
}

// Median of one index (recent period) over the pixels where keep(i) is true.
export function indexMedian(data, name, keep) {
  const values = data.pixels?.index?.[`${name}_after`];
  if (!values) return null;
  const picked = [];
  for (let i = 0; i < values.length; i++) if (keep(i) && values[i] !== NOT_MEASURED) picked.push(values[i] / 1000);
  if (!picked.length) return null;
  picked.sort((a, b) => a - b);
  return picked[Math.floor(picked.length / 2)];
}

function indexBlock(app) {
  const { data, state } = app;
  const name = state.index || "ndvi";
  const available = Object.keys(INDEX_INFO).filter(k => findLayer(data, { group: "index", index: k }));
  const [label, formula, meaning] = INDEX_INFO[name];
  const then = findLayer(data, { group: "index", index: name, epoch: "before" });
  const now = findLayer(data, { group: "index", index: name, epoch: "after" });
  const out = [choice(available.map(k => [k, INDEX_INFO[k][0]]), name, k => { state.index = k; app.render(); }),
    el("p", {}, el("b", {}, `${label} = ${formula}`)),
    el("p", { class: "quiet" }, meaning),
    legend(now || then)];
  const classes = ["water", "built-up", "bare/reclaimed", "vegetation"];
  const value = (layer, c) => layer?.median_by_class?.[c];
  out.push(el("h3", {}, `Median ${label} by land cover`),
    rows([["", `${epochText(data, "before")} → ${epochText(data, "after")}`],
          ...classes.map(c => [c, `${show(value(then, c), "", 2)} → ${show(value(now, c), "", 2)}`])]));
  out.push(el("p", { class: "quiet" },
    "Landsat median of each period's Aug–Oct scenes, 30 m. SWIR = short-wave infrared (sensitive to soil and leaf water). " +
    "Indices are shown for the two periods; the year ruler does not change them."));
  return out;
}

// ------------------------------------------------------------- the drop against history

// The landing area painted on the photo: each 30 m pixel coloured by its land cover or
// surface heat, more solid where the wind model puts more landings. Then | now swipe.
const landingCache = new Map();

function epochYear(data, epoch) {
  const years = data.pixels?.years || [];
  const [, end] = (data.grid.epochs || {})[epoch] || [];
  const inside = years.filter(y => end == null || y <= end);
  return epoch === "after" ? years[years.length - 1] : inside[inside.length - 1];
}

function hexToRgb(hex) {
  const n = parseInt(hex.slice(1), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

function landingCanvas(data, key, colourOf) {
  if (landingCache.has(key)) return landingCache.get(key);
  const { width, height } = data.grid;
  const weights = data.dropHistory.ground.weights;
  const canvas = document.createElement("canvas");
  canvas.width = width; canvas.height = height;
  const context = canvas.getContext("2d");
  const image = context.createImageData(width, height);
  for (let i = 0; i < width * height; i++) {
    const w = weights[i];
    if (!w) continue;
    const rgb = colourOf(i);
    if (!rgb) continue;
    image.data.set([...rgb, Math.round(255 * (0.35 + 0.65 * w / 255))], i * 4);
  }
  context.putImageData(image, 0, 0);
  const layer = { image: canvas, bounds_lonlat: data.grid.bounds_lonlat };
  landingCache.set(key, layer);
  return layer;
}

// The year on the ruler for The drop: projected years have no satellite data, so the
// latest real year is used for them.
function dropYear(app) {
  const years = app.data.pixels?.years || [];
  const year = app.ruler.year;
  if (!years.length) return year;
  return years.includes(year) ? year : years.reduce((best, y) => (y <= year && y > best ? y : best), years[0]);
}

function heatCanvas(data, year) {
  const g = data.dropHistory?.ground, hp = g?.heat_pixels;
  const legendInfo = findLayer(data, { group: "heat", season: "aug_oct", epoch: "after" })?.legend;
  const k = g?.heat_years?.indexOf(year);
  if (!hp || !legendInfo || k == null || k < 0) return null;
  const colours = legendInfo.colours.map(hexToRgb);
  const n = hp.index.length, where = new Map();
  for (let j = 0; j < n; j++) where.set(hp.index[j], j);
  return landingCanvas(data, `heat-${year}`, i => {
    const j = where.get(i);
    if (j === undefined) return null;
    const v = hp.values[k * n + j];
    if (v === NOT_MEASURED) return null;
    const t = Math.min(Math.max((v / 100 - legendInfo.min) / (legendInfo.max - legendInfo.min), 0), 1);
    return colours[Math.round(t * (colours.length - 1))];
  });
}

function landingView(app, photo) {
  const { data } = app;
  const g = data.dropHistory?.ground;
  const focus = app.state.dropView || "land";
  if (!g?.weights || !data.pixels || focus === "photo" || focus === "humidity") return {};
  if (focus === "indices") {
    const name = app.state.index || "ndvi";
    const at = key => {
      const layer = findLayer(data, { group: "index", index: name, epoch: "after" });
      const values = data.pixels.index?.[`${name}_${key}`];
      if (!layer || !values) return null;
      const colours = layer.legend.colours.map(hexToRgb), { min, max } = layer.legend;
      return landingCanvas(data, `index-${name}-${key}`, i => {
        if (values[i] === NOT_MEASURED) return null;
        const t = Math.min(Math.max((values[i] / 1000 - min) / (max - min), 0), 1);
        return colours[Math.round(t * (colours.length - 1))];
      });
    };
    return { left: at("before"), right: at("after"), leftBase: photo, rightBase: photo, alpha: 1,
             swipe: { left: epochText(data, "before"), right: epochText(data, "after") } };
  }
  const year = dropYear(app), latest = data.pixels.years[data.pixels.years.length - 1];
  const size = data.grid.width * data.grid.height;
  const classesAt = y => {
    const k = data.pixels.years.indexOf(y);
    return k < 0 ? null : landingCanvas(data, `land-${y}`, i => {
      const value = data.pixels.classes[k * size + i];
      return value ? hexToRgb(CLASS_COLOURS[value]) : null;
    });
  };
  const left = focus === "heat" ? heatCanvas(data, year) : classesAt(year);
  const right = focus === "heat" ? heatCanvas(data, latest) : classesAt(latest);
  if (year === latest) return { left: right, leftBase: photo, alpha: 1 };
  return { left, right, leftBase: photo, rightBase: photo, alpha: 1,
           swipe: { left: String(year), right: `${latest} (satellite)` } };
}

// The chosen year against drop day, for the focus picked (land, heat, humidity).
function crossCheckBlock(app, later) {
  const { data } = app;
  const g = data.dropHistory?.ground, p = data.dropHistory?.past_decembers;
  if (!g || g.status !== "ok" || !data.pixels) return [];
  const focus = app.state.dropView || "land";
  const year = dropYear(app), latest = data.pixels.years[data.pixels.years.length - 1];
  const out = [el("h3", {}, `${year} against drop day`),
    choice([["land", "Land cover"], ["heat", "Heat"], ["humidity", "Humidity"], ["indices", "Indices"], ["photo", "Satellite photo"]], focus,
           value => { app.state.dropView = value; app.render(); })];
  const cansat = key => (p?.quantities || []).find(q => q.key === key)?.cansat ?? null;
  const power = (y, key) => (p?.by_year || []).find(r => r.year === y)?.[key] ?? null;
  const powerYears = (p?.by_year || []).map(r => r.year);
  const powerSpan = powerYears.length ? `${powerYears[0]}–${powerYears[powerYears.length - 1]}` : "none";
  const atHour = p?.hour_local != null ? ` at ${String(p.hour_local).padStart(2, "0")}:00` : "";
  const noPower = y => `not measured (POWER has ${powerSpan})`;
  if (focus === "land") {
    const at = y => g.years.find(r => r.year === y)?.shares || {};
    const then = at(year), now = at(latest);
    const pct = v => v == null ? "not measured" : `${Math.round(v * 100)}%`;
    out.push(legend(findLayer(data, { group: "classes", year: latestClassYear(data) })));
    out.push(rows(Object.keys(CLASS_KEYS).map(k => [CLASS_KEYS[k], `${pct(then[k])} → ${pct(now[k])}`])));
    out.push(el("p", { class: "quiet" }, `Share of the possible landing area, ${year} → ${latest}. Landsat 30 m.`));
  } else if (focus === "heat") {
    const k = g.heat_years.indexOf(year), kNow = g.heat_years.indexOf(latest);
    const surfaceThen = k < 0 ? null : g.heat_by_year_c[k], surfaceNow = kNow < 0 ? null : g.heat_by_year_c[kNow];
    out.push(legend(findLayer(data, { group: "heat", season: "aug_oct", epoch: "after" })));
    out.push(rows([
      [`Surface, Aug–Oct`, `${show(surfaceThen, "°C")} → ${show(surfaceNow, "°C")}`, "Landsat ground surface, about 10:30, the possible landing area"],
      [`December air, ${year}`, power(year, "temp_c") == null ? noPower(year) : show(power(year, "temp_c"), "°C")],
      ["CanSat air", show(cansat("temp_c"), "°C"), "BMP180 on the ground, drop day"],
    ]));
    const box = svgBox("yearline", "surface heat in the landing area each year");
    const box2 = svgBox("yearline", "December air each year and the CanSat");
    out.push(box, box2);
    later.push(() => yearLine(box, { points: g.heat_years.map((y, i) => ({ year: y, value: g.heat_by_year_c[i] })), year,
                                     label: "Surface in the landing area, Aug–Oct, °C" }));
    later.push(() => yearLine(box2, { points: (p?.by_year || []).map(r => ({ year: r.year, value: r.temp_c })), year,
                                      label: `December air${atHour}, °C (NASA POWER)`, dot: cansat("temp_c"), dotLabel: "CanSat" }));
    out.push(el("p", { class: "quiet" }, `Air rows: NASA POWER${atHour} local, one grid cell tens of km wide. Surface and air are different things: the satellite sees the ground, the CanSat and POWER the air.`));
  } else if (focus === "indices") {
    const name = app.state.index || "ndvi";
    const available = Object.keys(INDEX_INFO).filter(k => data.pixels.index?.[`${k}_after`]);
    const mean = key => {
      const values = data.pixels.index?.[`${name}_${key}`], w = g.weights;
      if (!values) return null;
      let sum = 0, total = 0;
      for (let i = 0; i < w.length; i++) if (w[i] && values[i] !== NOT_MEASURED) { sum += w[i] * values[i] / 1000; total += w[i]; }
      return total ? sum / total : null;
    };
    out.push(choice(available.map(k => [k, INDEX_INFO[k][0]]), name, k => { app.state.index = k; app.render(); }),
      el("p", {}, el("b", {}, `${INDEX_INFO[name][0]} = ${INDEX_INFO[name][1]}`)),
      el("p", { class: "quiet" }, INDEX_INFO[name][2]),
      legend(findLayer(data, { group: "index", index: name, epoch: "after" })),
      rows([[`Landing area, ${epochText(data, "before")} → ${epochText(data, "after")}`, `${show(mean("before"), "", 2)} → ${show(mean("after"), "", 2)}`,
             "weighted by how likely the CanSat lands in each pixel"]]),
      el("p", { class: "quiet" }, "Indices come from the Landsat median of each period, so the map shows the two periods whatever the ruler says."));
  } else if (focus === "humidity") {
    out.push(rows([
      [`December humidity, ${year}`, power(year, "rh_pct") == null ? noPower(year) : show(power(year, "rh_pct"), "%")],
      [`December humidity, ${powerYears[powerYears.length - 1] ?? "latest"}`, show(power(powerYears[powerYears.length - 1], "rh_pct"), "%")],
      ["CanSat humidity", show(cansat("rh_pct"), "%"), "DHT11 on the ground, drop day"],
    ]));
    const box = svgBox("yearline", "December humidity each year and the CanSat");
    out.push(box);
    later.push(() => yearLine(box, { points: (p?.by_year || []).map(r => ({ year: r.year, value: r.rh_pct })), year,
                                     label: `December humidity${atHour}, % (NASA POWER)`, dot: cansat("rh_pct"), dotLabel: "CanSat" }));
    out.push(el("p", { class: "quiet" }, "Satellites in this study do not measure humidity, so the map shows only the photo. NASA POWER is one grid cell tens of km wide."));
  }
  if (focus === "land" || focus === "heat") out.push(el("p", { class: "quiet" },
    `Painted only where the CanSat may land (more solid = more likely). Left of the line ${year}, right ${latest}. Move the year with the ruler below or ← →.`));
  return out;
}

function circle(lat, lon, radius) {
  const perDegree = 111320, cosLat = Math.cos(lat * Math.PI / 180);
  const ring = [];
  for (let k = 0; k <= 48; k++) {
    const a = 2 * Math.PI * k / 48;
    ring.push([lon + radius * Math.cos(a) / (perDegree * cosLat), lat + radius * Math.sin(a) / perDegree]);
  }
  return ring;
}

function svgBox(className, label) {
  const box = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  box.setAttribute("class", className);
  box.setAttribute("aria-label", label);
  return box;
}

// Measured descent rate against the design speeds (all shown: the documents disagree).
function descentNote(data) {
  const f = data.flight || {};
  const refs = data.dropHistory?.descent_references || [];
  if (f.flight_detected !== true) return [];
  const rate = f.descent_rate_ms?.value;
  const text = rate == null ? `not measured${f.descent_rate_ms?.reason ? ": " + f.descent_rate_ms.reason : ""}`
                            : withUncertainty(f.descent_rate_ms, "m/s");
  return [el("h3", {}, "The fall against the design"),
    rows([["Measured descent rate", text],
          ...refs.map(r => [r.label, r.low === r.high ? show(r.low, "m/s") : `${show(r.low, "", 2)} to ${show(r.high, "m/s", 2)}`,
                            rate == null ? null : (rate >= r.low && rate <= r.high ? "inside" : "outside")])]),
    el("p", { class: "quiet" }, "On the height chart, dashed lines fall from the release point at each design speed.")];
}

const AIR_WORDS = { temp_c: ["warmer", "cooler"], rh_pct: ["more humid", "drier"], pressure_hpa: ["higher", "lower"] };

// Ground air on drop day inside the spread of the same hour in past Decembers (NASA POWER).
function airBlock(data, later) {
  const p = data.dropHistory?.past_decembers;
  const head = el("h3", {}, "Drop-day air against past Decembers");
  if (!p) return [head, el("p", { class: "quiet" }, "Not measured: no drop_history.json in this export.")];
  if (p.status !== "ok") return [head, el("p", { class: "quiet" }, `Not measured: ${p.reason}.`)];
  const years = p.years.length ? `${p.years[0]}–${p.years[p.years.length - 1]}` : "";
  const out = [head, el("p", { class: "quiet" },
    `Each bar: NASA POWER air at ${String(p.hour_local).padStart(2, "0")}:00 ± ${p.window_h} h local, December ${years}. ` +
    `Grey 5–95% of hours, darker 25–75%, line the median.`)];
  for (const q of p.quantities) {
    const title = el("p", { class: "strip-title" }, el("b", {}, q.label), el("span", {}, q.cansat == null ? "CanSat: not measured" : `CanSat ${show(q.cansat, q.unit)}`));
    out.push(title);
    if (q.status !== "ok") {
      out.push(el("p", { class: "quiet" }, `Past Decembers: not measured (${q.reason}).`));
      continue;
    }
    const box = svgBox("strip", `${q.label} against past Decembers`);
    out.push(box);
    later.push(() => rangeStrip(box, q));
    if (q.cansat != null && q.rank_pct != null) {
      const [up, down] = AIR_WORDS[q.key] || ["higher", "lower"];
      const share = q.rank_pct >= 50 ? Math.round(q.rank_pct) : Math.round(100 - q.rank_pct);
      out.push(el("p", { class: "quiet" }, `${q.rank_pct >= 50 ? up : down} than ${share}% of ${q.n} past hours (median ${show(q.p50, q.unit)}).`));
    }
  }
  out.push(el("p", { class: "strip-key" }, el("i", { style: "background:var(--gold);border:1px solid var(--ink)" }), "CanSat on the ground",
    el("i", { style: "background:#fff;border:2px solid var(--blue)" }), "NASA POWER, drop day"));
  const sources = [...new Set(p.quantities.map(q => q.cansat_source).filter(t => t && !t.startsWith("not measured")))];
  out.push(el("p", { class: "quiet" }, `${sources.length ? `CanSat: ${sources.join("; ")}. ` : ""}${p.note}`));
  return out;
}

// What the ground around the drop site was, year by year, from Landsat.
function groundHistoryBlock(data, later) {
  const g = data.dropHistory?.ground;
  const head = el("h3", {}, "The ground under the drop, through the years");
  if (!g) return [];
  if (g.status !== "ok") return [head, el("p", { class: "quiet" }, `Not measured: ${g.reason}.`)];
  const classes = [["water", 1], ["built_up", 2], ["bare_reclaimed", 3], ["vegetation", 4]]
    .map(([key, code]) => ({ key, colour: CLASS_COLOURS[code], label: CLASS_KEYS[key] }));
  const box = svgBox("years", "land cover around the drop site each year");
  later.push(() => yearColumns(box, g.years, classes));
  const first = g.years[0], last = g.years[g.years.length - 1];
  const top = Object.entries(last.shares).filter(([, v]) => v != null).sort((a, b) => b[1] - a[1])[0];
  let story = `In ${last.year}: largest share ${CLASS_KEYS[top[0]]} (${Math.round(top[1] * 100)}%).`;
  if (g.was_sea_first_year && g.first_mostly_land_year) story = `Sea in ${first.year}, mostly land from ${g.first_mostly_land_year}. ` + story;
  else if (g.was_sea_first_year) story = `Sea in ${first.year}. ` + story;
  const h = g.heat_c || {};
  const pair = (a, b) => (a == null || b == null) ? "not measured" : `${show(a, "°C")} → ${show(b, "°C")}`;
  const air = (data.dropHistory?.past_decembers?.quantities || []).find(q => q.key === "temp_c");
  const epochs = data.grid.epochs || {}, dec = data.grid.december_epochs || {};
  return [head,
    el("p", { class: "quiet" }, `Area: ${g.area}${g.site.radius_m ? " (dashed blue circle on the map)" : " (the rings on the map)"}. ` +
                                `Centred on the ${g.site.source}.`),
    box,
    el("ul", { class: "legend" }, classes.map(c => el("li", {}, el("span", { class: "swatch", style: `background:${c.colour}` }), c.label))),
    el("p", {}, story),
    rows([
      [`Surface, Aug–Oct ${(epochs.before || []).join("–")} → ${(epochs.after || []).join("–")}`, pair(h.aug_oct_before, h.aug_oct_after)],
      [`Surface, December ${(dec.before || []).join("–")} → ${(dec.after || []).join("–")}`, pair(h.december_before, h.december_after)],
      ["CanSat air on the ground", air?.cansat == null ? "not measured" : show(air.cansat, "°C"),
       "air inside the can, not the ground surface"],
    ]),
    el("p", { class: "quiet" }, `${g.note} The CanSat reads air, the satellite the ground surface: they are side by side, not a check of each other.`)];
}

function groundBlock(data) {
  const table = data.tables.environment_windows;
  if (!table) return el("p", { class: "quiet" }, "Ground readings: not measured.");
  return el("div", {}, el("h3", {}, "Ground readings"),
    rows(table.map(r => [`${r.period}, ${r.quantity === "temp_c" ? "temperature" : r.quantity === "rh_pct" ? "humidity" : r.quantity === "dew_point_c" ? "dew point" : r.quantity}`,
                         r.status === "accepted" ? show(r.median, r.quantity === "rh_pct" ? "%" : "°C") : r.status,
                         `${r.sensor}${r.reason ? ": " + r.reason : ""}`])));
}

// Raw air readings against height during the fall, only when the thermometer is fast enough.
function profileBlock(data) {
  const p = data.flight?.air_profile;
  if (!p || data.flight?.flight_detected !== true) return null;
  if (!p.allowed) return el("p", { class: "quiet" }, `Air against height: not shown, ${p.reason}.`);
  return el("figure", { class: "photo" },
    el("img", { src: data.root + "air_profile.png", alt: "air in the can against height" }),
    el("figcaption", {}, "Air in the can against height during the fall: includes sensor lag. No lapse rate is taken from it."));
}

// Each handheld reference reading (tower top, landing spot) against the can's still-period reading.
function referenceBlock(data) {
  const table = (data.tables.environment_comparison || []).filter(r => (r.comparison || "").startsWith("CanSat minus reference"));
  if (!table.length) return null;
  const name = r => `${r.comparison.replace("CanSat minus ", "")}, ${r.quantity === "temp_c" ? "temperature" : "humidity"}`;
  return el("div", {}, el("h3", {}, "Against the handheld reference"),
    rows(table.map(r => [name(r),
      r.difference != null ? `${show(r.difference, r.quantity === "rh_pct" ? "%" : "°C")} (${r.verdict})` : r.verdict,
      r.reason || null])));
}

function linkBlock(data) {
  const table = data.tables.thermal_link;
  if (!table || !table.length) return null;
  const r = table[0];
  if (r.lst_aug_oct_c === null) {
    return el("p", { class: "quiet", title: r.note || null }, "Satellite surface here: not measured (position unknown).");
  }
  return el("div", {}, el("h3", {}, "Here, from space"),
    rows(table.map(t => [t.class || t.place, `${show(t.lst_aug_oct_c, "°C")} surface`, `${t.thermal_pixels} thermal pixels`])));
}

// ------------------------------------------------------------- evidence

const SYMBOLS = { "supported": "●", "not supported": "○", "unreliable": "◐", "not measured": "–" };
const PROOF = {
  h1_water: { group: "change" }, h1_developed: { group: "change" },
  heat_reclaimed: { group: "relative_heat", season: "aug_oct", epoch: "after" },
  heat_december: { group: "relative_heat", season: "december", epoch: "after" },
  vegetation_check: { group: "classes", latest: true },
  projection_reclaimed: { group: "classes", latest: true, dim: "trend projection" },
  projection_all_land: { group: "classes", latest: true, dim: "trend projection" },
};

// The finding on show: the one picked, else the first, so the map always shows a proof.
export function currentFinding(app) {
  const list = app.data.findings || [];
  return list.find(f => f.id === app.state.finding) || list[0] || null;
}

const evidence = {
  id: "evidence", title: "Evidence", key: "5",
  scene(app) {
    const { data } = app;
    const f = currentFinding(app);
    const photo = findLayer(data, { id: "true_colour_now" }) || findLayer(data, { group: "true_colour", epoch: "after" });
    if (!f) return { left: photo };
    const value = f.value === null ? "not measured" : signedIfChange(f);
    const spread = range(f.low, f.high, f.unit || "");
    const proof = PROOF[f.id] || null;
    const caption = { title: f.title, detail: `${value}${spread ? ` · 95% range ${spread}` : ""}${proof ? "" : " · a number, no map"}` };
    if (!proof) return { left: photo, caption };
    if (proof.latest) {
      const layer = findLayer(data, { group: "classes", year: latestClassYear(data) });
      return { left: layer, caption };
    }
    const { group, season, epoch } = proof;
    const layer = findLayer(data, season ? { group, season, epoch } : { group });
    const heat = group === "heat" || group === "relative_heat";
    return { left: layer, caption, ...(heat ? { leftBase: photo, alpha: HEAT_ALPHA } : {}) };
  },
  side(app) {
    const { data, state } = app;
    const out = heading("Evidence", "What the results support, and how sure we are.");
    const list = el("ol", { class: "findings" });
    const current = currentFinding(app);
    for (const f of data.findings) {
      const chosen = current && f.id === current.id;
      const value = f.value === null ? "not measured" : signedIfChange(f);
      const item = el("li", { class: chosen ? "chosen" : null },
        el("button", { type: "button", onclick: () => { state.finding = f.id; app.render(); } },
          el("span", { class: `status ${f.status.replace(" ", "-")}`, title: f.status }, SYMBOLS[f.status] || "?"),
          el("span", { class: "finding-title" }, f.title),
          el("span", { class: "finding-value" }, value)));
      if (chosen) {
        const proofLayer = app.map.scene && app.map.scene.left;
        item.append(el("p", { class: "proof" },
          proofLayer ? el("span", { class: "on-map" }, `On the map: ${proofLayer.title}. `) : "",
          range(f.low, f.high, f.unit || "") ? `95% range ${range(f.low, f.high, f.unit || "")}. ` : "",
          f.caveat || "", f.evidence ? el("span", { class: "file" }, ` (${f.evidence})`) : ""));
        if (f.informs && f.status !== "not measured") item.append(el("p", { class: "informs" }, `Informs: ${f.informs}`));
        const key = legend(proofLayer);
        if (key) item.append(key);
      }
      list.append(item);
    }
    out.push(list, el("p", { class: "key" }, "● supported  ○ not supported  ◐ unreliable  – not measured   ·   ← → next finding"));
    out.push(scorecardBlock(data));
    return out;
  },
};

function signedIfChange(f) {
  const isChange = ["ha", "°C"].includes(f.unit) && f.value !== 0;
  const digits = (f.unit || "").startsWith("R²") ? 2 : 0;
  return isChange ? signed(f.value, f.unit, f.unit === "ha" ? 0 : 1) : show(f.value, f.unit || "", digits);
}

function scorecardBlock(data) {
  const card = data.tables.scorecard;
  if (!card) return null;
  return el("div", {}, el("h3", {}, "Mission criteria"),
    rows(card.map(r => [`${r.id} ${r.criterion}`, r.status, r.measured || r.reason || null])));
}

export const MODES = [thenNow, heat, whatIf, drop, evidence];
