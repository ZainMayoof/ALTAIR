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
