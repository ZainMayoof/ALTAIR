# ALTAIR CanSat post-processing

This folder (`postprocessing/`) is self-contained. Run every command below from
here, where `config.yaml` is. The flight firmware is in `../Code/`.

Python pipeline for our CanSat drop data and the satellite land reclamation study.

## Two different dashboards

| | Altair Mission Control | This results dashboard |
|---|---|---|
| Where | `Altair_Mission_Control/` on the `mission-control` branch | `postprocessing/dashboard/` on `add-postprocessing` |
| When | during the flight | after the flight |
| Input | the ground-station USB port, live | files: the Mission Control ZIP, telemetry CSVs, SD log, photos |
| Job | show and record packets as they arrive, export the session | analyse the saved files and present the mission: descent, drop photos, reclamation, comparison, descent model |
| Analysis | none | all of it, done by this pipeline, never by the dashboard |

This pipeline does not take the radio signal live. Record the flight in Altair Mission Control,
export the session ZIP, and give that file to this pipeline (see Drop day).

## Setup (once)

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pytest
```

Keep this folder somewhere that is **not synced to iCloud** (on a Mac, not
Desktop or Documents if "Desktop & Documents" sync is on). Otherwise the system
removes files from the disk when space is low and every command stalls.

If Python says `No module named 'altair_post'` on a Mac, the system has marked
the environment's files as hidden. Fix with `chflags -R nohidden .venv`.

Run all commands from this folder, where `config.yaml` is.

## The two commands you need

```bash
python -m altair_post all --run <run_id>   # drop day: quick-look in minutes
python -m altair_post all                  # rebuild everything from data/raw
```

The first uses the satellite results already on disk and needs no hand labelling
or control points. The second also redoes the satellite work (the first time it
downloads from Microsoft Planetary Computer, later it uses the cache).

## Dashboard

```bash
pip install -r dashboard/requirements.txt
cd dashboard && streamlit run app.py -- --data ../outputs/dashboard
```

The dashboard does not read the radio or the run folders. It shows what the last
`export` or `all` wrote to `outputs/dashboard/`, so first run
`python -m altair_post all --run <run_id>` for the run you want to show, then
refresh the page. Without `--run`, the run shown is the last folder name in
alphabetical order.

See `dashboard/README.md`.

## Picking up the CanSat signal (optional, older route)

Altair Mission Control now does the live recording. The command below still works as a plain
serial logger if you have no Mission Control running, but the intended path is the ZIP export.

```bash
python -m altair_post record --run <run_id>     # Ctrl+C after landing
python -m altair_post all --run <run_id>
```

Every line is saved unchanged to `serial.txt`, with the UTC time the laptop
received it in front. The screen shows each packet and warns when a line cannot be
read or nothing arrives. Use a new run id each time, and check that the laptop
clock is set automatically.

The ground station (`Code/GROUND_STATION.ino`, 9600 baud) forwards each packet
unchanged, one line per packet. The diagnostic receiver (`Code/Tests/TEST_LoRaReceiver.ino`)
prints `Received: <packet> | RSSI: -69 dBm` instead. The reader accepts both and
keeps the RSSI when it is there. Only the diagnostic receiver reports RSSI, and
neither reports SNR.

The order of the values follows `printTelemetry()` in `Code/CANSAT.ino`. It is set
in `config.yaml` (`ingest.serial_fields`) and is **not yet checked** against a raw
line received from the flying board. It is not the column order of the Mission
Control export.

| Position | 1 | 2 | 3 | 4 to 6 | 7 to 9 | 10, 11 | 12 | 13 | 14 |
|---|---|---|---|---|---|---|---|---|---|
| Value | temperature | pressure | firmware altitude | rotation x, y, z | acceleration x, y, z | latitude, longitude | humidity | supply voltage | radio id (9; absent over USB) |

A line is accepted only if its pressure is between 300 and 1100 hPa, so that a
packet in another order shows as `UNREADABLE` instead of being mislabelled. This
check cannot catch every wrong order (for example acceleration swapped with rotation). Saved lines are never lost: fix the
configuration and run the analysis again.

If you use Mission Control instead, export `telemetry.csv` into the run folder.

### Testing the receiver

1. **Plug in.** Screw the antennas onto both LoRa boards before powering them:
   transmitting without an antenna can damage the radio. Plug the receiver into
   the laptop with a USB data cable (not a charge-only one). Power the CanSat from
   its own battery, not from the laptop, or the test proves nothing about the
   radio. Close the Arduino Serial Monitor and Mission Control: only one program
   can use the port.
2. **Check that the laptop sees the receiver.**

   ```bash
   python -m serial.tools.list_ports -v
   ```

   Look for an entry such as `/dev/cu.usbserial-...` or `/dev/cu.usbmodem...`. If
   there is none, try another cable or USB socket, then check the driver for the
   receiver's USB chip (often CH340 or CP2102).
3. **Record for one minute**, then press Ctrl+C.

   ```bash
   python -m altair_post record --run test-radio-1
   ```

   | Screen shows | Meaning | What to do |
   |---|---|---|
   | counting lines with C and hPa (dBm too with the diagnostic receiver) | reading works | go to step 4 |
   | start-up messages as `UNREADABLE` | normal: they are not data | wait for packets |
   | `nothing received` | no data | check CanSat power, antennas, same frequency on both boards, receiver sketch |
   | `UNREADABLE` and garbled symbols | wrong speed | try `--baud 115200` |
   | `UNREADABLE` and clean text | different line format or order, or no pressure reading | compare the line with the table above; check the BMP180; change `ingest.serial_fields` |
   | `nan %RH` | humidity sensor not answering | check the DHT11 |

4. **Prove that the data is from our CanSat.** Switch it off: the lines stop and a
   warning appears after about 5 s. Switch it on: they return. Hold a finger on the
   temperature sensor: the temperature rises. Pressure near sea level should be
   roughly 1000 to 1030 hPa. Copy one `Received:` line from `serial.txt` and check
   that the second value of the packet is pressure and that rotating the CanSat
   changes values 4 to 6.
5. **Rehearse range and a drop.** Put the receiver where it will be on drop day and
   take the CanSat a drop-like distance away. Record, leave it still for 60 s,
   carry it up two or more floors, wait, lower it quickly on a secured rope with
   nobody underneath, and leave it still for 60 s. Then:

   ```bash
   python -m altair_post all --run test-drop-1
   ```

   Look at `outputs/figures/test-drop-1/height.png`. If it was lowered more slowly
   than 2 m in 5 s, "no drop detected" is the correct result.

When it works, write the correct speed into `config.yaml`. Before the final
rebuild, move test run folders out of `data/raw/runs/`: `all` without `--run`
processes every run.

## Drop day

1. Record the flight in Altair Mission Control, then export the session ZIP. Either open the
   dashboard's **Add data** tab and drop the ZIP in, or make `data/raw/runs/<run_id>/` and unzip
   it there. Keep our own copy of the ZIP. (Hexstar's Mission Control deletes sessions after
   14 days; ours keeps them in its own database.)
2. Fill in `flight_log.yaml` (copy `templates/flight_log.example.yaml`).
3. Run `python -m altair_post all --run <run_id>`.
4. Look at `outputs/figures/<run_id>/` (`height.png`, `contact_sheet.png`) and
   `outputs/tables/<run_id>/scorecard.md`.

| File or folder | What it is |
|---|---|
| `telemetry.csv` | Altair Mission Control export (counter, onboard clock, RSSI, camera counts) or the Hexstar export. The format is detected from the header |
| `mission.json`, `events.json` | Altair Mission Control session record (launch pressure baseline) and operator markers |
| `raw_serial.log` | Altair Mission Control raw serial log, kept, not read |
| `session.json` | Hexstar session (kept off GitHub: personal details) |
| `sd_log.csv` | onboard log, preferred if present |
| `serial.txt` | raw serial or LoRa lines, as saved by `record` |
| `flight_log.yaml` | release height, times, camera, reference readings, clock sync |
| `images/`, `thumbnails/` | camera files, and previews received over radio (the Altair ZIP holds them as `thumbnails/<boot>_<image>.jpg`) |
| `images_manifest.csv` | optional: `file,capture_time_utc,time_source,time_uncertainty_s` |

What the Altair Mission Control export adds: a packet counter, so packet delivery (success
criterion S5) is measured exactly instead of estimated; an onboard clock (`flight_ms`), used for
spacing between packets when the board did not reset; RSSI and SNR; and the camera's saved and
failed image counts. A board reset is not counted as packet loss. `time_utc` in that file is the
laptop's arrival time, not the sensor time. The launch pressure baseline and operator markers it
records are shown in the flight summary for comparison only; detection still uses the pressure
and acceleration data.

Only one telemetry file is required. Anything missing is reported as
`not measured`. Files in `data/raw/` are never changed.

### Image times
A time is taken from, in order: the onboard log image counter; the file name
(`20261210T081530.250Z.jpg`, UTC); the manifest; a clock sync photo
(`camera_sync: {utc, camera_ms, uncertainty_s}` in the flight log, with file names
like `IMG_ms81234.jpg`). Without one, the image has no height. Nothing is guessed.

## All stages

| Command | What it does |
|---|---|
| `ingest`, `qc` | tidy table, quality flags, timeline plot |
| `flight` | phases, release, landing, height, descent rate, IMU |
| `environment`, `link` | sensor baselines, NASA POWER context, packets, thumbnails |
| `images` | capture time, height, blur and exposure screening, contact sheet |
| `surfaces`, `scales` | image classes, CanSat against satellite |
| `twin-descent` | descent model of the fall: predicted speed and time, fit to a real drop |
| `satellite` | download and screen satellite scenes |
| `index-check`, `coast-check` | index and water-mask check, sometimes-water and tide checks |
| `mosaic` | composite of the descent frames |
| `classify`, `change` | land classes, epochs, change, shorelines, control areas |
| `scorecard`, `export`, `all` | success criteria and `outputs/dashboard/` |

Stages that work on a run need `--run <run_id>`.

## Pre-labelling from the satellite map (`label --prefill`)

```
python -m altair_post label --run <run id> --file <photo> --prefill
```

Only for photos with control points. Each patch the satellite map covers shows a pale tint of the
majority Sentinel-2 class under it. A tint is only a suggestion: nothing is saved until you point
at the patch and press `c` (accept) or a class key (your own choice). Unconfirmed suggestions are
never written. The labels file has a `label_source` column (`human` or `prefill_confirmed`; older
rows count as `human`). When any prefilled label trained the model, every agreement figure says
"CanSat labels partly seeded from the satellite map: agreement may be inflated", and if enough images
have hand labels, `comparison.json` also reports agreement from a model trained on hand labels only.

## Coast and tide checks (`coast-check`)

```
python -m altair_post coast-check
```

Run after `change`. Writes `coast_check.md`, `coast_sometimes_water.csv` and a hatched map, and
`coast_yearly_spread.csv` and figure (min, median, max of per-scene water fraction in each year).
Sometimes-water (water in 0.2 to 0.8 of scenes, set in `config.yaml`) is a warning layer: it is
not a class and not in the change matrix. If you put a tide table in `data/raw/tide/` (CSV with
`time_utc`, `height_m`, `station`), each Landsat scene gets the nearest tide reading within 30
minutes and water fraction is plotted against tide height. Without one the report says
`not measured`. Nothing is downloaded.

## Adding a drop's files through the dashboard

Instead of reading the transmitter directly, the dashboard takes the files after the drop. Open
the **Add data** tab and drop in:

- the Mission Control telemetry CSV, or the onboard SD log, or raw serial lines (one is enough;
  the SD log is preferred when several are given);
- optionally the Mission Control `session.json`, the flight log (`flight_log.yaml`), an images
  manifest and the camera images.

Each file is checked first and described in plain words (rows, time span, or what is wrong with
it). **Save and analyse** then writes a new run folder in `data/raw/runs/<run name>/` and runs the
same stages as `python -m altair_post all --run <run name>`, which rebuilds the results shown on
the other pages. A run name that already exists is refused, so an earlier run is never overwritten,
and a file name can never write outside its run folder. The dashboard saves and analyses on the
computer it runs on; nothing is sent elsewhere. Only the most recent run is shown on the other
pages. The live recorder (`record`) still works if you want it, but it is not needed.

## To consider later

- **NDWI as a water index, side by side with MNDWI.** The 2026 index check found that MNDWI
  misses about 247 ha that NDWI calls water, almost all of it WorldCover water (likely shallow
  or turbid water over the tidal flats). Rebuilding the change analysis with NDWI masks would
  show whether the "water became built or bare land" conclusion depends on the index. This
  changes the change results, so it needs the team's agreement first.

## Index check (`index-check`)

```bash
python -m altair_post index-check
```

Writes `outputs/tables/satellite/index_check.md`: every index on our planning form with its
formula, bands and use; the two identities (moisture index is minus NDBI, Sentinel-2 NDSI is
MNDWI); and NDWI against MNDWI water for the recent Sentinel-2 year, by the same per-scene
Otsu method, with what WorldCover calls the pixels where they disagree. NDWI and VARI are
computed for this report only and are not classifier features, so the change results do not move.

## Composite of the descent frames (`mosaic`)

```bash
python -m altair_post mosaic --run <run_id>
```

The camera takes about 2 frames per second, and neighbouring frames overlap. The stage
aligns each kept frame onto the plane of one reference frame (the lowest frame when heights
are known) using matched feature points and a homography, then writes:

- a **median composite** and a **lowest frame wins** composite, for looking at;
- a **fused class map**: every frame is classified on its own first (shade, water, built-up,
  and so on), and the classes are voted together, with lower frames weighted more.

It never averages colours before classifying, because the average of two surfaces looks like
a surface that is not there. Frames that cannot be matched are left out and listed with the
reason; with fewer than `mosaic.min_frames` aligned frames it skips. Alignment assumes flat
ground, so tall buildings ghost, and the plane is relative to the reference frame, not
georeferenced: tying it to the ground needs control points.

## Descent and landing models

The idea is a calibrated scenario model of our drop and of the coast, matched to
real measurements. It is **not** a live simulation, and it never claims that
reclamation caused heating. Settings are in the `twin:` block of `config.yaml`.

### Descent twin (`twin-descent`)

```bash
python -m altair_post twin-descent                 # prediction table, no flight needed
python -m altair_post twin-descent --run <run_id>  # also fits the measured drop
```

It models a fall from rest under quadratic drag with the canopy open at release,
in still air. Mass, canopy size and drag coefficient are **not measured yet**, so
with those left `null` it shows a table for the masses seen in team documents,
combined with drag areas also quoted in team documents. These are examples, not
predictions. Release height is `null` too, so the table uses 50, 100, 150 and 200 m,
labelled as examples.

With a detected drop it fits the release height and the terminal speed (two
parameters only, because a drop gives 10 to 30 height readings), reports the
uncertainty and how much moving the release time by one packet changes it, and
lists the drag area each candidate mass would need. A Cd is quoted only when the
mass, canopy area, `area_reference` (projected or flat) and `drag_coefficient` are
set. The measured descent rate is also compared with each candidate prediction and
flagged above `twin.descent.residual_flag_ms`.

Outputs: `outputs/tables/<run_id or twin>/twin_descent*.csv`, `twin_descent.md`
(with the limits) and `outputs/figures/.../twin_descent_*.png`.

**To fill in** (the stage prints which are still `null`): `twin.descent.mass_kg`
(measured with the parachute fitted), the canopy diameter or area, `area_reference`,
`drag_coefficient`, `release_height_m`, and `camera.hfov_deg` plus
`twin.descent.image_width_px` for the ground footprint.

### Landing twin (`twin-landing`)

```bash
python -m altair_post twin-landing                 # example heights, or release_height_m if set
python -m altair_post twin-landing --run <run_id>  # also uses the fitted fall speed of a drop
```

A Monte Carlo of wind drift during the fall. Wind comes from the NASA POWER hourly
files in `data/raw/power/` (WS10M and WD10M, UTC, Decembers of `twin.landing.years`,
local daytime window). Wind direction is "from", so the drift goes the other way. Each
of the 5000 samples draws one real hour, a power-law shear exponent and a lognormal
gust factor, with a fixed seed. Outputs are the 95th percentile drift, the 95% landing
ellipse and, once `release_height_m` is set, the share landing within 100, 200 and 300 m
of the tower. With the height unset it gives example-height drift only.

It reads the typical December wind at 10 m of a 0.5 x 0.625 degree grid cell, not the wind
on drop day, and it holds the wind direction constant with height. The shear exponent
range is an assumption; the stage prints the exponent the 10 m and 50 m POWER winds imply
so the two can be compared. The tower latitude and longitude are the study-area centre and
are not confirmed on site.

The old MCR estimate of 3.83 m/s now sits in `twin.descent.reference_speeds` beside
the CDR target of 5 to 7.37 m/s; the two documents disagree and both are reported.

## Commands on macOS and on Windows

Both systems run the same Python commands. Only the environment and the paths differ.

| Task | macOS | Windows (PowerShell) |
|---|---|---|
| Make the environment | `python3 -m venv .venv` | `py -m venv .venv` |
| Activate it | `source .venv/bin/activate` | `.venv\Scripts\Activate.ps1` |
| Install | `pip install -r requirements.txt` | `pip install -r requirements.txt` |
| Run the tests | `pytest` | `pytest` |
| Drop day quick-look | `python -m altair_post all --run <id>` | `python -m altair_post all --run <id>` |
| Dashboard | `cd dashboard && streamlit run app.py` | `cd dashboard; streamlit run app.py` |
| Record from the receiver | `python -m altair_post record --run <id>` (port like `/dev/cu.usbserial-...`) | same command (port like `COM3`) |
| Label photo patches | `python -m altair_post label --run <id> --file <name>` | same command |
| Labelling window | native macOS window, plain letter keys | Tk window, plain letter keys |

Put the project in a folder that is not synced to iCloud on a Mac, and not inside a OneDrive folder
on Windows.

## Things people have to do

| Task | How |
|---|---|
| Reject bad satellite scenes | look through `outputs/figures/satellite/quicklooks/`, add `scene_id,use,note` to `data/labels/scene_review.csv`, rerun `satellite` and `change` |
| Approve epochs | set `analysis.before_epoch`, `after_epoch` and `epochs_approved: true` in `config.yaml` |
| Choose a control area | look at `outputs/figures/satellite/control_*.png`, set `control_aoi` |
| Label validation points | open `outputs/figures/satellite/labelling/`, fill the `label` column of `data/labels/points_*.csv` with `water`, `built-up`, `bare/reclaimed`, `vegetation` or `unsure`, rerun `change` |
| Calibrate the lens | `python -m altair_post lens --images <folder of checkerboard photos>` |
| Set the blur threshold | `python -m altair_post blur-threshold --sharp <folder> --blurred <folder>` |
| Georeference a photo | `python -m altair_post gcp --run <id> --file <name>` |
| Label photo patches | `python -m altair_post label --run <id> --file <name>` |
| NASA POWER context | export hourly CSVs into `data/raw/power/` |

## Outputs

| Path | Content |
|---|---|
| `data/processed/<run_id>/` | `telemetry_clean.csv`, `image_index.csv` |
| `outputs/tables/`, `outputs/figures/` | results per run, and `satellite/` |
| `outputs/maps/` | class maps, shorelines, georeferenced photos |
| `outputs/dashboard/` | everything a dashboard reads (format in `src/altair_post/contracts.py`) |

Each output has a `.meta.json` file (the dashboard folder has `manifest.json`)
listing inputs, parameters and code version.

## What the results can and cannot say

- No thermal camera will be flown, so success criterion S3 is always `not measured`.
  Landsat surface temperature in the satellite study is unrelated to the camera.
- Satellites answer what changed. The CanSat shows present-day detail only.
- Without hand labels, classification accuracy is not measured. Agreement with
  ESA WorldCover is not accuracy.
- Telling built-up from bare ground apart is much less reliable than telling
  land from water.
- There is no usable satellite data in August to October for 2004 to 2008 and 2010.
- Tide height at each scene is not measured.
- Georeferencing assumes flat ground.

Synthetic data exists only in `tests/` and is never used for results.
