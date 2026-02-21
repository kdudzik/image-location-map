#!/usr/bin/env python3
"""
add_maps.py — Generate mini country-outline maps for each row in locations.csv.

Outputs 4 transparent PNGs per location into maps/:
  {prefix}_{city}_map_light.png
  {prefix}_{city}_map_dark.png
  {prefix}_{city}_map_light_label.png
  {prefix}_{city}_map_dark_label.png
"""

import argparse
import os
import sys
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import geopandas as gpd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.font_manager as fm
from shapely.geometry import Point, box as shapely_box

# ---------------------------------------------------------------------------
# Natural Earth 110m download
# ---------------------------------------------------------------------------

NE_URLS = [
    "https://naturalearth.s3.amazonaws.com/110m_cultural/ne_110m_admin_0_countries.zip",
    "https://naciscdn.org/naturalearth/110m/cultural/ne_110m_admin_0_countries.zip",
]
NE_CACHE_DIR = Path.home() / ".cache" / "natural_earth"
NE_SHP_PATH = NE_CACHE_DIR / "ne_110m_admin_0_countries.shp"


def ensure_natural_earth() -> Path:
    """Download and cache Natural Earth 110m countries shapefile if needed."""
    if NE_SHP_PATH.exists():
        return NE_SHP_PATH

    NE_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    zip_path = NE_CACHE_DIR / "ne_110m_admin_0_countries.zip"

    import urllib.request

    downloaded = False
    for url in NE_URLS:
        try:
            print(f"Downloading Natural Earth shapefile from {url} …")
            urllib.request.urlretrieve(url, zip_path)
            downloaded = True
            break
        except Exception as exc:
            print(f"  Failed ({exc}), trying next mirror…")

    if not downloaded:
        print("ERROR: Could not download Natural Earth shapefile. Check your internet connection.")
        sys.exit(1)

    print(f"Extracting to {NE_CACHE_DIR} …")
    with zipfile.ZipFile(zip_path, "r") as z:
        z.extractall(NE_CACHE_DIR)
    zip_path.unlink(missing_ok=True)

    if not NE_SHP_PATH.exists():
        print("ERROR: Shapefile not found after extraction.")
        sys.exit(1)

    print("Shapefile ready.")
    return NE_SHP_PATH


# ---------------------------------------------------------------------------
# Font helpers
# ---------------------------------------------------------------------------

def _find_font(*families: str) -> fm.FontProperties:
    """Return FontProperties for the first available family, else sans-serif."""
    all_fonts = {Path(f).stem.lower(): f for f in fm.findSystemFonts()}
    for family in families:
        key = family.lower()
        # exact stem match
        if key in all_fonts:
            return fm.FontProperties(fname=all_fonts[key])
        # partial match
        for stem, path in all_fonts.items():
            if key in stem:
                return fm.FontProperties(fname=path)
    return fm.FontProperties(family="sans-serif")


FONT_PROP = _find_font("Helvetica", "Arial")


# ---------------------------------------------------------------------------
# Country lookup
# ---------------------------------------------------------------------------

def find_country_geom(world: gpd.GeoDataFrame, country_name: str, lat: float, lon: float):
    """
    Return the (dissolved) geometry for the given country.
    Falls back to point-in-polygon, then nearest country.
    """
    name_cols = [c for c in ["NAME", "ADMIN", "SOVEREIGNT", "NAME_LONG"] if c in world.columns]

    # 1. Exact case-insensitive match
    for col in name_cols:
        mask = world[col].str.lower() == country_name.lower()
        hit = world[mask]
        if not hit.empty:
            return hit.geometry.unary_union

    # 2. Partial match
    for col in name_cols:
        mask = world[col].str.lower().str.contains(country_name.lower(), na=False)
        hit = world[mask]
        if not hit.empty:
            return hit.geometry.unary_union

    # 3. Point-in-polygon
    pt = Point(lon, lat)
    hit = world[world.geometry.contains(pt)]
    if not hit.empty:
        return hit.geometry.unary_union

    # 4. Nearest country (handles ocean/border cases)
    print(f"    ⚠  '{country_name}' not found by name — using nearest country for ({lat}, {lon})")
    world_copy = world.copy()
    world_copy = world_copy[world_copy.geometry.notna()]
    dists = world_copy.geometry.distance(pt)
    nearest_idx = dists.idxmin()
    nearest_name = world_copy.loc[nearest_idx, name_cols[0]] if name_cols else "unknown"
    print(f"    → nearest: {nearest_name}")
    return world_copy.loc[nearest_idx, "geometry"]


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

def _square_limits(bounds, padding_frac: float = 0.08):
    """Return (xmin, xmax, ymin, ymax) square limits with padding."""
    minx, miny, maxx, maxy = bounds
    cx, cy = (minx + maxx) / 2, (miny + maxy) / 2
    half = max(maxx - minx, maxy - miny) / 2
    half *= (1 + padding_frac)
    return cx - half, cx + half, cy - half, cy + half


def _mainland_polygon(geom):
    """Return the largest sub-polygon by area (i.e. the mainland)."""
    if geom.geom_type == "Polygon":
        return geom
    return max(geom.geoms, key=lambda p: p.area)


def _viewport_limits(geom, lon: float, lat: float, padding_frac: float = 0.08):
    """
    Compute square viewport limits.

    Strategy:
    1. Start from the mainland (largest polygon) bounds.
    2. Expand to include the photo's coordinates (handles Galapagos, Rapa Nui
       as a dot outside the mainland).
    3. Build the padded square viewport, then check every non-mainland polygon:
       if it *partially* intersects that viewport, expand the bounds to fully
       include it.  This ensures TdF (which clips the bottom of Chile/Argentina)
       is never cut off, while Galapagos/Rapa Nui (completely outside) are not
       pulled in.
    """
    mainland = _mainland_polygon(geom)
    minx, miny, maxx, maxy = mainland.bounds

    # Expand to include the photo point
    minx = min(minx, lon)
    maxx = max(maxx, lon)
    miny = min(miny, lat)
    maxy = max(maxy, lat)

    if geom.geom_type != "Polygon":
        # Build the candidate viewport and check for partially-visible polygons
        xmin, xmax, ymin, ymax = _square_limits((minx, miny, maxx, maxy), padding_frac)
        vbox = shapely_box(xmin, ymin, xmax, ymax)
        for poly in geom.geoms:
            if poly.equals(mainland):
                continue
            if poly.intersects(vbox):
                # Polygon is at least partially inside — pull in its full extent
                px1, py1, px2, py2 = poly.bounds
                minx = min(minx, px1)
                maxx = max(maxx, px2)
                miny = min(miny, py1)
                maxy = max(maxy, py2)

    return _square_limits((minx, miny, maxx, maxy), padding_frac)


def render_variant(
    geom,
    lat: float,
    lon: float,
    city: str,
    size: int,
    dot_color: str,
    stroke_color: str,
    label_color: str,
    show_label: bool,
    out_path: Path,
):
    """Render one transparent PNG map variant."""
    dpi = 100
    fig_px = size
    fig_in = fig_px / dpi

    fig, ax = plt.subplots(figsize=(fig_in, fig_in), dpi=dpi)
    fig.patch.set_alpha(0.0)
    ax.set_facecolor((0, 0, 0, 0))

    # Draw country outline — no fill, thin stroke
    gpd.GeoDataFrame(geometry=[geom]).plot(
        ax=ax,
        facecolor="none",
        edgecolor=stroke_color,
        linewidth=1.5,
    )

    xmin, xmax, ymin, ymax = _viewport_limits(geom, lon, lat)

    # Red dot
    dot_size = max(4, size / 50)
    ax.plot(lon, lat, "o", color=dot_color, markersize=dot_size,
            markeredgewidth=0, zorder=10)

    # Optional city label
    if show_label:
        span = xmax - xmin          # data units across the viewport
        offset_x = span * 0.04
        font_size = max(7, size / 27)

        # Estimate label width in data units.
        # font_size is in points; each character is ~0.6× font_size wide.
        # With equal aspect the viewport spans `span` data units over `size` pixels,
        # and dpi=100 → 72/100 pts per pixel, so:
        #   data_units_per_point = span / (size * 0.72)
        char_width_pts = font_size * 0.6
        text_width_data = char_width_pts * len(city) * span / (size * 0.72)

        # Place to the right if it fits, otherwise flip to the left
        if lon + offset_x + text_width_data <= xmax:
            label_x = lon + offset_x
            ha = "left"
        else:
            label_x = lon - offset_x
            ha = "right"

        # Background box: invert the label color
        bg_color = "black" if label_color == "white" else "white"

        ax.text(
            label_x, lat,
            city,
            color=label_color,
            fontproperties=FONT_PROP,
            fontsize=font_size,
            va="center",
            ha=ha,
            zorder=11,
            bbox=dict(
                facecolor=bg_color,
                edgecolor="none",
                boxstyle="round,pad=0.2",
                alpha=0.85,
            ),
        )

    ax.set_xlim(xmin, xmax)
    ax.set_ylim(ymin, ymax)
    ax.set_aspect("equal", adjustable="box")
    ax.axis("off")

    # Remove all figure margins so the content fills the canvas
    fig.subplots_adjust(left=0, right=1, top=1, bottom=0)

    fig.savefig(out_path, dpi=dpi, transparent=True, bbox_inches=None)
    plt.close(fig)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Generate mini country-outline PNG maps from locations.csv"
    )
    parser.add_argument(
        "--size", type=int, default=300,
        help="Output image size in pixels (default: 300)"
    )
    parser.add_argument(
        "--dot-color", type=str, default="red",
        help="Dot color — any matplotlib color string (default: red)"
    )
    args = parser.parse_args()

    size = args.size
    dot_color = args.dot_color

    # Prepare output directory
    maps_dir = Path("maps")
    maps_dir.mkdir(exist_ok=True)

    # Load Natural Earth shapefile
    shp_path = ensure_natural_earth()
    print("Loading shapefile…")
    world = gpd.read_file(shp_path).to_crs("EPSG:4326")
    print(f"  {len(world)} country polygons loaded.\n")

    # Load CSV
    csv_path = Path("locations.csv")
    if not csv_path.exists():
        print("ERROR: locations.csv not found in current directory.")
        sys.exit(1)

    df = pd.read_csv(csv_path)
    print(f"Loaded {len(df)} rows from locations.csv\n")

    # Per-country geometry cache
    geom_cache: dict = {}

    skipped = 0
    rendered = 0
    total = len(df)

    for idx, row in df.iterrows():
        filename = str(row.get("filename", "")).strip()
        source   = str(row.get("source", "")).strip().lower()
        city     = str(row.get("city", "")).strip()
        country  = str(row.get("country", "")).strip()
        lat_raw  = row.get("lat", "")
        lon_raw  = row.get("lon", "")

        row_label = filename or f"row {idx}"

        # Skip if source is explicitly unknown
        if source == "unknown":
            print(f"[{idx+1}/{total}] SKIP {row_label}: source=unknown")
            skipped += 1
            continue

        # Skip if lat/lon missing
        try:
            lat = float(lat_raw)
            lon = float(lon_raw)
        except (TypeError, ValueError):
            print(f"[{idx+1}/{total}] SKIP {row_label}: missing or invalid lat/lon")
            skipped += 1
            continue

        if pd.isna(lat) or pd.isna(lon):
            print(f"[{idx+1}/{total}] SKIP {row_label}: lat/lon is NaN")
            skipped += 1
            continue

        # Extract numeric prefix (everything before first underscore)
        prefix = filename.split("_")[0] if "_" in filename else Path(filename).stem

        # City slug for filenames
        city_slug = city.lower().replace(" ", "_")

        # Resolve country geometry (cached per country name)
        cache_key = country.lower()
        if cache_key not in geom_cache:
            if not country:
                print(f"[{idx+1}/{total}] SKIP {row_label}: empty country field")
                skipped += 1
                continue
            geom = find_country_geom(world, country, lat, lon)
            if geom is None:
                print(f"[{idx+1}/{total}] SKIP {row_label}: no geometry found for '{country}'")
                skipped += 1
                continue
            geom_cache[cache_key] = geom
        else:
            geom = geom_cache[cache_key]

        print(f"[{idx+1}/{total}] {filename}  →  {city}, {country}")

        variants = [
            (f"{prefix}_{city_slug}_map_light_label", "white", "white"),
            (f"{prefix}_{city_slug}_map_dark_label",  "black", "black"),
        ]

        for stem, stroke, lcolor in variants:
            out_path = maps_dir / f"{stem}.png"
            render_variant(
                geom=geom,
                lat=lat,
                lon=lon,
                city=city,
                size=size,
                dot_color=dot_color,
                stroke_color=stroke,
                label_color=lcolor,
                show_label=True,
                out_path=out_path,
            )
            print(f"    ✓ {out_path}")

        rendered += 1

    print(f"\n{'='*60}")
    print(f"Done.  Rendered: {rendered}  |  Skipped: {skipped}  |  Total: {total}")
    print(f"Maps saved to: {maps_dir.resolve()}/")


if __name__ == "__main__":
    main()
