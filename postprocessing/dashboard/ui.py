"""Colours, CSS, banner, shoreline, tables, class key, chart style and map drawing."""

import base64
import io
from pathlib import Path

import altair as alt
import numpy as np
import pandas as pd
import streamlit as st
from PIL import Image, ImageDraw, ImageFont

from data import contracts

HERE = Path(__file__).parent

NAVY, BLUE, GOLD = "#13213C", "#1D5D90", "#E5AE41"  # team colours from the MCR
NIGHT = "#101C36"                                    # header and home banner
SEA, SHALLOW, SAND = "#1F6091", "#3E8F8C", "#E2C48A"  # the shoreline edge
MUTED, RULE = "#586378", "#DFE4EC"
HEIGHT_LINE, TEMPERATURE_LINE, PRESSURE_LINE = "#2E8577", "#B0604A", BLUE

CSS = f"""
<style>
  [data-testid="stMain"] {{ overflow-x: clip; container-type: inline-size; }}
  .block-container {{ max-width: 1360px; padding: 4.2rem 2.4rem 3rem; }}
  header[data-testid="stHeader"] {{ background: {NIGHT}; }}
  header[data-testid="stHeader"] button, header[data-testid="stHeader"] button span {{ color: #fff; }}
  img.stLogo {{ height: 2.9rem; max-width: none; }}
  [data-testid="stTopNavLink"] {{ background: transparent !important; border-radius: 0; }}
  [data-testid="stTopNavLink"] * {{ color: #C5D0E4 !important; }}
  [data-testid="stTopNavLink"][aria-current="page"] {{ box-shadow: inset 0 -2px 0 {GOLD}; }}
  [data-testid="stTopNavLink"][aria-current="page"] * {{ color: #fff !important; }}
  *:focus-visible {{ outline: 2px solid {GOLD}; outline-offset: 2px; }}
  ::selection {{ background: {GOLD}; color: {NIGHT}; }}
  .stMain, .stMain p, .stMain td {{ font-variant-numeric: tabular-nums; }}

  /* page head: title, one line, tags */
  .head {{ display: flex; align-items: baseline; gap: 1.2rem; flex-wrap: wrap; margin: 0 0 .4rem; }}
  .head h1 {{ font: 600 2rem Montserrat, sans-serif; margin: 0; padding: 0; line-height: 1.15; color: {NAVY}; }}
  .head .line {{ color: {MUTED}; font-size: 1.02rem; margin: 0; max-width: 62ch; }}
  .tags {{ display: flex; gap: 1.2rem; flex-wrap: wrap; }}
  .tags .tag {{ margin-left: 0; }}
  [data-testid="stElementToolbar"] {{ display: none; }}
  .stMain h2, .stMain h3 {{ font-family: Montserrat, sans-serif; letter-spacing: -.005em; }}
  .stMain h2 {{ font-size: 1.15rem; margin: 1.6rem 0 .5rem; padding: 0; }}

  /* tags: a caveat that sits beside the number it qualifies. Hover or focus for the long form. */
  .tag {{ margin-left: .7rem; font: 600 .82rem Montserrat, sans-serif; color: {MUTED}; cursor: default; white-space: nowrap; }}
  .tag.warn {{ color: #A26A00; }}
  .tag.bad {{ color: #B0432B; }}
  .tag.good {{ color: #1F7A68; }}
  .tag.synth {{ color: #A26A00; margin: 0 0 .3rem; letter-spacing: .06em; text-transform: uppercase; font-size: .74rem; }}

  /* figures: plain numbers separated by hairlines, no boxes */
  .figs {{ display: flex; flex-wrap: wrap; gap: 1.2rem 0; margin: 1.4rem 0 .4rem; }}
  .figs > div {{ padding: 0 2.2rem; border-left: 1px solid {RULE}; flex: 0 1 auto; }}
  .figs > div:first-child {{ padding-left: 0; border-left: 0; }}
  .figs .n {{ font: 600 3.2rem/1 Montserrat, sans-serif; color: {NAVY}; letter-spacing: -.025em; }}
  .figs .n small {{ font-size: 1.05rem; font-weight: 500; color: {MUTED}; margin-left: .3rem; letter-spacing: 0; }}
  .figs .l {{ color: {MUTED}; font-size: .92rem; margin-top: .45rem; max-width: 24ch; }}
  .figs.sm .n {{ font-size: 2.2rem; }}
  .sentence {{ font: 500 1.35rem/1.45 Montserrat, sans-serif; color: {NAVY}; max-width: 62ch; margin: 1.4rem 0 .6rem; }}
  .sentence b {{ font-weight: 700; border-bottom: 3px solid {GOLD}; }}

  .band {{ position: relative; height: 10px; background: {RULE}; margin: .9rem 0 .3rem; border-radius: 1px; max-width: 720px; }}
  .band .ok {{ position: absolute; top: 0; bottom: 0; background: #A9D6CB; }}
  .band .at {{ position: absolute; top: -5px; width: 3px; height: 20px; background: {NAVY}; }}
  .band .lo {{ position: absolute; top: 16px; font-size: .72rem; color: {MUTED}; }}

  /* scorecard: a ruled list, status as a coloured word */
  .rows {{ columns: 2 420px; column-gap: 3rem; margin: .4rem 0; }}
  .rows > div {{ display: flex; gap: 1rem; align-items: baseline; padding: .55rem 0; border-bottom: 1px solid {RULE}; break-inside: avoid; }}
  .rows .id {{ font: 600 .85rem Montserrat, sans-serif; color: {MUTED}; width: 1.8rem; }}
  .rows .what {{ flex: 1; font-size: .98rem; }}
  .rows .what small {{ display: block; color: {MUTED}; font-size: .8rem; }}
  .rows .st {{ font: 600 .75rem Montserrat, sans-serif; letter-spacing: .05em; text-transform: uppercase; white-space: nowrap; }}
  .rows .met {{ color: #1F7A68; }} .rows .notmet {{ color: #B0432B; }} .rows .nm {{ color: {MUTED}; }}

  /* readouts under a scrubber */
  .read {{ display: flex; gap: 2rem; flex-wrap: wrap; margin: .2rem 0 .6rem; }}
  .read div b {{ display: block; font: 600 1.7rem/1.1 Montserrat, sans-serif; color: {NAVY}; }}
  .read div span {{ color: {MUTED}; font-size: .85rem; }}

  [data-testid="stSidebar"] {{ border-right: 0; }}
  [data-testid="stSidebarHeader"] {{ background: {NIGHT}; box-shadow: -4rem 0 0 {NIGHT}, 4rem 0 0 {NIGHT}; height: 3.75rem; margin-bottom: 1.2rem; padding: 0 0 0 .2rem; }}
  [data-testid="stSidebar"] h3 {{ color: {BLUE}; font: 700 .78rem Montserrat, sans-serif; letter-spacing: .08em; text-transform: uppercase; }}
  [data-testid="stSidebar"] label p {{ font-size: .88rem; }}
  [data-testid="stSidebar"] [data-testid="stBaseButton-pills"],
  [data-testid="stSidebar"] [data-testid="stBaseButton-segmented_control"] {{ background: #fff; color: {NAVY}; border: 1px solid #C9D1DE; }}
  [data-testid="stSidebar"] [data-testid="stBaseButton-pillsActive"],
  [data-testid="stSidebar"] [data-testid="stBaseButton-segmented_controlActive"] {{ background: {NAVY}; color: #fff; border-color: {NAVY}; font-weight: 600; }}
  [data-testid="stImage"] img, [data-testid="stImageContainer"] img {{ border-radius: 0; }}
  p {{ max-width: 72ch; }}
  .scroll {{ overflow-x: auto; }}
  table.plain {{ width: 100%; border-collapse: collapse; margin: .4rem 0 1rem; font-size: .95rem; }}
  table.plain th, table.plain td {{ text-align: left; padding: .45rem .8rem .45rem 0; border: none;
                                   border-bottom: 1px solid {RULE}; vertical-align: top; }}
  table.plain th {{ font-weight: 600; border-bottom: 2px solid {NAVY}; }}
  table.plain tr {{ border: none; }}
  .key span {{ margin-right: 1.2rem; white-space: nowrap; }}
  div.key {{ margin: .2rem 0 .5rem; display: flex; flex-wrap: wrap; row-gap: .3rem; font-size: .9rem; }}
  .key i {{ display: inline-block; width: .8rem; height: .8rem; margin-right: .4rem; }}
  .bar {{ display: inline-block; height: .7rem; margin-right: .6rem; }}
  .note {{ color: {MUTED}; font-size: .9rem; }}
  .foot {{ color: {MUTED}; font-size: .8rem; margin-top: 2rem; }}
  @media (max-width: 760px) {{
    .block-container {{ padding: 4rem 1rem 2rem; }}
    .head h1 {{ font-size: 1.6rem; }}
    .strip .n {{ font-size: 2.1rem; }}
  }}
</style>
"""


def data_uri(svg):
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


def tag(text, tip="", tone=""):
    """A short caveat that sits beside a number. tip is the long form, on hover or keyboard focus."""
    return (f"<span class='tag {tone}' tabindex='0' title='{escape(tip).replace(chr(39), '&#39;')}'>"
            f"{escape(text)}</span>")


def head(title, line="", tags=""):
    """Page title, one line, and tags. Nothing else belongs above the controls."""
    st.html(f"<div class='head'><h1>{escape(title)}</h1><p class='line'>{escape(line)}</p><span class='tags'>{tags}</span></div>")


def help_popover(text):
    """The long explanation, closed by default, for a reader who wants it."""
    with st.popover("How to read this", icon=":material/help:"):
        st.markdown(text)


def jpeg_uri(picture):
    """A picture array as a small JPEG data address, for use inside the page."""
    buffer = io.BytesIO()
    Image.fromarray(np.asarray(picture)[:, :, :3]).save(buffer, "JPEG", quality=90)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()


def png_uri(image):
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, "PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()


def swipe(left, right, left_label, right_label, height=520, pixelated=False, fit="contain", key=None):
    """key: pass something that changes whenever the pictures do, so the page is not rebuilt on every click."""
    if fit == "contain" and getattr(left, "width", 0):
        height = int(min(height, max(300, 940 * left.height / left.width)))
    build = _swipe_cached if key is not None else _swipe_html
    st.iframe(build(left, right, left_label, right_label, height, pixelated, fit, key), height=height + 4)


def _swipe_html(left, right, left_label, right_label, height, pixelated, fit, key):
    """Two PIL images stacked, with a handle that reveals one or the other. Works offline."""
    render = "pixelated" if pixelated else "auto"
    bg = "#101C36" if fit == "cover" else "#FFFFFF"
    uri = png_uri if pixelated else (lambda im: jpeg_uri(np.asarray(im.convert("RGB"))))
    html = f"""
<style>
  body {{ margin:0; font-family: Montserrat, sans-serif; }}
  .w {{ position:relative; height:{height}px; overflow:hidden; background:{bg}; user-select:none; }}
  .w img {{ position:absolute; inset:0; width:100%; height:100%; object-fit:{fit}; image-rendering:{render}; }}
  #top {{ clip-path: inset(0 50% 0 0); }}
  .lab {{ position:absolute; top:10px; padding:.25rem .6rem; background:#101C36; color:#fff; font-size:12px; font-weight:600; letter-spacing:.04em; }}
  #a {{ left:10px; }} #b {{ right:10px; }}
  #bar {{ position:absolute; top:0; bottom:0; left:50%; width:3px; background:{GOLD}; pointer-events:none; }}
  #bar::after {{ content:''; position:absolute; top:50%; left:-14px; width:31px; height:31px; margin-top:-15px; background:{GOLD};
                border-radius:50%; box-shadow:0 1px 4px #0006; }}
  input {{ position:absolute; inset:0; width:100%; height:100%; opacity:0; cursor:ew-resize; margin:0; }}
</style>
<div class="w">
  <img src="{uri(right)}" alt="{escape(right_label)}">
  <img id="top" src="{uri(left)}" alt="{escape(left_label)}">
  <div class="lab" id="a">{escape(left_label)}</div><div class="lab" id="b">{escape(right_label)}</div>
  <div id="bar"></div>
  <input type="range" min="0" max="100" value="50" aria-label="Drag to compare {escape(left_label)} with {escape(right_label)}">
</div>
<script>
  const r = document.querySelector('input'), t = document.getElementById('top'), b = document.getElementById('bar');
  const set = v => {{ t.style.clipPath = 'inset(0 ' + (100 - v) + '% 0 0)'; b.style.left = v + '%'; }};
  r.addEventListener('input', () => set(r.value));
</script>"""
    return html


_swipe_cached = st.cache_data(show_spinner=False, max_entries=24, hash_funcs={Image.Image: lambda image: b""})(
    lambda *a: _swipe_html(*a))


def strip(items, small=False):
    """Plain large numbers with hairlines between. items: (number, unit, label_html)."""
    cells = "".join(f"<div><div class='n'>{n}<small>{u}</small></div><div class='l'>{label}</div></div>"
                    for n, u, label in items)
    st.html(f"<div class='figs{' sm' if small else ''}'>{cells}</div>")


def band(value, low, high, floor, ceiling, label):
    """A value marked on a bar with the accepted range shaded. Shows pass or fail by position."""
    span = ceiling - floor
    pos = lambda x: 100 * (min(max(x, floor), ceiling) - floor) / span
    st.html(f"<div class='band' role='img' aria-label='{escape(label)}'>"
            f"<div class='ok' style='left:{pos(low):.1f}%;width:{pos(high) - pos(low):.1f}%'></div>"
            f"<div class='at' style='left:{pos(value):.1f}%'></div>"
            f"<span class='lo' style='left:{pos(low):.1f}%'>{low:g}</span>"
            f"<span class='lo' style='left:{pos(high):.1f}%'>{high:g}</span></div>")


def chips(rows):
    """Scorecard as a ruled list. rows: (status, title, detail); title starts with the id."""
    kind = {"met": ("met", "Met"), "not met": ("notmet", "Not met"), "not measured": ("nm", "Not measured")}
    cells = ""
    for s_, t, d in rows:
        ident, _, name = t.partition(" ")
        cells += (f"<div><span class='id'>{escape(ident)}</span><span class='what'>{escape(name)}"
                  f"<small>{escape(d)}</small></span><span class='st {kind[s_][0]}'>{kind[s_][1]}</span></div>")
    st.html(f"<div class='rows'>{cells}</div>")


def readouts(items):
    st.html("<div class='read'>" + "".join(f"<div><b>{v}</b><span>{escape(k)}</span></div>"
                                           for k, v in items) + "</div>")


def escape(text):
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def table(headers, rows):
    """rows hold ready-made HTML: escape any text taken from files first."""
    head = "".join(f"<th>{h}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    st.markdown(
        f"<div class='scroll'><table class='plain'><thead><tr>{head}</tr></thead>"
        f"<tbody>{body}</tbody></table></div>",
        unsafe_allow_html=True,
    )


def swatch(name):
    return (f"<span class='key'><i style='background:{contracts.CLASS_COLOURS[name]}'></i>"
            f"{contracts.CLASS_LABELS[name]}</span>")


def class_key(names=tuple(contracts.CLASS_IDS)):
    st.markdown("<div class='key'>" + "".join(swatch(n) for n in names) + "</div>",
                unsafe_allow_html=True)


def note(text):
    st.markdown(f"<p class='note'>{text}</p>", unsafe_allow_html=True)


def rgb(colour):
    return [int(colour[i:i + 2], 16) for i in (1, 3, 5)]


def paint(classes):
    """Colour a class-number image. 0 (no data) is white."""
    lookup = np.full((len(contracts.CLASS_IDS) + 1, 3), 255, np.uint8)
    for name, value in contracts.CLASS_IDS.items():
        lookup[value] = rgb(contracts.CLASS_COLOURS[name])
    return Image.fromarray(lookup[np.asarray(classes)])


def enlarge(image, width=900):
    factor = max(round(width / image.width), 1)
    return image.resize((image.width * factor, image.height * factor), Image.Resampling.NEAREST)


def scale_bar(image, metres_per_pixel):
    """Draw a bar of a round length in the lower left corner."""
    image = image.convert("RGB")
    span = image.width * metres_per_pixel
    length = max([v for v in (10, 20, 50, 100, 200, 500, 1000, 2000) if v <= span / 4], default=10)
    pixels = length / metres_per_pixel
    draw = ImageDraw.Draw(image)
    size = max(image.width // 40, 12)
    font = ImageFont.load_default(size=size)
    text = f"{length / 1000:g} km" if length >= 1000 else f"{length} m"
    x, y = size, image.height - size
    draw.rectangle([x - size // 2, y - 2 * size, x + pixels + size // 2, y + size // 2], fill="white")
    draw.line([(x, y), (x + pixels, y)], fill=NAVY, width=max(size // 4, 2))
    draw.text((x, y - 1.7 * size), text, fill=NAVY, font=font)
    return image


def style_chart(chart):
    return (
        chart.configure(font="Source Sans Pro, Source Sans 3, sans-serif", background="#FFFFFF")
        .configure_view(strokeWidth=0)
        .configure_axis(
            domain=False, ticks=False, gridColor=RULE, labelColor=MUTED,
            titleColor=MUTED, labelFontSize=13, titleFontSize=13, titleFontWeight="normal",
            labelPadding=8,
        )
    )


def show_chart(chart):
    st.altair_chart(style_chart(chart), theme=None, width="stretch")


def dots(frame, column, title, colour):
    """Every reading as a dot. Nothing is smoothed or joined."""
    st.markdown(f"**{title}**")
    if frame[column].isna().all():
        st.write("Not measured.")
        return
    chart = (
        alt.Chart(frame.dropna(subset=[column]))
        .mark_circle(color=colour, size=14, opacity=0.9)
        .encode(
            x=alt.X("clock:T", title=None, axis=alt.Axis(format="%H:%M:%S", grid=False, labelOverlap=True)),
            y=alt.Y(f"{column}:Q", title=None, scale=alt.Scale(zero=False)),
            tooltip=[alt.Tooltip("clock:T", title="Time", format="%H:%M:%S"),
                     alt.Tooltip(f"{column}:Q", title=title, format=".2f")],
        )
        .properties(height=190)
    )
    show_chart(chart)


def paint_focus(classes, keep=None, mask=None):
    """Colour a class image and wash out everything that is not the focus.

    keep: class names to leave in colour. mask: a boolean array of pixels to leave in colour.
    With neither, the whole image keeps its colour.
    """
    classes = np.asarray(classes)
    image = np.asarray(paint(classes)).astype(float)
    focus = np.ones(classes.shape, bool)
    if keep:
        focus &= np.isin(classes, [contracts.CLASS_IDS[n] for n in keep])
    if mask is not None:
        focus &= mask
    washed = 0.15 * image + 0.85 * 255
    return Image.fromarray(np.where(focus[..., None], image, washed).astype(np.uint8))


def smooth(image, width):
    """Enlarge a photo-like picture smoothly."""
    factor = width / image.width
    return image.resize((round(image.width * factor), round(image.height * factor)), Image.Resampling.BICUBIC)


def cursor_chart(frame, x, y, title, colour, at, height=150, band=None):
    """A line with hover read-out and a rule at the scrubber position `at`."""
    base = alt.Chart(frame.dropna(subset=[y])).encode(x=alt.X(f"{x}:Q", title=None, axis=alt.Axis(grid=False)))
    line = base.mark_line(color=colour, strokeWidth=1.8, interpolate="linear").encode(
        y=alt.Y(f"{y}:Q", title=title, scale=alt.Scale(zero=False)))
    hover = alt.selection_point(fields=[x], nearest=True, on="pointerover", empty=False, clear="pointerout")
    dots = base.mark_circle(color=colour, size=36).encode(
        y=f"{y}:Q", opacity=alt.condition(hover, alt.value(1), alt.value(0)),
        tooltip=[alt.Tooltip(f"{x}:Q", title="Seconds", format=".1f"), alt.Tooltip(f"{y}:Q", title=title, format=".2f")]
    ).add_params(hover)
    layers = [line, dots]
    if band is not None:
        layers.insert(0, alt.Chart(pd.DataFrame({"a": [band[0]], "b": [band[1]]})).mark_rect(
            color="#E3F3EF", opacity=.9).encode(x="a:Q", x2="b:Q"))
    layers.append(alt.Chart(pd.DataFrame({"t": [at]})).mark_rule(color=GOLD, strokeWidth=2).encode(x="t:Q"))
    return alt.layer(*layers).properties(height=height)


def go(page, label):
    """Link to another page. Quietly absent when the page is not in the navigation."""
    try:
        st.page_link(page, label=label, icon=":material/arrow_forward:")
    except Exception:
        pass


def smooth_classes(classes, width):
    """Enlarge a class map with smooth outlines instead of square pixels.

    Each class is blurred up to the new size on its own and the strongest wins, so edges
    follow the shape rather than the pixel grid. Class areas are not changed in the data.
    """
    classes = np.asarray(classes)
    factor = max(round(width / classes.shape[1]), 1)
    size = (classes.shape[1] * factor, classes.shape[0] * factor)
    values = [v for v in np.unique(classes)]
    best, winner = None, None
    for v in values:
        layer = Image.fromarray(((classes == v) * 255).astype(np.uint8)).resize(size, Image.Resampling.BICUBIC)
        layer = np.asarray(layer).astype(np.int16)
        if best is None:
            best, winner = layer, np.full(layer.shape, v)
        else:
            better = layer > best
            best, winner = np.where(better, layer, best), np.where(better, v, winner)
    return winner


def soft_mask(mask, size):
    """A yes/no map enlarged to size (width, height) with a soft edge, as 0..1 floats."""
    image = Image.fromarray((np.asarray(mask) * 255).astype(np.uint8)).resize(size, Image.Resampling.BICUBIC)
    return np.clip((np.asarray(image).astype(float) - 64) / 128, 0, 1)


def dim(picture, strength=0.78):
    """Grey, darkened version of a picture: context that stays readable but steps back."""
    grey = np.asarray(picture.convert("L")).astype(float)
    grey = 40 + grey * 0.45
    return np.stack([grey] * 3, axis=-1) * strength + 255 * (1 - strength) * 0.35


def focus_picture(base, focus, accent=None):
    """Keep `focus` pixels (a 0..1 array the size of base) in full colour, dim the rest.

    accent: optional colour that tints the focus area so it stands out on a photo.
    """
    colour = np.asarray(base.convert("RGB")).astype(float)
    out = dim(base) * (1 - focus[..., None]) + colour * focus[..., None]
    if accent is not None:
        edge = focus * (1 - focus) * 4
        out = out * (1 - 0.9 * edge[..., None]) + np.array(rgb(accent)) * 0.9 * edge[..., None]
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8))


def area_lines(frame, names, height=380, labels=True):
    """Yearly area of each surface: clean lines, a soft band for the 95% range, a marker only under the pointer."""
    frame = frame.copy()
    frame["Surface"] = frame["class"].map(contracts.CLASS_LABELS)
    labels_ = [contracts.CLASS_LABELS[n] for n in names]
    colour = alt.Color("Surface:N", legend=None, scale=alt.Scale(
        domain=labels_, range=[contracts.CLASS_COLOURS[n] for n in names]))
    base = alt.Chart(frame).encode(
        x=alt.X("year:Q", title=None, axis=alt.Axis(format="d", grid=False, tickCount=8),
                scale=alt.Scale(zero=False, nice=False, padding=140 if labels else 10)), color=colour)
    hover = alt.selection_point(fields=["year"], nearest=True, on="pointerover", empty=False, clear="pointerout")
    layers = [
        base.mark_area(opacity=.14, interpolate="linear").encode(y=alt.Y("ci_low:Q", title="Hectares"), y2="ci_high:Q"),
        base.mark_line(strokeWidth=2.4, interpolate="linear").encode(y="area_ha:Q"),
        base.mark_rule(color="#98A3B8", strokeWidth=1).encode(
            x="year:Q", opacity=alt.condition(hover, alt.value(.8), alt.value(0))).transform_filter(hover),
        base.mark_circle(size=70, stroke="white", strokeWidth=1.5).encode(
            y="area_ha:Q", opacity=alt.condition(hover, alt.value(1), alt.value(0)),
            tooltip=[alt.Tooltip("year:Q", title="Year", format="d"), "Surface:N",
                     alt.Tooltip("area_ha:Q", title="Hectares", format=",.0f"),
                     alt.Tooltip("ci_low:Q", title="Low", format=",.0f"), alt.Tooltip("ci_high:Q", title="High", format=",.0f")]
        ).add_params(hover),
    ]
    if labels:
        last = frame[frame["year"] == frame["year"].max()]
        layers.append(alt.Chart(last).mark_text(align="left", dx=8, fontWeight="bold", fontSize=13).encode(
            x="year:Q", y="area_ha:Q", text="Surface:N", color=colour))
    return alt.layer(*layers).properties(height=height)
