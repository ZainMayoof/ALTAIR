# Drop day runbook (for the person at the laptop)

All commands run in `postprocessing/`, with the environment active. Times in files are UTC
(Bahrain time minus 3 hours).

## The day before

- [ ] `python -m altair_post readiness`: no BLOCK line. Read every WARN line.
- [ ] `python -m altair_post pack` and copy the ZIP to a USB stick (offline backup of the explorer).
- [ ] Laptop clock set automatically. Laptop charged, charger packed.
- [ ] Copy `templates/flight_log.example.yaml` to a working copy and print `templates/transect.example.csv`
      columns on paper for the ground team.

## Before release

- [ ] Start a Mission Control session (Altair Mission Control on `main`, 115200 baud). Packets arriving.
- [ ] Camera powered and recording to microSD. With the camera running, photograph a phone screen
      showing UTC seconds. Note that photo's number later (for `camera_sync` in the flight log).
- [ ] At the tower top: phone GPS position of the release point (for `tower` in `config.yaml`).
- [ ] At the tower top, just before release: handheld temperature, humidity and pressure, with the
      UTC time (first entry of `references:` in the flight log, `location: launch`).
- [ ] Measure the release height on the day (not the 201 m roof height) and how it was measured.

## After landing

- [ ] Leave the CanSat still for at least 1 minute (ground reading), then stop the session.
- [ ] Export the session ZIP. Copy it to **two** places (laptop folder and USB stick).
- [ ] At the landing spot: handheld reading with UTC time (second `references:` entry, `location: landing`).
- [ ] If the CanSat is recovered: switch the camera off, then copy the latest `MISSION_###` folder from
      the microSD card (all `IMG_*.jpg` and `metadata.csv`). Keep the card as it is.

## Then

```bash
python -m altair_post add-run --run DROP-1 altair-<n>.zip flight_log.yaml MISSION_001/*.jpg MISSION_001/metadata.csv
python -m altair_post readiness --run DROP-1     # says which fallback level the run is
python -m altair_post explore                    # then open http://localhost:8765
```

No telemetry at all? `add-run --run DROP-1 flight_log.yaml transect.csv` still works.

## What to show at each level

| Level | We have | Show |
|---|---|---|
| A | telemetry and SD photos | everything: The drop with photos and heights, Evidence, Heat, Then and now |
| B | telemetry and radio thumbnails | The drop (height, descent rate, thumbnails with approximate heights), then the satellite story |
| C | telemetry with humidity, no images | The drop (height, descent rate, ground readings against the handheld reference), then the satellite story |
| D | telemetry, humidity empty | as C; say plainly the humidity sensor did not report |
| E | nothing from the CanSat | Then and now, Heat (with our ground stops), Evidence; scorecard says what was not measured and why |

The satellite results (Then and now, Heat, Evidence) do not depend on the drop. If the drop fails,
they carry the story. A failed criterion is a valid result: say what was not measured and why.
