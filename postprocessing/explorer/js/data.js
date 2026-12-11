// Loading the exported results. The explorer never computes results itself:
// everything here is read from outputs/dashboard/ (see src/altair_post/contracts.py).

// Where the data lives. Default: the export folder next to this app.
// Another folder can be chosen with ?data=some/folder/ in the address.
export function dataRoot() {
  const asked = new URLSearchParams(location.search).get("data");
  const root = asked || "../outputs/dashboard/";
  return root.endsWith("/") ? root : root + "/";
}

export class MissingData extends Error {}

async function fetchText(root, path) {
  let response;
  try {
    response = await fetch(root + path, { cache: "no-store" });
  } catch (error) {
    throw new MissingData(`Could not reach ${root + path}`);
  }
  if (!response.ok) throw new MissingData(`${path} is missing`);
  return response.text();
}

async function fetchJson(root, path) {
  return JSON.parse(await fetchText(root, path));
}

// Optional files: a missing one gives null, never an error.
async function optionalJson(root, path) {
  try { return await fetchJson(root, path); } catch { return null; }
}
async function optionalCsv(root, path) {
  try { return parseCsv(await fetchText(root, path)); } catch { return null; }
}

// A small CSV reader: enough for our own exported files (quoted fields allowed).
export function parseCsv(text) {
  const rows = [];
  let row = [], field = "", quoted = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quoted) {
      if (c === '"' && text[i + 1] === '"') { field += '"'; i++; }
      else if (c === '"') quoted = false;
      else field += c;
    } else if (c === '"') quoted = true;
    else if (c === ",") { row.push(field); field = ""; }
    else if (c === "\n" || c === "\r") {
      if (c === "\r" && text[i + 1] === "\n") i++;
      row.push(field); rows.push(row); row = []; field = "";
    } else field += c;
  }
  if (field !== "" || row.length) { row.push(field); rows.push(row); }
  const [header, ...body] = rows.filter(r => r.length > 1 || r[0] !== "");
  return body.map(r => Object.fromEntries(header.map((name, i) => [name, cell(r[i])])));
}

// Numbers become numbers; empty cells become null ("not measured"), never zero.
function cell(value) {
  if (value === undefined || value === "") return null;
  const number = Number(value);
  return Number.isFinite(number) && value.trim() !== "" ? number : value;
}

// The exporter stores big arrays as base64 of little-endian bytes. Every
// computer we use (Intel, Apple silicon) is little-endian, so the bytes can be
// viewed directly as typed arrays.
export function decode(base64, Type) {
  const binary = atob(base64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return new Type(bytes.buffer);
}

export const NOT_MEASURED = -32768;

function decodeDropHistory(raw) {
  if (raw && raw.ground && raw.ground.weights_u8) raw.ground.weights = decode(raw.ground.weights_u8, Uint8Array);
  const hp = raw && raw.ground && raw.ground.heat_pixels;
  if (hp) { hp.index = decode(hp.index_u32, Uint32Array); hp.values = decode(hp.values_cC_i16, Int16Array); }
  return raw;
}

function decodePixels(raw) {
  if (!raw) return null;
  const lst = {};
  for (const [key, value] of Object.entries(raw.lst_cK_i16 || {})) lst[key] = decode(value, Int16Array);
  const index = {};
  for (const [key, value] of Object.entries(raw.index_milli_i16 || {})) index[key] = decode(value, Int16Array);
  return {
    years: raw.years,
    classes: raw.classes_u8 ? decode(raw.classes_u8, Uint8Array) : null,
    lst,
    index,
    transition: raw.transition_u8 ? decode(raw.transition_u8, Uint8Array) : null,
    reclaimed: raw.reclaimed_u8 ? decode(raw.reclaimed_u8, Uint8Array) : null,
  };
}

function decodeWhatif(raw) {
  if (!raw) return { status: "not measured: no what-if file was exported" };
  const delta = {};
  for (const [key, value] of Object.entries(raw.delta_cK_i16 || {})) delta[key] = decode(value, Int16Array);
  return { ...raw, delta };
}

// Load the layer pictures up front so switching layers is instant.
function loadImage(src) {
  return new Promise(resolve => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => resolve(null);
    image.src = src;
  });
}

export async function loadAll() {
  if (location.protocol === "file:") {
    throw new MissingData("Browsers do not let a page opened as a file read data.");
  }
  const root = dataRoot();
  const grid = await fetchJson(root, "explorer/grid.json");
  const layers = await fetchJson(root, "explorer/layers.json");
  const [pixels, whatif, findings, manifest, flight, images, footprints, shorelines, dropHistory] =
    await Promise.all([
      optionalJson(root, "explorer/pixels.json"), optionalJson(root, "explorer/whatif.json"),
      optionalJson(root, "explorer/findings.json"), optionalJson(root, "manifest.json"),
      optionalJson(root, "flight.json"), optionalJson(root, "images.json"),
      optionalJson(root, "footprints.geojson"), optionalJson(root, "shorelines.geojson"),
      optionalJson(root, "explorer/drop_history.json"),
    ]);
  const csvNames = ["area_timeseries", "projection_shares", "thermal_class_summary",
    "thermal_transitions", "telemetry", "environment_windows", "environment_comparison",
    "thermal_link", "scorecard", "accuracy", "control_change", "twin_coast_model",
    "twin_landing_points", "transect_stops"];
  const csvs = await Promise.all(csvNames.map(name => optionalCsv(root, name + ".csv")));
  const tables = Object.fromEntries(csvNames.map((name, i) => [name, csvs[i]]));
  await Promise.all(layers.map(async layer => { layer.image = await loadImage(root + layer.png); }));
  return {
    root, grid, layers, manifest, flight, images: images || [], footprints, shorelines,
    pixels: decodePixels(pixels), whatif: decodeWhatif(whatif), findings: findings || [], tables,
    dropHistory: decodeDropHistory(dropHistory),
  };
}
