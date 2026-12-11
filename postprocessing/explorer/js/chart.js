// A small line chart in SVG with a draggable time cursor (used for the drop).

const SVG = "http://www.w3.org/2000/svg";

function element(name, attributes = {}, text) {
  const node = document.createElementNS(SVG, name);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  if (text !== undefined) node.textContent = text;
  return node;
}

// series: [{t, value}], label: axis label with unit, marks: [{t, label}]
export function lineChart(svg, { series, label, marks = [], guides = [], onScrub }) {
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
  // Guides: straight falls from (t, value) at a given speed, e.g. design descent rates.
  guides.forEach((g, i) => {
    const tEnd = Math.min(t1, g.t + Math.max(g.value - low, 0) / g.speed);
    svg.append(element("line", { x1: x(g.t), y1: y(g.value), x2: x(tEnd), y2: y(g.value - g.speed * (tEnd - g.t)),
                                 class: `chart-guide ${g.kind || ""}` }));
    // Labels at staggered heights along their lines so they do not overlap.
    const drop = Math.max(g.value - low, 0) * Math.max(0.78 - 0.17 * i, 0.1);
    const tLabel = g.t + drop / g.speed;
    if (g.label && tLabel <= t1) svg.append(element("text", { x: x(tLabel) + 3, y: y(g.value - drop) + 3,
                                              class: "chart-guide-label" }, g.label));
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

// One quantity against past hours: grey band 5-95%, darker band 25-75%, a tick at the
// median, a gold dot for the CanSat and an open dot for NASA POWER on drop day.
// q: {p5, p25, p50, p75, p95, cansat, drop_day_power, unit}
export function rangeStrip(svg, q) {
  const width = svg.clientWidth || 300, height = svg.clientHeight || 46;
  const pad = { left: 6, right: 6 };
  svg.replaceChildren();
  const values = [q.p5, q.p95, q.cansat, q.drop_day_power].filter(v => v !== null && v !== undefined);
  let low = Math.min(...values), high = Math.max(...values);
  const margin = (high - low) * 0.08 || 1;
  low -= margin; high += margin;
  const x = v => pad.left + (v - low) / (high - low) * (width - pad.left - pad.right);
  const mid = 18;
  svg.append(element("rect", { x: x(q.p5), y: mid - 6, width: Math.max(x(q.p95) - x(q.p5), 1), height: 12, class: "strip-wide" }));
  svg.append(element("rect", { x: x(q.p25), y: mid - 6, width: Math.max(x(q.p75) - x(q.p25), 1), height: 12, class: "strip-core" }));
  svg.append(element("line", { x1: x(q.p50), x2: x(q.p50), y1: mid - 8, y2: mid + 8, class: "strip-median" }));
  const tick = (v, anchor) => svg.append(element("text", { x: x(v), y: height - 4, class: "chart-tick", "text-anchor": anchor },
                                                 `${round(v)}`));
  tick(q.p5, "middle"); tick(q.p95, "middle");
  if (q.drop_day_power !== null && q.drop_day_power !== undefined) {
    svg.append(element("circle", { cx: x(q.drop_day_power), cy: mid, r: 5, class: "strip-power" }));
  }
  if (q.cansat !== null && q.cansat !== undefined) {
    svg.append(element("circle", { cx: x(q.cansat), cy: mid, r: 6, class: "strip-cansat" }));
  }
}

// Land cover of a small area year by year: one column per year, stacked by class share.
// years: [{year, shares: {name: 0..1 or null}}], classes: [{key, colour, label}]
export function yearColumns(svg, years, classes) {
  const width = svg.clientWidth || 300, height = svg.clientHeight || 90;
  const pad = { left: 4, right: 4, top: 4, bottom: 18 };
  svg.replaceChildren();
  if (!years.length) return;
  const y0 = years[0].year, y1 = years[years.length - 1].year;
  const span = Math.max(y1 - y0, 1);
  const step = (width - pad.left - pad.right) / (span + 1);
  const x = year => pad.left + (year - y0) * step;
  const h = height - pad.top - pad.bottom;
  for (const entry of years) {
    let top = pad.top;
    const known = classes.some(c => entry.shares[c.key] !== null);
    if (!known) continue;
    for (const c of classes) {
      const share = entry.shares[c.key] || 0;
      if (share <= 0) continue;
      svg.append(element("rect", { x: x(entry.year), y: top, width: Math.max(step - 1, 1), height: share * h,
                                   fill: c.colour }));
      top += share * h;
    }
  }
  const ticks = [y0, ...[1990, 2000, 2010, 2020].filter(v => v > y0 + 5 && v < y1 - 5), y1];
  ticks.forEach((v, i) => {
    const edge = i === 0 ? "start" : i === ticks.length - 1 ? "end" : "middle";
    const at = edge === "start" ? x(v) : edge === "end" ? x(v) + step : x(v) + step / 2;
    svg.append(element("text", { x: at, y: height - 4, class: "chart-tick", "text-anchor": edge }, String(v)));
  });
}

// Values per year as a line, a gold cursor at the chosen year, and an optional gold dot
// (e.g. the CanSat on drop day) at the right edge. points: [{year, value}]
export function yearLine(svg, { points, year, unit, label, dot = null, dotLabel = "" }) {
  const width = svg.clientWidth || 300, height = svg.clientHeight || 120;
  const pad = { left: 36, right: dot == null ? 12 : 48, top: 18, bottom: 20 };
  svg.replaceChildren();
  const real = points.filter(p => p.value !== null && Number.isFinite(p.value));
  if (real.length < 2) {
    svg.append(element("text", { x: 0, y: 20, class: "chart-empty" }, `${label}: not measured`));
    return;
  }
  const values = real.map(p => p.value).concat(dot == null ? [] : [dot]);
  let low = Math.min(...values), high = Math.max(...values);
  const margin = (high - low) * 0.1 || 1; low -= margin; high += margin;
  const y0 = real[0].year, y1 = Math.max(real[real.length - 1].year, dot == null ? 0 : real[real.length - 1].year);
  const x = v => pad.left + (v - y0) / Math.max(y1 - y0, 1) * (width - pad.left - pad.right);
  const y = v => height - pad.bottom - (v - low) / (high - low) * (height - pad.top - pad.bottom);
  svg.append(element("text", { x: 0, y: 11, class: "chart-label" }, label));
  svg.append(element("line", { x1: pad.left, x2: width - pad.right, y1: height - pad.bottom, y2: height - pad.bottom, class: "chart-axis" }));
  [low + margin, high - margin].forEach(v => svg.append(element("text", { x: pad.left - 5, y: y(v) + 4, class: "chart-tick", "text-anchor": "end" }, round(v))));
  [y0, y1].forEach((v, i) => svg.append(element("text", { x: x(v), y: height - 5, class: "chart-tick", "text-anchor": i ? "end" : "start" }, String(v))));
  // break the line where years are missing for more than 2 years
  let d = "";
  real.forEach((p, i) => { d += `${i && p.year - real[i - 1].year <= 2 ? "L" : "M"}${x(p.year).toFixed(1)},${y(p.value).toFixed(1)}`; });
  svg.append(element("path", { d, class: "yearline-line" }));
  real.forEach(p => svg.append(element("circle", { cx: x(p.year), cy: y(p.value), r: 1.8, class: "yearline-dot" })));
  if (year >= y0 && year <= y1) svg.append(element("line", { x1: x(year), x2: x(year), y1: pad.top - 4, y2: height - pad.bottom, class: "chart-cursor" }));
  if (dot != null) {
    // The CanSat sits to the right of the years: drop day, not a year of history.
    const cx = width - pad.right + 24;
    svg.append(element("line", { x1: width - pad.right + 10, x2: width - pad.right + 10, y1: pad.top, y2: height - pad.bottom, class: "chart-mark" }));
    svg.append(element("circle", { cx, cy: y(dot), r: 5, class: "strip-cansat" }));
    svg.append(element("text", { x: cx, y: height - 5, class: "chart-tick", "text-anchor": "middle" }, dotLabel));
  }
}
