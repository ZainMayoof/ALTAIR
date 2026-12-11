// Start-up and wiring: load the results, build the map, ruler and note, and
// redraw when the mode, the year or a choice changes.

import { loadAll, MissingData, dataRoot } from "./data.js";
import { MapView } from "./map.js";
import { YearRuler } from "./ruler.js";
import { PixelNote } from "./note.js";
import { MODES, Painter, el, openAdding } from "./modes.js";

const app = {
  state: { mode: "then_now", view: "classes", season: "aug_oct", measure: "heat", finding: null },
};

function projectedYears(data) {
  const table = data.tables.projection_shares || [];
  return [...new Set(table.filter(r => r.kind === "projected").map(r => r.year))];
}

function observedYears(data) {
  return data.layers.filter(l => l.group === "classes" && l.year !== null).map(l => l.year);
}

function buildModeBar() {
  const bar = document.getElementById("modes");
  bar.replaceChildren(...MODES.map(mode => el("button", {
    type: "button", "data-mode": mode.id, title: `key ${mode.key}`,
    onclick: () => setMode(mode.id),
  }, mode.title)));
  document.getElementById("add-data").addEventListener("click", () => openAdding(app));
}

// Files dragged anywhere onto the page open the drop-data panel with them.
function wireFileDrop() {
  let depth = 0;
  const carriesFiles = event => [...(event.dataTransfer?.types || [])].includes("Files");
  window.addEventListener("dragenter", event => {
    if (!carriesFiles(event)) return;
    depth++; document.body.classList.add("dragging");
  });
  window.addEventListener("dragleave", () => {
    depth = Math.max(depth - 1, 0);
    if (!depth) document.body.classList.remove("dragging");
  });
  window.addEventListener("dragover", event => { if (carriesFiles(event)) event.preventDefault(); });
  window.addEventListener("drop", event => {
    if (!carriesFiles(event)) return;
    event.preventDefault();
    depth = 0; document.body.classList.remove("dragging");
    openAdding(app, [...event.dataTransfer.files]);
  });
}

function setMode(id) {
  app.state.mode = id;
  app.note.hide();
  app.render();
}

// Redraw everything that depends on the current choices.
app.render = function render() {
  const mode = MODES.find(m => m.id === app.state.mode);
  document.querySelectorAll("#modes button").forEach(b => {
    b.classList.toggle("chosen", b.dataset.mode === mode.id);
    b.setAttribute("aria-pressed", String(b.dataset.mode === mode.id));
  });
  document.body.dataset.mode = mode.id;
  app.map.setScene(mode.scene(app));
  document.getElementById("side").replaceChildren(...mode.side(app).filter(Boolean));
  app.note.draw();
};

function wireKeys() {
  document.addEventListener("keydown", event => {
    if (event.target.closest("input, textarea")) return;
    const mode = MODES.find(m => m.key === event.key);
    if (mode) setMode(mode.id);
    else if ((event.key === "ArrowLeft" || event.key === "ArrowRight") && app.state.mode === "evidence") {
      const list = app.data.findings || [];
      if (!list.length) return;
      const at = Math.max(0, list.findIndex(f => f.id === (app.state.finding || list[0].id)));
      const next = (at + (event.key === "ArrowLeft" ? -1 : 1) + list.length) % list.length;
      app.state.finding = list[next].id;
      app.render();
    } else if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
      if (app.state.mode !== "then_now" && app.state.mode !== "drop") setMode("then_now");
      app.ruler.step(event.key === "ArrowLeft" ? -1 : 1);
    } else if (event.key === "Escape") app.note.hide();
  });
}

function wireMap() {
  const readout = document.getElementById("position");
  app.map.on("hover", where => {
    readout.textContent = where ? `${where.lat.toFixed(4)}° N  ${where.lon.toFixed(4)}° E` : "";
  });
  app.map.on("pick", (column, row) => app.note.show(column, row));
  app.map.on("view", () => app.note.draw());
  app.map.on("paint", (column, row) => {
    app.paint.paintAt(column, row);
    app.render();
  });
}

function markSynthetic(data) {
  const synthetic = data.grid.synthetic || (data.manifest && data.manifest.data_kind === "synthetic");
  document.getElementById("data-kind").textContent = synthetic ? "synthetic test data, not results" : "";
}

function showProblem(error) {
  const fileProblem = location.protocol === "file:";
  document.body.replaceChildren(el("main", { class: "problem" },
    el("h1", {}, "The results could not be opened"),
    el("p", {}, fileProblem ? error.message : `${error.message} (looked in ${dataRoot()}).`),
    el("p", {}, "From the postprocessing folder, run:"),
    el("pre", {}, fileProblem ? "python -m altair_post explore"
                              : "python -m altair_post export\npython -m altair_post explore")));
}

async function start() {
  let data;
  try {
    data = await loadAll();
  } catch (error) {
    if (error instanceof MissingData || error instanceof SyntaxError) return showProblem(error);
    throw error;
  }
  app.data = data;
  markSynthetic(data);
  buildModeBar();
  app.map = new MapView(document.getElementById("map"), data.grid);
  app.note = new PixelNote(document.getElementById("note"), app.map, data);
  app.paint = new Painter(data);
  app.ruler = new YearRuler(document.getElementById("ruler"), {
    observed: observedYears(data), projected: projectedYears(data), epochs: data.grid.epochs });
  app.ruler.onChange(() => app.render());
  wireMap();
  wireKeys();
  wireFileDrop();
  const asked = new URLSearchParams(location.search).get("mode");
  if (asked && MODES.some(m => m.id === asked)) app.state.mode = asked;
  // ?dropview=land|heat|photo picks what The drop paints where the CanSat may land
  const dropView = new URLSearchParams(location.search).get("dropview");
  if (["land", "heat", "humidity", "indices", "photo"].includes(dropView)) app.state.dropView = dropView;
  // ?view=indices&index=ndvi opens the Indices view of Then and now
  const view = new URLSearchParams(location.search).get("view");
  if (["classes", "photo", "change", "indices"].includes(view)) app.state.view = view;
  const index = new URLSearchParams(location.search).get("index");
  if (index) app.state.index = index;
  const measure = new URLSearchParams(location.search).get("measure");
  if (["heat", "relative_heat", "priority", "index"].includes(measure)) app.state.measure = measure;
  const year = Number(new URLSearchParams(location.search).get("year"));
  // Open on the "then" period so the swipe between then and now is the first thing seen.
  const then = data.grid.epochs && data.grid.epochs.before;
  app.ruler.set(year || (then ? then[1] : app.ruler.year));
  // ?finding=id opens one finding, ?pick=column,row the note for one spot
  // (handy for sharing a view, and for checking the app in tests).
  const params = new URLSearchParams(location.search);
  if (params.get("finding")) app.state.finding = params.get("finding");
  app.render();
  app.ruler.draw();
  if (params.get("pick")) app.note.show(...params.get("pick").split(",").map(Number));
}

// Show unexpected errors on the page too, so nothing fails silently.
window.addEventListener("error", event => {
  const box = document.getElementById("errors");
  if (box) box.textContent = `Error: ${event.message}`;
});

start();
