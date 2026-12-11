// The year ruler along the bottom, drawn like the scale on a survey map.
// A solid tick = a year we have satellite maps for. No tick = no usable scenes.
// A dashed blue tick = a projected year (a trend, not a measurement).

const SVG = "http://www.w3.org/2000/svg";
const FIRST = 1986, LAST = 2036;

function element(name, attributes = {}, text) {
  const node = document.createElementNS(SVG, name);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  if (text !== undefined) node.textContent = text;
  return node;
}

export class YearRuler {
  // observed: years with maps; projected: future years with shares only;
  // epochs: {before: [a, b], after: [c, d]}
  constructor(svg, { observed, projected, epochs }) {
    this.svg = svg;
    this.observed = new Set(observed);
    this.projected = new Set(projected);
    this.epochs = epochs;
    this.years = [...observed, ...projected].sort((a, b) => a - b);
    this.year = Math.max(...observed);
    this.listeners = [];
    this.attach();
    new ResizeObserver(() => this.draw()).observe(svg);
  }

  onChange(handler) { this.listeners.push(handler); }

  set(year) {
    const nearest = this.years.reduce((best, y) => Math.abs(y - year) < Math.abs(best - year) ? y : best);
    if (nearest === this.year) return;
    this.year = nearest;
    this.draw();
    this.listeners.forEach(handler => handler(nearest));
  }

  // Arrow keys step to the previous or next year that has data.
  step(direction) {
    const i = this.years.indexOf(this.year) + direction;
    if (i >= 0 && i < this.years.length) this.set(this.years[i]);
  }

  x(year) {
    const width = this.svg.clientWidth;
    return 40 + (year - FIRST) / (LAST - FIRST) * (width - 80);
  }

  draw() {
    const svg = this.svg;
    svg.replaceChildren();
    const base = 34;
    svg.append(element("line", { x1: this.x(FIRST), x2: this.x(LAST), y1: base, y2: base, class: "ruler-base" }));
    for (const [name, [a, b]] of Object.entries(this.epochs || {})) {
      svg.append(element("line", { x1: this.x(a) - 3, x2: this.x(b) + 3, y1: base + 22, y2: base + 22,
                                   class: "ruler-epoch" }));
      svg.append(element("text", { x: (this.x(a) + this.x(b)) / 2, y: base + 36, class: "ruler-epoch-label" },
                         name === "before" ? "then" : "now"));
    }
    for (let year = FIRST; year <= LAST; year++) {
      const x = this.x(year);
      const major = year % 5 === 0;
      if (this.observed.has(year)) {
        svg.append(element("line", { x1: x, x2: x, y1: base, y2: base - (major ? 12 : 8), class: "ruler-tick" }));
      } else if (this.projected.has(year)) {
        svg.append(element("line", { x1: x, x2: x, y1: base, y2: base - 12, class: "ruler-tick projected" }));
      }
      if (major) svg.append(element("text", { x, y: base + 15, class: "ruler-label" }, String(year)));
    }
    const x = this.x(this.year);
    const projected = this.projected.has(this.year);
    svg.append(element("path", { d: `M ${x} ${base - 2} l -6 -12 h 12 z`,
                                 class: projected ? "ruler-mark projected" : "ruler-mark" }));
    svg.append(element("text", { x, y: base - 18, class: "ruler-year" }, String(this.year)));
  }

  attach() {
    let dragging = false;
    const move = event => {
      const box = this.svg.getBoundingClientRect();
      const share = (event.clientX - box.left - 40) / (box.width - 80);
      this.set(Math.round(FIRST + share * (LAST - FIRST)));
    };
    this.svg.addEventListener("pointerdown", event => { dragging = true; this.svg.setPointerCapture(event.pointerId); move(event); });
    this.svg.addEventListener("pointermove", event => { if (dragging) move(event); });
    this.svg.addEventListener("pointerup", () => { dragging = false; });
  }
}
