import altair as alt
import numpy as np
import pandas as pd
import streamlit as st

import data
import ui
from data import contracts

flight = data.get("flight.json")
frame = data.telemetry()
if flight is None or frame is None:
    ui.head("The drop", "Not produced yet.")
    st.stop()

photos = [p for p in (data.get("images.json") or []) if p["file"]]
drop = flight["flight_detected"] and flight["release_utc"]
ui.head("The drop", f"Run {flight['run_id']}" if drop else "No drop in this run: ground readings only.",
        "" if drop else ui.tag("not a flight", "No release or landing was detected.", "warn"))

frame = frame.copy()
frame["clock"] = pd.to_datetime(frame["time_utc"], utc=True, format="ISO8601")
t0 = pd.to_datetime(flight["release_utc"]) if drop else frame["clock"].iloc[0]
frame["t"] = (frame["clock"] - t0).dt.total_seconds()
t_end = (pd.to_datetime(flight["landing_utc"]) - t0).total_seconds() if drop else frame["t"].max()

SENSORS = {"height_m": ("Height, m", ui.HEIGHT_LINE), "pressure_hpa": ("Pressure, hPa", ui.PRESSURE_LINE),
           "temp_c": ("Temperature, °C", ui.TEMPERATURE_LINE), "rh_pct": ("Humidity, %", "#6A5ACD"),
           "rssi": ("Signal RSSI, dBm", "#8A6D1D")}
have = [k for k in SENSORS if k in frame and frame[k].notna().any()]
missing = [SENSORS[k][0] for k in SENSORS if k not in have]

with st.sidebar:
    st.markdown("### View")
    if drop:
        window = st.segmented_control("Time span", ["descent", "minute", "all"], default="descent",
                                      format_func={"descent": "Descent", "minute": "Around it", "all": "Whole run"}.get) or "descent"
    else:
        window = "all"
    chosen = st.pills("Readings", have, selection_mode="multi", default=have[:3],
                      format_func=lambda k: SENSORS[k][0].split(",")[0])
    if missing:
        st.caption("Not measured: " + ", ".join(m.split(",")[0] for m in missing))
    if drop:
        st.markdown("### Scrub")
        scrub_range = {"descent": (-3.0, t_end + 3), "minute": (-30.0, t_end + 30), "all": (float(frame["t"].min()), float(frame["t"].max()))}[window]
        at = st.slider("Seconds since release", scrub_range[0], scrub_range[1], 0.0, 0.5)
        only_kept = st.toggle("Hide rejected photos", value=False)
    else:
        at = None
        only_kept = False

lo, hi = (scrub_range if drop else (float(frame["t"].min()), float(frame["t"].max())))
shown = frame[(frame["t"] >= lo) & (frame["t"] <= hi)]
descent_band = (0.0, t_end) if drop else None

if drop:
    rate, height, delivery = flight["descent_rate_ms"], flight["release_height_m"], flight["packet_delivery"]
    # state at the scrubber: nearest reading
    near = shown.iloc[(shown["t"] - at).abs().argmin()]
    out = [("Height", "not measured" if pd.isna(near["height_m"]) else f"{near['height_m']:.0f} m"),
           ("Phase", str(near["phase"]).replace("_", " "))]
    out.append(("Descent rate", f"{rate['value']:.1f} m/s" if rate["value"] is not None else "not measured"))
    if "rssi" in have and not pd.isna(near["rssi"]):
        out.append(("Signal", f"{near['rssi']:.0f} dBm"))
    ui.readouts(out)

main, side = st.columns([8, 4], gap="large")
with main:
    if not chosen:
        st.write("Pick at least one reading.")
    for key in chosen or []:
        title, colour = SENSORS[key]
        if drop:
            ui_chart = ui.cursor_chart(shown, "t", key, title, colour, at, height=170 if len(chosen) > 2 else 230, band=descent_band)
            ui.show_chart(ui_chart)
        else:
            ui.dots(shown.rename(columns={"clock": "clock"}), key, title, colour)
    if drop and len(chosen or []):
        st.caption("Shaded: descent. Gold line: scrubber. Every reading is a point; lines only join them.")

with side:
    if not drop:
        st.write(f"{len(frame):,} readings over {frame['t'].max() / 60:.0f} min.")
    elif not photos:
        st.write("No photos in this run.")
    else:
        timed = [p for p in photos if p["time_utc"]]
        if only_kept:
            timed = [p for p in timed if p["kept"]]
        for p in timed:
            p["_t"] = (pd.to_datetime(p["time_utc"]) - t0).total_seconds()
        if not timed:
            st.html(ui.tag("no capture time", "These photos have no usable time, so they cannot be placed on the "
                           "descent or given a height. Shown in file order.", "warn"))
            number = st.slider("Photo", 1, len(photos), 1) if len(photos) > 1 else 1
            image = data.get(photos[number - 1]["file"])
            if image is not None:
                st.image(image, width="stretch")
        else:
            now = min(timed, key=lambda p: abs(p["_t"] - at))
            image = data.get(now["file"])
            if image is not None:
                st.image(image, width="stretch")
            klass = data.get(now["class_overlay"]) if now["class_overlay"] else None
            if klass is not None:
                view = st.segmented_control("Show", ["photo", "classes"], default="photo",
                                            format_func=str.capitalize, key="drop_view")
                if view == "classes":
                    keep = st.pills("Surfaces", list(contracts.CLASS_IDS), selection_mode="multi",
                                    default=list(contracts.CLASS_IDS), format_func=contracts.CLASS_LABELS.get, key="drop_keep")
                    st.image(ui.enlarge(ui.paint_focus(klass, keep=keep), 720), width="stretch")
                    ui.class_key()
            bits = []
            if now["height_m"] is not None:
                spread = now["height_uncertainty_m"]
                bits.append(f"{now['height_m']:.0f} m" + ("" if spread is None else f" ± {spread:.0f}"))
            bits.append(f"{now['_t']:+.1f} s")
            tags = "" if now["kept"] else ui.tag("rejected", now["reject_reason"] or "", "bad")
            st.html(f"<p class='note'>{' · '.join(bits)}{tags}</p>")
            # filmstrip: where every photo sits in time
            strip = pd.DataFrame({"t": [p["_t"] for p in timed], "kept": ["kept" if p["kept"] else "rejected" for p in timed]})
            tick = alt.Chart(strip).mark_tick(thickness=3, size=22).encode(
                x=alt.X("t:Q", scale=alt.Scale(domain=[lo, hi]), title="Photos in time"),
                color=alt.Color("kept:N", scale=alt.Scale(domain=["kept", "rejected"], range=[ui.HEIGHT_LINE, "#B0604A"]), legend=None))
            cursor = alt.Chart(pd.DataFrame({"t": [at]})).mark_rule(color=ui.GOLD, strokeWidth=2).encode(x="t:Q")
            ui.show_chart((tick + cursor).properties(height=50))

if drop:
    st.html("<h2>Descent rate</h2>")
    c1, c2 = st.columns([5, 7], gap="large")
    with c1:
        ui.strip([(f"{rate['value']:.2f}", "m/s", "measured" + ui.tag(f"± {rate['uncertainty']:.2f}",
                  f"Straight-line fit, {rate['n']} readings.", "good")),
                  (f"{t_end:.1f}", "s", "descent time" + ui.tag("± 1 packet", "Release and landing are found to within "
                  "about one packet, roughly a second.", "warn"))])
        ui.band(rate["value"], 5, 11, 0, 14, "Descent rate against the 5 to 11 m/s requirement")
        st.caption("Shaded: 5 to 11 m/s requirement (PDR). The parachute estimate in the MCR was 3.83 m/s: the two disagree.")
    with c2:
        ui.strip([("not measured" if height["value"] is None else f"{height['value']:.0f}", "" if height["value"] is None else "m",
                   "release height" + ui.tag("from pressure", "Pressure height above the landing point. Not yet checked against the tower's known height.", "warn")),
                  ("not measured" if delivery["value"] is None else f"{delivery['value']:.0%}", "", "packets received")])

mosaic = data.get("mosaic/summary.json")
if mosaic is not None and mosaic["status"] == "ok":
    with st.expander("Composite of the descent frames"):
        cols = st.columns(3, gap="medium")
        for column, name, caption in [(cols[0], "mosaic/composite_median.png", "Median of frames"),
                                      (cols[1], "mosaic/composite_lowest.png", "Lowest frame wins")]:
            picture = data.get(name)
            if picture is not None:
                column.image(picture, caption=caption, width="stretch")
        fused = data.get("mosaic/fused_classes.png")
        if fused is not None:
            cols[2].image(ui.enlarge(ui.paint(fused), 640), caption="Fused classes", width="stretch")
        ui.class_key()
        st.caption(f"{mosaic['frames_used']} frames aligned, {mosaic['frames_not_aligned']} not. Each frame was classified on its own "
                   f"and the classes voted together: colours were not averaged. " + " ".join(mosaic["limits"]))
if flight["notes"]:
    with st.expander("Notes on this flight"):
        for text in flight["notes"]:
            st.write(text)
