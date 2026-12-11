// The map: one canvas that draws result pictures on the study-area grid.
//
// Coordinates used here:
//   grid  = (column, row) in pixels of the 30 m Landsat grid, (0, 0) top-left
//   screen = CSS pixels inside the canvas
// The view is a scale (screen pixels per grid pixel) and the screen position of
// the grid's top-left corner. Pan changes the offset, zoom changes the scale.

// Team colours (MCR and the ALTAIR emblem): navy ink, gold for everything drawn
// on top of the data, white paper. Gold lines get a thin navy casing so they
// read on dark sea and on hot orange land alike.
const PAPER = "#FFFFFF";
const INK = "#13213C";
const GOLD = "#E5AE41";
const FONT = "Montserrat, sans-serif";

export class MapView {
  constructor(canvas, grid) {
    this.canvas = canvas;
    this.grid = grid;
    this.context = canvas.getContext("2d");
    this.scale = 1;
    this.offset = { x: 0, y: 0 };
    this.scene = {};
    this.swipe = 0.5;           // where the swipe line sits, as a share of the map width
    this.listeners = {};
    this.resize();
    this.fit();
    this.attachEvents();
    // Until someone pans or zooms, keep the whole study area fitted to the window.
    this.userMoved = false;
    new ResizeObserver(() => {
      this.resize();
      if (!this.userMoved) this.fit();
      this.draw();
      this.emit("view");
    }).observe(canvas.parentElement);
  }

  on(name, handler) { this.listeners[name] = handler; }
  emit(name, ...args) { if (this.listeners[name]) this.listeners[name](...args); }

  resize() {
    const box = this.canvas.parentElement.getBoundingClientRect();
    const ratio = window.devicePixelRatio || 1;
    this.width = box.width;
    this.height = box.height;
    this.canvas.width = Math.round(box.width * ratio);
    this.canvas.height = Math.round(box.height * ratio);
    this.context.setTransform(ratio, 0, 0, ratio, 0, 0);
  }

  // Show the whole study area with room for the neatline labels.
  // A scene may ask for a closer view with focus: [west, south, east, north].
  fit() {
    const margin = 56;
    let box = { column: 0, row: 0, width: this.grid.width, height: this.grid.height };
    const focus = this.scene && this.scene.focus;
    if (focus) {
      const a = this.lonLatToGrid(focus[0], focus[3]), b = this.lonLatToGrid(focus[2], focus[1]);
      box = { column: a.column, row: a.row, width: b.column - a.column, height: b.row - a.row };
    }
    this.scale = Math.min((this.width - 2 * margin) / box.width, (this.height - 2 * margin) / box.height);
    this.offset.x = (this.width - box.width * this.scale) / 2 - box.column * this.scale;
    this.offset.y = (this.height - box.height * this.scale) / 2 - box.row * this.scale;
  }

  toScreen(column, row) {
    return { x: this.offset.x + column * this.scale, y: this.offset.y + row * this.scale };
  }
  toGrid(x, y) {
    return { column: (x - this.offset.x) / this.scale, row: (y - this.offset.y) / this.scale };
  }

  // Longitude/latitude <-> grid. Over 5 km a straight-line conversion is close
  // enough for drawing and for the read-out (it is not used for any result).
  lonLatToGrid(lon, lat) {
    const [w, s, e, n] = this.grid.bounds_lonlat;
    return { column: (lon - w) / (e - w) * this.grid.width, row: (n - lat) / (n - s) * this.grid.height };
  }
  gridToLonLat(column, row) {
    const [w, s, e, n] = this.grid.bounds_lonlat;
    return { lon: w + column / this.grid.width * (e - w), lat: n - row / this.grid.height * (n - s) };
  }

  setScene(scene) {
    const before = JSON.stringify(this.scene.focus || null), after = JSON.stringify(scene.focus || null);
    this.scene = scene;
    if (before !== after) { this.userMoved = false; this.fit(); this.emit("view"); }
    this.draw();
  }

  // ------------------------------------------------------------- drawing

  draw() {
    const c = this.context;
    c.fillStyle = PAPER;
    c.fillRect(0, 0, this.width, this.height);
    c.imageSmoothingEnabled = false;   // keep satellite pixels square
    const { left, right, swipe, dim, overlay, lines = [], markers = [], labels = [], outline, caption,
            leftBase, rightBase, alpha = 1 } = this.scene;
    // A coarse layer (surface heat, 100 m) can sit see-through on a sharper photo of the same years.
    if (leftBase) this.drawLayer(leftBase);
    if (left) this.drawLayer(left, leftBase ? alpha : 1);
    if (swipe && right) this.drawSwiped(right, rightBase, alpha);
    else if (right && !swipe) this.drawLayer(right, rightBase ? alpha : 1);
    if (overlay) this.drawGridImage(overlay);
    if (dim) this.drawHatch(dim);
    if (outline) this.drawOutline(outline);
    lines.forEach(line => this.drawLine(line));
    labels.forEach(({ lon, lat, text }) => {
      const g = this.lonLatToGrid(lon, lat);
      const p = this.toScreen(g.column, g.row);
      this.haloText(text, p.x, p.y + 14, { size: 11, colour: INK, align: "center", weight: 600 });
    });
    markers.forEach(marker => this.drawMarker(marker));
    this.drawNeatline();
    if (swipe && right) this.drawSwipeHandle(swipe);
    if (caption) this.drawCaption(caption);
    this.drawScaleBar();
    this.drawNorthArrow();
  }

  layerRect(layer) {
    const [w, s, e, n] = layer.bounds_lonlat || this.grid.bounds_lonlat;
    const a = this.toScreen(...Object.values(this.lonLatToGrid(w, n)));
    const b = this.toScreen(...Object.values(this.lonLatToGrid(e, s)));
    return { x: a.x, y: a.y, w: b.x - a.x, h: b.y - a.y };
  }

  drawLayer(layer, alpha = 1) {
    if (!layer || !layer.image) return;
    const r = this.layerRect(layer);
    this.context.globalAlpha = alpha;
    this.context.drawImage(layer.image, r.x, r.y, r.w, r.h);
    this.context.globalAlpha = 1;
  }

  // The right-hand picture is shown only to the right of the swipe line.
  drawSwiped(layer, base = null, alpha = 1) {
    const c = this.context;
    const x = this.swipe * this.width;
    c.save();
    c.beginPath();
    c.rect(x, 0, this.width - x, this.height);
    c.clip();
    c.fillStyle = PAPER;
    c.fillRect(x, 0, this.width - x, this.height);
    if (base) this.drawLayer(base);
    this.drawLayer(layer, base ? alpha : 1);
    c.restore();
  }

  drawGridImage(canvas) {
    const a = this.toScreen(0, 0);
    this.context.drawImage(canvas, a.x, a.y, this.grid.width * this.scale, this.grid.height * this.scale);
  }

  // Diagonal lines over the map: "this is not a measurement" (projected years).
  drawHatch(label) {
    const c = this.context;
    const a = this.toScreen(0, 0);
    const w = this.grid.width * this.scale, h = this.grid.height * this.scale;
    c.save();
    c.beginPath(); c.rect(a.x, a.y, w, h); c.clip();
    c.fillStyle = "rgba(255, 255, 255, 0.55)";
    c.fillRect(a.x, a.y, w, h);
    c.strokeStyle = "rgba(19, 33, 60, 0.35)";
    c.lineWidth = 1;
    for (let d = -h; d < w; d += 9) {
      c.beginPath(); c.moveTo(a.x + d, a.y + h); c.lineTo(a.x + d + h, a.y); c.stroke();
    }
    c.restore();
    // dim: true only hatches; a text also writes it on the map
    if (typeof label === "string") {
      this.haloText(label, a.x + w / 2, a.y + h / 2, { size: 16, colour: INK, align: "center", weight: 600 });
    }
  }

  drawOutline(points) {
    const c = this.context;
    c.save();
    c.beginPath();
    points.forEach(([lon, lat], i) => {
      const g = this.lonLatToGrid(lon, lat);
      const p = this.toScreen(g.column, g.row);
      i ? c.lineTo(p.x, p.y) : c.moveTo(p.x, p.y);
    });
    c.closePath();
    c.strokeStyle = INK; c.lineWidth = 3.5; c.stroke();
    c.strokeStyle = GOLD; c.lineWidth = 1.5; c.setLineDash([5, 3]); c.stroke();
    c.restore();
  }

  // colour "accent" means gold with a navy casing; any other value is drawn as given.
  drawLine({ points, colour = INK, width = 1.2, dash = [] }) {
    const c = this.context;
    c.save();
    c.beginPath();
    points.forEach(([lon, lat], i) => {
      const g = this.lonLatToGrid(lon, lat);
      const p = this.toScreen(g.column, g.row);
      i ? c.lineTo(p.x, p.y) : c.moveTo(p.x, p.y);
    });
    if (colour === "accent") {
      c.strokeStyle = INK; c.lineWidth = width + 2; c.stroke();
      colour = GOLD;
    }
    c.strokeStyle = colour; c.lineWidth = width; c.setLineDash(dash);
    c.stroke(); c.restore();
  }

  drawMarker({ lon, lat, label }) {
    const g = this.lonLatToGrid(lon, lat);
    const p = this.toScreen(g.column, g.row);
    const c = this.context;
    c.save();
    const mark = () => {
      c.beginPath(); c.arc(p.x, p.y, 6, 0, 2 * Math.PI); c.stroke();
      c.beginPath(); c.moveTo(p.x - 10, p.y); c.lineTo(p.x + 10, p.y);
      c.moveTo(p.x, p.y - 10); c.lineTo(p.x, p.y + 10); c.stroke();
    };
    c.strokeStyle = INK; c.lineWidth = 3.5; mark();
    c.strokeStyle = GOLD; c.lineWidth = 1.5; mark();
    c.restore();
    if (label) this.haloText(label, p.x + 12, p.y - 10, { size: 12, colour: INK, weight: 600 });
  }

  // A cartographic neatline: thin frame with minute ticks of latitude/longitude.
  drawNeatline() {
    const c = this.context;
    const a = this.toScreen(0, 0);
    const w = this.grid.width * this.scale, h = this.grid.height * this.scale;
    c.save();
    c.strokeStyle = INK; c.lineWidth = 1;
    c.strokeRect(Math.round(a.x) + 0.5, Math.round(a.y) + 0.5, Math.round(w), Math.round(h));
    c.fillStyle = INK;
    c.font = `11px ${FONT}`;
    const [west, south, east, north] = this.grid.bounds_lonlat;
    const step = 1 / 60;   // one minute of arc
    for (let lon = Math.ceil(west / step) * step; lon < east; lon += step) {
      const x = a.x + (lon - west) / (east - west) * w;
      if (x < 0 || x > this.width) continue;
      c.beginPath(); c.moveTo(x, a.y + h); c.lineTo(x, a.y + h + 5); c.stroke();
      c.textAlign = "center";
      c.fillText(degrees(lon, "E"), x, a.y + h + 17);
    }
    for (let lat = Math.ceil(south / step) * step; lat < north; lat += step) {
      const y = a.y + (north - lat) / (north - south) * h;
      if (y < 0 || y > this.height) continue;
      c.beginPath(); c.moveTo(a.x - 5, y); c.lineTo(a.x, y); c.stroke();
      c.textAlign = "right";
      c.fillText(degrees(lat, "N"), a.x - 8, y + 4);
    }
    c.restore();
  }

  drawSwipeHandle(labels) {
    const c = this.context;
    const x = Math.round(this.swipe * this.width) + 0.5;
    const top = Math.max(this.toScreen(0, 0).y - 34, 4);
    const bottom = Math.min(this.toScreen(0, this.grid.height).y + 8, this.height);
    c.save();
    c.strokeStyle = INK; c.lineWidth = 4;
    c.beginPath(); c.moveTo(x, top); c.lineTo(x, bottom); c.stroke();
    c.strokeStyle = GOLD; c.lineWidth = 2;
    c.beginPath(); c.moveTo(x, top); c.lineTo(x, bottom); c.stroke();
    c.fillStyle = GOLD;   // two small arrow heads: "drag sideways"
    c.beginPath(); c.moveTo(x - 8, top + 6); c.lineTo(x - 2, top + 1); c.lineTo(x - 2, top + 11); c.fill();
    c.beginPath(); c.moveTo(x + 8, top + 6); c.lineTo(x + 2, top + 1); c.lineTo(x + 2, top + 11); c.fill();
    c.restore();
    this.haloText(labels.left, x - 13, top + 11, { size: 14, colour: INK, align: "right", weight: 600 });
    this.haloText(labels.right, x + 13, top + 11, { size: 14, colour: INK, align: "left", weight: 600 });
  }

  // A line of text above the map frame, e.g. "2036: trend projection".
  drawCaption({ title, detail }) {
    const a = this.toScreen(0, 0), b = this.toScreen(this.grid.width, 0);
    const x = (Math.max(a.x, 0) + Math.min(b.x, this.width)) / 2;
    // Above the map frame; when zoomed in (frame off screen), at the foot of the view instead,
    // so it does not sit on the swipe labels.
    const y = a.y - 34 >= 18 ? a.y - 34 : this.height - 52;
    this.haloText(title, x, y, { size: 15, colour: INK, align: "center", weight: 700 });
    if (detail) this.haloText(detail, x, y + 17, { size: 12, colour: "#586378", align: "center", weight: 500 });
  }

  // Scale bar with a round length (100 m, 200 m, 500 m, 1 km ...).
  drawScaleBar() {
    const metresPerPixel = this.grid.resolution_m / this.scale;
    const target = 120 * metresPerPixel;
    const nice = [50, 100, 200, 250, 500, 1000, 2000, 2500, 5000].find(v => v >= target * 0.6) || 5000;
    const length = nice / metresPerPixel;
    const c = this.context;
    const corner = this.toScreen(0, this.grid.height);   // under the map frame, left
    const x = Math.max(corner.x, 16), y = Math.min(corner.y + 40, this.height - 12);
    c.save();
    c.fillStyle = INK; c.strokeStyle = INK; c.lineWidth = 1;
    c.fillRect(x, y, length / 2, 4);
    c.strokeRect(x + 0.5, y + 0.5, length, 4);
    c.restore();
    // halo text, so the numbers read on a zoomed-in photo as well as on paper
    this.haloText("0", x - 2, y - 5, { size: 11, weight: 500 });
    this.haloText(nice >= 1000 ? `${nice / 1000} km` : `${nice} m`, x + length + 4, y - 5,
                  { size: 11, weight: 500, align: "right" });
  }

  drawNorthArrow() {
    const c = this.context;
    const corner = this.toScreen(this.grid.width, 0);    // beside the map frame, top right
    const x = Math.min(corner.x + 26, this.width - 16), y = Math.max(corner.y + 24, 30);
    c.save();
    c.fillStyle = INK; c.strokeStyle = INK; c.lineWidth = 1;
    c.beginPath(); c.moveTo(x, y - 22); c.lineTo(x + 7, y); c.lineTo(x, y - 6); c.closePath(); c.fill();
    c.beginPath(); c.moveTo(x, y - 22); c.lineTo(x - 7, y); c.lineTo(x, y - 6); c.closePath(); c.stroke();
    c.font = `600 13px ${FONT}`; c.textAlign = "center";
    c.fillText("N", x, y + 16);
    c.restore();
  }

  // Map lettering with a paper-coloured halo instead of a box behind it.
  haloText(text, x, y, { size = 13, colour = INK, align = "left", weight = 500 } = {}) {
    const c = this.context;
    c.save();
    c.font = `${weight} ${size}px ${FONT}`;
    c.textAlign = align;
    c.lineJoin = "round";
    c.strokeStyle = PAPER; c.lineWidth = 4;
    c.strokeText(text, x, y);
    c.fillStyle = colour;
    c.fillText(text, x, y);
    c.restore();
  }

  // ------------------------------------------------------------- input

  attachEvents() {
    const canvas = this.canvas;
    let press = null;
    canvas.addEventListener("pointerdown", event => {
      canvas.setPointerCapture(event.pointerId);
      const x = event.offsetX, y = event.offsetY;
      const nearSwipe = this.scene.swipe && Math.abs(x - this.swipe * this.width) < 10;
      const painting = this.scene.paint && !event.shiftKey && event.button === 0;
      press = { x, y, moved: false, kind: nearSwipe ? "swipe" : painting ? "paint" : "pan" };
      if (press.kind === "paint") this.emitPaint(x, y);
    });
    canvas.addEventListener("pointermove", event => {
      const x = event.offsetX, y = event.offsetY;
      this.emitHover(x, y);
      if (!press) return;
      if (Math.hypot(x - press.x, y - press.y) > 3) press.moved = true;
      if (press.kind === "swipe") {
        this.swipe = Math.min(Math.max(x / this.width, 0.02), 0.98);
      } else if (press.kind === "paint") {
        this.emitPaint(x, y);
        return;
      } else {
        this.offset.x += event.movementX;
        this.offset.y += event.movementY;
        this.userMoved = true;
      }
      this.draw();
      this.emit("view");
    });
    canvas.addEventListener("pointerup", event => {
      if (press && !press.moved && press.kind === "pan") {
        const g = this.toGrid(event.offsetX, event.offsetY);
        this.emit("pick", Math.floor(g.column), Math.floor(g.row), event.offsetX, event.offsetY);
      }
      press = null;
    });
    canvas.addEventListener("wheel", event => {
      event.preventDefault();
      const factor = Math.exp(-event.deltaY * 0.0015);
      this.zoomAt(event.offsetX, event.offsetY, factor);
    }, { passive: false });
    canvas.addEventListener("dblclick", () => { this.userMoved = false; this.fit(); this.draw(); this.emit("view"); });
  }

  zoomAt(x, y, factor) {
    const before = this.toGrid(x, y);
    this.userMoved = true;
    this.scale = Math.min(Math.max(this.scale * factor, 1), 80);
    this.offset.x = x - before.column * this.scale;
    this.offset.y = y - before.row * this.scale;
    this.draw();
    this.emit("view");
  }

  emitHover(x, y) {
    const g = this.toGrid(x, y);
    const inside = g.column >= 0 && g.row >= 0 && g.column < this.grid.width && g.row < this.grid.height;
    this.emit("hover", inside ? this.gridToLonLat(g.column, g.row) : null);
  }

  emitPaint(x, y) {
    const g = this.toGrid(x, y);
    this.emit("paint", g.column, g.row);
  }
}

function degrees(value, hemisphere) {
  const whole = Math.floor(value);
  const minutes = Math.round((value - whole) * 60);
  return `${whole}°${String(minutes).padStart(2, "0")}′ ${hemisphere}`;
}
