#!/usr/bin/env python3
"""
sensor_map.py

Generate a shareable Google-maps-like HTML map (Leaflet + OSM) from an Excel file
containing sensor locations (Latitude/Longitude) plus hover info (Serial, Battery, EOL).

Features:
- Red markers for Battery < threshold (default 2.6V)
- Hover tooltip with Serial / Battery / EOL
- Marker clustering
- Optional CSV export with "pickup_worth_it" advice

Usage:
  python sensor_map.py --input "input/Sensorbestand.xlsx" --output-dir output
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pandas as pd


# ------------------------
# Configuration / Defaults
# ------------------------

DEFAULT_THRESHOLD_V = 2.6
DEFAULT_OUT_HTML = "sensor_map_nl.html"
DEFAULT_OUT_CSV = "sensor_pickup_advice.csv"


# ------------------------
# Logging
# ------------------------

logger = logging.getLogger("sensor_map")


def setup_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


# ------------------------
# Data model
# ------------------------

@dataclass(frozen=True)
class Marker:
    serial: str
    lat: float
    lon: float
    battery: Optional[float]
    eol: str
    low: bool


# ------------------------
# Helpers
# ------------------------

def _normalize_colname(s: str) -> str:
    """Normalize column names for matching (case/space/underscore-insensitive)."""
    return "".join(ch for ch in s.strip().lower().replace("_", " ") if ch.isalnum())


def resolve_columns(df: pd.DataFrame, mapping: Dict[str, str]) -> Dict[str, str]:
    """
    Resolve required logical columns -> actual dataframe columns.
    mapping keys: serial, latitude, longitude, battery, eol
    mapping values can be exact column names OR empty string to auto-detect.
    """
    normalized = {_normalize_colname(c): c for c in df.columns}

    def find_by_candidates(candidates: List[str]) -> Optional[str]:
        for cand in candidates:
            key = _normalize_colname(cand)
            if key in normalized:
                return normalized[key]
        return None

    # Auto-detect candidates
    candidates = {
        "serial": ["serial", "serialnumber", "sensorserial", "sensornummer", "id"],
        "latitude": ["latitude", "lat"],
        "longitude": ["longitude", "lon", "lng", "long"],
        "battery": ["battery", "batterij", "batteryv", "batteryvoltage", "voltage"],
        "eol": ["eol", "endoflife", "end of life", "eindlevensduur"],
    }

    resolved: Dict[str, str] = {}
    for logical in ["serial", "latitude", "longitude", "battery", "eol"]:
        user_col = (mapping.get(logical) or "").strip()
        if user_col:
            if user_col not in df.columns:
                raise ValueError(f"Column '{user_col}' not found in Excel. Available: {list(df.columns)}")
            resolved[logical] = user_col
        else:
            found = find_by_candidates(candidates[logical])
            if found is None:
                raise ValueError(
                    f"Could not auto-detect required column for '{logical}'. "
                    f"Please pass --{logical}-col. Available columns: {list(df.columns)}"
                )
            resolved[logical] = found

    return resolved


def parse_markers(
    df: pd.DataFrame,
    cols: Dict[str, str],
    threshold_v: float,
) -> Tuple[List[Marker], float, float]:
    """
    Create Marker objects from dataframe. Returns (markers, center_lat, center_lon).
    """
    work = df.copy()

    # Coerce numeric coords + battery
    work[cols["latitude"]] = pd.to_numeric(work[cols["latitude"]], errors="coerce")
    work[cols["longitude"]] = pd.to_numeric(work[cols["longitude"]], errors="coerce")
    work[cols["battery"]] = pd.to_numeric(work[cols["battery"]], errors="coerce")

    # Drop rows without coords or serial
    before = len(work)
    work = work.dropna(subset=[cols["latitude"], cols["longitude"], cols["serial"]])
    dropped = before - len(work)
    if dropped:
        logger.info("Dropped %s rows without valid lat/lon/serial.", dropped)

    if len(work) == 0:
        # NL fallback center
        return [], 52.1326, 5.2913

    center_lat = float(work[cols["latitude"]].median())
    center_lon = float(work[cols["longitude"]].median())

    markers: List[Marker] = []
    for _, r in work.iterrows():
        serial = str(r[cols["serial"]]).strip()
        lat = float(r[cols["latitude"]])
        lon = float(r[cols["longitude"]])

        batt = None if pd.isna(r[cols["battery"]]) else float(r[cols["battery"]])
        eol = "" if pd.isna(r[cols["eol"]]) else str(r[cols["eol"]]).strip()

        low = (batt is not None) and (batt < threshold_v)

        markers.append(Marker(serial=serial, lat=lat, lon=lon, battery=batt, eol=eol, low=low))

    return markers, center_lat, center_lon


def build_html(markers: List[Marker], center_lat: float, center_lon: float, threshold_v: float) -> str:
    """
    Build the complete HTML file as a string (Leaflet + OSM + MarkerCluster).
    """
    markers_payload = [
        {
            "serial": m.serial,
            "lat": m.lat,
            "lon": m.lon,
            "battery": m.battery,
            "eol": m.eol,
            "low": m.low,
        }
        for m in markers
    ]
    markers_json = json.dumps(markers_payload)

    # NOTE: Uses external CDNs. If you need fully offline, we can package assets locally.
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1.0"/>
<title>Sensor Map (Netherlands)</title>

<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"
 integrity="sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY=" crossorigin=""/>
<link rel="stylesheet" href="https://unpkg.com/leaflet.markercluster@1.5.3/dist/MarkerCluster.css"/>
<link rel="stylesheet" href="https://unpkg.com/leaflet.markercluster@1.5.3/dist/MarkerCluster.Default.css"/>

<style>
  html, body {{ height: 100%; margin: 0; }}
  #map {{ height: 100%; width: 100%; }}
  .legend {{
    position: absolute; bottom: 20px; left: 20px; z-index: 999;
    background: rgba(255,255,255,0.95); padding: 10px 12px;
    border-radius: 10px; box-shadow: 0 2px 10px rgba(0,0,0,0.15);
    font-family: system-ui, -apple-system, Segoe UI, Roboto, Arial, sans-serif;
    font-size: 13px; line-height: 1.25;
  }}
  .legend .row {{ display: flex; align-items: center; gap: 8px; margin: 6px 0; }}
  .dot {{ width: 12px; height: 12px; border-radius: 50%; display: inline-block; }}
  .dot.green {{ background: #2e7d32; }}
  .dot.red {{ background: #c62828; }}
  .topbar {{
    position: absolute; top: 12px; left: 50%; transform: translateX(-50%);
    z-index: 999;
    background: rgba(255,255,255,0.95); padding: 10px 14px;
    border-radius: 12px; box-shadow: 0 2px 10px rgba(0,0,0,0.15);
    font-family: system-ui, -apple-system, Segoe UI, Roboto, Arial, sans-serif;
    font-size: 14px;
    max-width: min(820px, calc(100% - 24px));
  }}
  .topbar small {{ display:block; opacity: 0.75; margin-top: 2px; }}
</style>
</head>
<body>
<div id="map"></div>

<div class="topbar">
  <b>ConnectedGreen – Sensor locations</b>
  <small>
    Hover a marker to see Serial, Battery (V), and EOL.
    Red markers have Battery &lt; {threshold_v:.2f}V (typically not worth retrieving).
  </small>
</div>

<div class="legend">
  <div><b>Legend</b></div>
  <div class="row"><span class="dot green"></span> Battery ≥ {threshold_v:.2f}V</div>
  <div class="row"><span class="dot red"></span> Battery &lt; {threshold_v:.2f}V</div>
</div>

<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"
 integrity="sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo=" crossorigin=""></script>
<script src="https://unpkg.com/leaflet.markercluster@1.5.3/dist/leaflet.markercluster.js"></script>

<script>
  const markersData = {markers_json};

  const map = L.map('map', {{
    center: [{center_lat}, {center_lon}],
    zoom: 7,
    zoomControl: true
  }});

  L.tileLayer('https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png', {{
    maxZoom: 19,
    attribution: '&copy; OpenStreetMap contributors'
  }}).addTo(map);

  const cluster = L.markerClusterGroup({{
    showCoverageOnHover: false,
    maxClusterRadius: 45
  }});

  function circleMarker(lat, lon, low) {{
    return L.circleMarker([lat, lon], {{
      radius: 7,
      color: low ? '#c62828' : '#1b5e20',
      weight: 2,
      fillColor: low ? '#c62828' : '#2e7d32',
      fillOpacity: 0.9
    }});
  }}

  const bounds = [];
  markersData.forEach(d => {{
    const battText = (d.battery === null || Number.isNaN(d.battery))
      ? 'n/a'
      : (Number(d.battery)).toFixed(3) + ' V';

    const eolText = (d.eol && d.eol !== 'nan') ? d.eol : 'n/a';

    const tooltipHtml =
      `<div style="font-family:system-ui,-apple-system,Segoe UI,Roboto,Arial,sans-serif; font-size:13px;">
         <div><b>Serial:</b> ${'{'}d.serial{'}'}</div>
         <div><b>Battery:</b> ${'{'}battText{'}'} ${'{'}(d.low ? '<span style="color:#c62828;font-weight:600;">(LOW)</span>' : ''){'}'}</div>
         <div><b>EOL:</b> ${'{'}eolText{'}'}</div>
       </div>`;

    const m = circleMarker(d.lat, d.lon, d.low)
      .bindTooltip(tooltipHtml, {{direction:'top', sticky:true, opacity:0.95}});

    cluster.addLayer(m);
    bounds.push([d.lat, d.lon]);
  }});

  map.addLayer(cluster);

  if (bounds.length > 0) {{
    map.fitBounds(bounds, {{padding:[30, 30]}});
  }}
</script>
</body>
</html>
"""


def export_pickup_csv(markers: List[Marker], out_csv: Path, threshold_v: float) -> None:
    """
    Export a CSV with pickup advice.
    pickup_worth_it = True when battery >= threshold (or battery unknown -> maybe)
    """
    rows = []
    for m in markers:
        batt = m.battery
        if batt is None:
            advice = "unknown_battery_check_needed"
            worth = ""
        else:
            worth = batt >= threshold_v
            advice = "worth_pickup" if worth else "skip_battery_low"

        rows.append(
            {
                "serial": m.serial,
                "latitude": m.lat,
                "longitude": m.lon,
                "battery_v": batt,
                "eol": m.eol if m.eol else None,
                "battery_threshold_v": threshold_v,
                "pickup_worth_it": worth,
                "pickup_reason": advice,
            }
        )

    pd.DataFrame(rows).to_csv(out_csv, index=False, encoding="utf-8")
    logger.info("Wrote CSV: %s", out_csv)


# ------------------------
# Main
# ------------------------

def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Generate an interactive sensor map HTML from an Excel file.")
    p.add_argument("--input", default="", help="Path to the input Excel (.xlsx) [auto-detects from input/ if not provided]")
    p.add_argument("--sheet", default=None, help="Excel sheet name (default: first sheet)")
    p.add_argument("--output-dir", default="output", help="Directory to write outputs to")
    p.add_argument("--output-html", default=DEFAULT_OUT_HTML, help=f"HTML filename (default: {DEFAULT_OUT_HTML})")
    p.add_argument("--export-csv", action="store_true", help="Also export a CSV with pickup advice")
    p.add_argument("--output-csv", default=DEFAULT_OUT_CSV, help=f"CSV filename (default: {DEFAULT_OUT_CSV})")
    p.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD_V, help="Battery threshold in V (default: 2.6)")

    # Column overrides (only needed if your sheet uses different names)
    p.add_argument("--serial-col", default="", help="Column name for Serial (optional)")
    p.add_argument("--latitude-col", default="", help="Column name for Latitude (optional)")
    p.add_argument("--longitude-col", default="", help="Column name for Longitude (optional)")
    p.add_argument("--battery-col", default="", help="Column name for Battery voltage (optional)")
    p.add_argument("--eol-col", default="", help="Column name for EOL (optional)")

    p.add_argument("--verbose", action="store_true", help="Verbose logging")
    return p.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    setup_logging(args.verbose)

    # Auto-detect Excel file from input/ folder if not provided
    if args.input == "":
        input_dir = Path(__file__).parent / "input"
        excel_files = list(input_dir.glob("*.xlsx")) + list(input_dir.glob("*.xls"))
        if excel_files:
            in_path = excel_files[0]
            logger.info("Auto-detected input file: %s", in_path)
        else:
            logger.error("No Excel file found in input/ folder")
            return 2
    else:
        in_path = Path(args.input).expanduser().resolve()
    
    if not in_path.exists():
        logger.error("Input file not found: %s", in_path)
        return 2

    out_dir = Path(args.output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    # Load Excel
    logger.info("Reading: %s", in_path)
    df = pd.read_excel(in_path, sheet_name=args.sheet)
    
    # If sheet_name was None, we get a dict of all sheets; use the first one
    if isinstance(df, dict):
        sheet_names = list(df.keys())
        logger.info("Multiple sheets found: %s. Using first sheet: %s", sheet_names, sheet_names[0])
        df = df[sheet_names[0]]

    # Resolve columns
    mapping = {
        "serial": args.serial_col,
        "latitude": args.latitude_col,
        "longitude": args.longitude_col,
        "battery": args.battery_col,
        "eol": args.eol_col,
    }
    cols = resolve_columns(df, mapping)
    logger.info("Using columns: %s", cols)

    # Parse markers
    markers, c_lat, c_lon = parse_markers(df, cols, args.threshold)
    logger.info("Markers plotted: %d", len(markers))

    # Build and write HTML
    html_str = build_html(markers, c_lat, c_lon, args.threshold)
    out_html = out_dir / args.output_html
    out_html.write_text(html_str, encoding="utf-8")
    logger.info("Wrote HTML: %s", out_html)

    # Optional CSV
    if args.export_csv:
        out_csv = out_dir / args.output_csv
        export_pickup_csv(markers, out_csv, args.threshold)

    logger.info("Done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
