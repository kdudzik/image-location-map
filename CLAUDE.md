# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A single-script tool that generates small transparent PNG "country outline" maps for a list of
photo/video locations — e.g. for overlaying on a slideshow or travel recap. Input is
`locations.csv`; output is a set of PNGs per row in `maps/`.

## Commands

Run the generator:

```bash
python3 add_maps.py
python3 add_maps.py --size 500 --dot-color "#ff0000"
```

No test suite, linter, or build step exists in this repo — verify changes by running the script
and inspecting the PNGs it writes to `maps/`.

### Dependencies

`geopandas`, `pandas`, `numpy`, `matplotlib`, `shapely` (installed via pip). geopandas here runs
on the `pyogrio` I/O engine, which bundles its own GDAL inside the wheel — **no system/Homebrew
GDAL is required**. Don't add one as a setup step.

## Architecture

Everything lives in `add_maps.py`, run top-to-bottom via `main()`:

1. **Natural Earth data** (`ensure_natural_earth`) — downloads and caches the 110m countries
   shapefile to `~/.cache/natural_earth/` on first run (tries two mirrors). Cached after that, so
   the script is offline-capable on subsequent runs.
2. **`locations.csv` schema**: `filename, lat, lon, city, country, source`. A row is skipped (not
   erroring) when `source == "unknown"`, lat/lon is missing/NaN, or `country` is empty.
3. **Country geometry resolution** (`find_country_geom`) — resolves each row's `country` string to
   a polygon via a fallback chain: exact name match → substring match → point-in-polygon → nearest
   country by distance. Results are cached per country name (`geom_cache`) so repeated rows (same
   country) don't re-resolve.
4. **Viewport framing** (`_viewport_limits`, `_mainland_polygon`) — frames the map on the
   country's mainland (largest polygon), expanding the square viewport to include the photo's own
   coordinates (handles cases like Galápagos/Rapa Nui, which are dots far from the mainland) and
   any other sub-polygon that partially overlaps that viewport (e.g. Tierra del Fuego clipping the
   bottom of Chile/Argentina), while excluding polygons that don't intersect it at all.
5. **Rendering** (`render_variant`) — draws one transparent PNG: country outline (no fill), a
   colored dot at the photo's lat/lon, and an optional city label auto-placed left/right of the
   dot based on estimated text width vs. remaining viewport space. Uses Agg backend, no interactive
   display.
6. **Output naming**: `{prefix}_{city_slug}_map_{light|dark}_label.png`, where `prefix` is the
   part of `filename` before the first underscore (falls back to the filename stem if there's no
   underscore). Light/dark variants only differ in stroke/label color (white vs. black) for use
   against dark/light backgrounds respectively.

`maps/` is generated output — check `git status` before assuming its contents are hand-edited.
