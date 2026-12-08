// A small line chart in SVG with a draggable time cursor (used for the drop).

const SVG = "http://www.w3.org/2000/svg";

function element(name, attributes = {}, text) {
  const node = document.createElementNS(SVG, name);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  if (text !== undefined) node.textContent = text;
  return node;
}

// series: [{t, value}], label: axis label with unit, marks: [{t, label}]
export function lineChart(svg, { series, label, marks = [], onScrub }) {
  const width = svg.clientWidth || 300, height = svg.clientHeight || 160;
  const pad = { left: 40, right: 8, top: 24, bottom: 26 };
  svg.replaceChildren();
  const points = series.filter(p => p.value !== null && Number.isFinite(p.value));
  if (points.length < 2) {
    svg.append(element("text", { x: 0, y: 20, class: "chart-empty" }, `${label}: not measured`));
    return () => {};
  }
  const t0 = points[0].t, t1 = points[points.length - 1].t;
  let low = Math.min(...points.map(p => p.value)), high = Math.max(...points.map(p => p.value));
  if (high - low < 1e-6) { low -= 1; high += 1; }
  const x = t => pad.left + (t - t0) / (t1 - t0) * (width - pad.left - pad.right);
  const y = v => height - pad.bottom - (v - low) / (high - low) * (height - pad.top - pad.bottom);

  svg.append(element("line", { x1: pad.left, x2: width - pad.right, y1: height - pad.bottom,
                               y2: height - pad.bottom, class: "chart-axis" }));
  [low, high].forEach(v => svg.append(element("text", { x: pad.left - 6, y: y(v) + 4, class: "chart-tick",
                                                        "text-anchor": "end" }, round(v))));
  svg.append(element("text", { x: pad.left, y: height - 6, class: "chart-tick" }, "0 s"));
  svg.append(element("text", { x: width - pad.right, y: height - 6, class: "chart-tick", "text-anchor": "end" },
                     `${Math.round(t1 - t0)} s`));
  svg.append(element("text", { x: 0, y: 12, class: "chart-label" }, label));
  // Event lines; labels alternate top and bottom so close events do not collide.
  marks.forEach((m, i) => {
    svg.append(element("line", { x1: x(m.t), x2: x(m.t), y1: pad.top, y2: height - pad.bottom, class: "chart-mark" }));
    const atTop = i % 2 === 0;
    svg.append(element("text", { x: x(m.t) + (atTop ? -3 : 3), y: atTop ? pad.top + 10 : height - pad.bottom - 4,
                                 "text-anchor": atTop ? "end" : "start", class: "chart-mark-label" }, m.label));
  });
  svg.append(element("polyline", { points: points.map(p => `${x(p.t)},${y(p.value)}`).join(" "),
                                   class: "chart-line" }));
  const cursor = element("line", { y1: pad.top, y2: height - pad.bottom, class: "chart-cursor" });
  svg.append(cursor);

  // Move the cursor to time t and tell the caller.
  const scrub = t => {
    const clamped = Math.min(Math.max(t, t0), t1);
    cursor.setAttribute("x1", x(clamped));
    cursor.setAttribute("x2", x(clamped));
    if (onScrub) onScrub(clamped);
  };
  let dragging = false;
  const fromEvent = event => {
    const box = svg.getBoundingClientRect();
    return t0 + (event.clientX - box.left - pad.left) / (width - pad.left - pad.right) * (t1 - t0);
  };
  svg.onpointerdown = event => { dragging = true; svg.setPointerCapture(event.pointerId); scrub(fromEvent(event)); };
  svg.onpointermove = event => { if (dragging) scrub(fromEvent(event)); };
  svg.onpointerup = () => { dragging = false; };
  return scrub;
}

function round(v) {
  return Math.abs(v) >= 100 ? v.toFixed(0) : v.toFixed(1);
}

// Share of each class over the years, 0 to 100%. Real years are solid lines,
// projected years dashed with their 95% range shaded; a gold line marks the
// year chosen on the ruler. series: [{name, colour, points: [{year, share,
// low, high, projected}]}] with shares between 0 and 1.
export function shareChart(svg, { series, year, label }) {
  const width = svg.clientWidth || 300, height = svg.clientHeight || 170;
  const pad = { left: 34, right: 40, top: 20, bottom: 22 };
  svg.replaceChildren();
  const all = series.flatMap(s => s.points);
  if (all.length < 2) {
    svg.append(element("text", { x: 0, y: 20, class: "chart-empty" }, `${label}: not measured`));
    return;
  }
  const y0 = Math.min(...all.map(p => p.year)), y1 = Math.max(...all.map(p => p.year));
  const x = v => pad.left + (v - y0) / (y1 - y0) * (width - pad.left - pad.right);
  const y = v => height - pad.bottom - v * (height - pad.top - pad.bottom);
  svg.append(element("text", { x: 0, y: 11, class: "chart-label" }, label));
  [0, 0.5, 1].forEach(v => {
    svg.append(element("line", { x1: pad.left, x2: width - pad.right, y1: y(v), y2: y(v),
                                 class: v === 0 ? "chart-axis" : "chart-grid" }));
    svg.append(element("text", { x: pad.left - 5, y: y(v) + 4, class: "chart-tick", "text-anchor": "end" },
                       `${Math.round(v * 100)}%`));
  });
  const lastReal = Math.max(...all.filter(p => !p.projected).map(p => p.year));
  [y0, lastReal, y1].filter((v, i, a) => a.indexOf(v) === i).forEach(v =>
    svg.append(element("text", { x: x(v), y: height - 6, class: "chart-tick", "text-anchor": "middle" }, String(v))));
  svg.append(element("line", { x1: x(lastReal), x2: x(lastReal), y1: pad.top, y2: height - pad.bottom, class: "chart-mark" }));
  const path = points => points.map((p, i) => `${i ? "L" : "M"}${x(p.year).toFixed(1)},${y(p.share).toFixed(1)}`).join("");
  for (const s of series) {
    const real = s.points.filter(p => !p.projected);
    const ahead = s.points.filter(p => p.projected);
    const joined = real.length ? [real[real.length - 1], ...ahead] : ahead;
    const band = joined.filter(p => p.low != null && p.high != null || !p.projected);
    if (ahead.length && band.length > 1) {
      const top = band.map(p => [x(p.year), y(p.projected ? p.high : p.share)]);
      const bottom = band.map(p => [x(p.year), y(p.projected ? p.low : p.share)]).reverse();
      svg.append(element("path", { d: "M" + [...top, ...bottom].map(q => q.map(n => n.toFixed(1)).join(",")).join("L") + "Z",
                                   fill: s.colour, "fill-opacity": 0.18, stroke: "none" }));
    }
    svg.append(element("path", { d: path(real), class: "share-line", stroke: s.colour }));
    if (ahead.length) svg.append(element("path", { d: path(joined), class: "share-line projected", stroke: s.colour }));
    const end = s.points[s.points.length - 1];
    svg.append(element("text", { x: width - pad.right + 4, y: y(end.share) + 4, class: "chart-tick share-end" },
                       `${Math.round(end.share * 100)}%`));
  }
  if (year >= y0 && year <= y1) {
    svg.append(element("line", { x1: x(year), x2: x(year), y1: pad.top - 4, y2: height - pad.bottom, class: "chart-cursor" }));
  }
}
