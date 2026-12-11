// The note that appears when a spot on the map is clicked: a leader line from
// the spot to a few lines of text, and a strip with one coloured cell per year.
// It reads only the exported per-pixel history (explorer/pixels.json).

import { NOT_MEASURED } from "./data.js";

const SVG = "http://www.w3.org/2000/svg";
export const CLASS_NAMES = { 1: "water", 2: "built-up", 3: "bare or reclaimed", 4: "vegetation" };
export const CLASS_COLOURS = { 0: "#bdbdbd", 1: "#0072b2", 2: "#d55e00", 3: "#f0e442", 4: "#009e73" };
const CHANGE_NAMES = {
  1: "stable water", 2: "land that stayed land", 3: "water that became built-up",
  4: "water that became bare land", 5: "water that became vegetation", 6: "land that became water",
};

function element(name, attributes = {}, text) {
  const node = document.createElementNS(SVG, name);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  if (text !== undefined) node.textContent = text;
  return node;
}

// Everything the note says about one pixel, as plain values.
export function pixelStory(data, column, row) {
  const { grid, pixels } = data;
  if (!pixels || column < 0 || row < 0 || column >= grid.width || row >= grid.height) return null;
  const size = grid.width * grid.height;
  const index = row * grid.width + column;
  const history = pixels.classes ? pixels.years.map((year, i) => ({ year, value: pixels.classes[i * size + index] })) : [];
  const seen = history.filter(h => h.value > 0);
  const temperature = key => {
    const values = pixels.lst[key];
    if (!values || values[index] === NOT_MEASURED) return null;
    return values[index] / 100;
  };
  return {
    history,
    now: seen.length ? seen[seen.length - 1].value : 0,
    sentence: describe(seen),
    change: pixels.transition ? CHANGE_NAMES[pixels.transition[index]] || null : null,
    summer: { then: temperature("aug_oct_before"), now: temperature("aug_oct_after") },
    winter: { then: temperature("december_before"), now: temperature("december_after") },
    indices: Object.fromEntries(["ndvi", "ndwi", "mndwi", "ndbi", "vari"].map(name => {
      const at = key => {
        const values = pixels.index?.[`${name}_${key}`];
        return !values || values[index] === NOT_MEASURED ? null : values[index] / 1000;
      };
      return [name, { then: at("before"), now: at("after") }];
    })),
  };
}

// "Sea until 2002, land from 2009" style sentence from the yearly classes.
function describe(seen) {
  if (!seen.length) return "not observed";
  const isSea = h => h.value === 1;
  const lastSea = [...seen].reverse().find(isSea);
  const firstLand = seen.find(h => !isSea(h));
  if (!lastSea) return `land since ${seen[0].year}`;
  if (!firstLand) return `water throughout ${seen[0].year}–${seen[seen.length - 1].year}`;
  if (isSea(seen[0]) && !isSea(seen[seen.length - 1])) {
    const landFrom = seen.find(h => h.year > lastSea.year && !isSea(h));
    return `water until ${lastSea.year}, land from ${landFrom.year}`;
  }
  return "changes between water and land (tide or flats)";
}

function format(value) {
  return value === null ? "not measured" : `${value.toFixed(1)} °C`;
}

// "33.2 → 48.7 °C": then and now. Missing values say "not measured".
function pair({ then, now }) {
  if (then === null && now === null) return "not measured";
  if (then === null || now === null) return `${format(then)} then, ${format(now)} now`;
  return `${then.toFixed(1)} → ${now.toFixed(1)} °C`;
}

// "NDVI 0.04→0.09 · MNDWI −0.12→−0.19": spectral indices then → now (Landsat periods).
function indexLine(indices, names) {
  if (!indices) return "";
  const v = x => x === null ? "–" : x.toFixed(2);
  const parts = names.filter(n => indices[n] && (indices[n].then !== null || indices[n].now !== null))
    .map(n => `${n.toUpperCase()} ${v(indices[n].then)}→${v(indices[n].now)}`);
  return parts.join(" · ");
}

// Width of a line of note text, so the note can choose where it fits.
const ruler = document.createElement("canvas").getContext("2d");
function measure(text, kind) {
  ruler.font = `${kind === "note-title" ? "600 16px" : "500 13px"} Montserrat, sans-serif`;
  return ruler.measureText(text).width;
}

export class PixelNote {
  constructor(svg, map, data) {
    this.svg = svg;
    this.map = map;
    this.data = data;
    this.spot = null;
    this.season = "summer";
  }

  show(column, row) {
    const story = pixelStory(this.data, column, row);
    this.spot = story ? { column, row, story } : null;
    this.draw();
  }

  hide() { this.spot = null; this.draw(); }

  draw() {
    const svg = this.svg;
    svg.replaceChildren();
    if (!this.spot) return;
    const { column, row, story } = this.spot;
    const p = this.map.toScreen(column + 0.5, row + 0.5);
    const lines = [
      [CLASS_NAMES[story.now] || "not observed", "note-title"],
      [story.sentence, "note-line"],
      [story.change && !story.sentence.includes("until") ? story.change : "", "note-line"],
      [`Aug–Oct surface ${pair(story.summer)}`, "note-line"],
      [`December surface ${pair(story.winter)}`, "note-line"],
      [indexLine(story.indices, ["ndvi", "ndwi", "mndwi"]), "note-line"],
      [indexLine(story.indices, ["ndbi", "vari"]), "note-line"],
    ].filter(([text]) => text);
    const place = this.placeText(p, lines);
    svg.append(element("circle", { cx: p.x, cy: p.y, r: 4, class: "note-dot" }));
    const elbow = place.anchor === "end" ? place.x + 8 : place.x - 8;
    svg.append(element("polyline", { points: `${p.x},${p.y} ${elbow},${place.y - 5} ${place.x},${place.y - 5}`,
                                     class: "note-leader" }));
    lines.forEach(([text, kind], i) => {
      svg.append(element("text", { x: place.x, y: place.y + i * 19, "text-anchor": place.anchor, class: kind }, text));
    });
    this.drawStrip(story.history, place.x, place.y + lines.length * 19 - 4, place.anchor);
  }

  // Put the text in the paper margin beside the map frame when it fits there
  // (like a callout on a printed map); otherwise right next to the spot.
  placeText(p, lines) {
    const width = this.svg.getBoundingClientRect().width;
    const textWidth = Math.max(140, ...lines.map(([text, kind]) => measure(text, kind)));
    const frameLeft = this.map.toScreen(0, 0).x;
    const frameRight = this.map.toScreen(this.map.grid.width, 0).x;
    const y = Math.max(p.y - 40, 40);
    const leftRoom = frameLeft - 72, rightRoom = width - frameRight - 60;
    const preferLeft = p.x < (frameLeft + frameRight) / 2;
    if (preferLeft && leftRoom >= textWidth) return { x: frameLeft - 72, y, anchor: "end" };
    if (rightRoom >= textWidth) return { x: frameRight + 52, y, anchor: "start" };
    if (leftRoom >= textWidth) return { x: frameLeft - 72, y, anchor: "end" };
    const leftSide = p.x > width / 2;
    return { x: p.x + (leftSide ? -40 : 40), y, anchor: leftSide ? "end" : "start" };
  }

  // One cell per mapped year; grey = not observed that year.
  drawStrip(history, x, y, anchor) {
    const cell = 5;
    const total = history.length * cell;
    const start = anchor === "end" ? x - total : x;
    // Paper edge round the strip so its cells stay visible over any map colour.
    this.svg.append(element("rect", { x: start - 2, y: y - 2, width: total + 3, height: 14,
                                       fill: "#FFFFFF", stroke: "#13213C", "stroke-width": 0.6 }));
    history.forEach((h, i) => {
      this.svg.append(element("rect", { x: start + i * cell, y, width: cell - 1, height: 10,
                                         fill: CLASS_COLOURS[h.value] }));
    });
    const first = history[0].year, last = history[history.length - 1].year;
    this.svg.append(element("text", { x: start, y: y + 23, class: "note-small" }, String(first)));
    this.svg.append(element("text", { x: start + total, y: y + 23, "text-anchor": "end", class: "note-small" },
                            String(last)));
  }
}
