# Labelling the validation points

These labels are how we measure the accuracy of the satellite land maps. Without them every
accuracy figure is "not measured". You are the reference, so label what you see, not what you
think the map says. Do not open the class maps while labelling.

## What to do

1. Run `python -m altair_post change` once (it makes the pictures and links).
2. Open `outputs/figures/satellite/labelling/labelling_2022_2026.html` (after epoch) or
   `labelling_1997_2001.html` (before epoch) in a browser. It works offline, except the map links.
3. Open `data/labels/points_2022_2026.csv` (or `points_1997_2001.csv`) in a spreadsheet.
4. For each point id, look at the pixel in the pink box and type one of these words in the
   `label` column: `water`, `built-up`, `bare/reclaimed`, `vegetation`, `unsure`.
   Put your name in `labeller`. Use `note` for anything odd ("tidal flat", "construction site").
5. Save the file as CSV with the same name. Do not add, remove or reorder rows or columns.
6. Run `python -m altair_post change` again. Accuracy and corrected areas appear in
   `outputs/tables/satellite/accuracy.csv`, `area_adjusted.csv` and `change_summary.md`.

Split the work: for example points P001 to P050 for one person, P051 to P100 for the next. 250
points per epoch at about 30 seconds each is about two hours per epoch.

## Which picture to trust

- **After epoch (2022 to 2026):** a Landsat 30 m picture (what the map used), a Sentinel-2 10 m
  picture (sharper, same years) and a Google Maps satellite link (sharpest, but recent: check it
  shows the same thing as the epoch pictures; if a building was built after 2026 or the coast
  moved, trust the epoch pictures).
- **Before epoch (1997 to 2001):** only Landsat 30 m. For a sharper view, open Google Earth Pro,
  fly to the coordinates and open Historical Imagery (the clock icon). Use an image from 1997 to
  2001 only if one exists; most places will not have one that old. Do not use a modern image for
  the before epoch.

The pink box is one 30 m Landsat pixel. Label what covers **most** of that box.

## The classes

| Label | What it is | Watch out for |
|---|---|---|
| `water` | sea, lagoons, channels, pools of water larger than the box | shallow water over sand is still water if the box is under water in most pictures; dark wet sand is not water |
| `built-up` | roofs, roads, car parks, paved squares, harbour quays | a construction site with no buildings yet is `bare/reclaimed` |
| `bare/reclaimed` | sand, fill, cleared land, construction sites, dry tidal flats, unpaved ground | a bright flat roof is `built-up`, not sand |
| `vegetation` | parks, lawns, gardens, palms, mangroves, farms | green or dark patches in the sea or on wet tidal flats (algae, seagrass) are **not** vegetation: label them `water` if under water, `bare/reclaimed` if exposed flat, or `unsure` |
| `unsure` | you cannot decide, or the box is split between classes | use it honestly; it is better than a guess |

## Tidal flats and shallow water

Bahrain Bay has wide shallow flats. The same place can be water at high tide and wet sand at low
tide. Label what the epoch pictures show (they are medians of many dates). If the pictures show a
greyish or greenish smear at the shore and you cannot tell water from wet sand, write `unsure` and
`tidal` in the note. The pipeline reports how many points were `unsure`.
