#!/usr/bin/env python3
"""
Streamlit web GUI for Sensor Map Generator
"""

import io
import json
import logging
from pathlib import Path

import folium
import pandas as pd
import streamlit as st
from folium.plugins import MarkerCluster
from streamlit_folium import st_folium

# Import the sensor_map functions
from sensor_map import (
    DEFAULT_THRESHOLD_V,
    resolve_columns,
    parse_markers,
    build_html,
)

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("sensor_map_gui")

# Page config
st.set_page_config(
    page_title="Sensor Map Generator",
    page_icon="📍",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Initialize session state
if "map_data" not in st.session_state:
    st.session_state.map_data = None
if "markers" not in st.session_state:
    st.session_state.markers = None
if "center_lat" not in st.session_state:
    st.session_state.center_lat = None
if "center_lon" not in st.session_state:
    st.session_state.center_lon = None

st.title("📍 ConnectedGreen Sensor Map Generator")

# Sidebar for configuration
with st.sidebar:
    st.header("⚙️ Configuration")
    threshold_v = st.slider(
        "Battery Threshold (V)",
        min_value=2.0,
        max_value=4.0,
        value=DEFAULT_THRESHOLD_V,
        step=0.1,
        help="Markers with battery below this threshold will be shown in red",
    )
    
    st.divider()
    st.subheader("Column Mapping (optional)")
    st.caption("Leave empty to auto-detect columns")
    
    serial_col = st.text_input("Serial column", value="", placeholder="e.g., Serial")
    latitude_col = st.text_input("Latitude column", value="", placeholder="e.g., Latitude")
    longitude_col = st.text_input("Longitude column", value="", placeholder="e.g., Longitude")
    battery_col = st.text_input("Battery column", value="", placeholder="e.g., Battery")
    eol_col = st.text_input("EOL column", value="", placeholder="e.g., EOL")

# Main content
col1, col2 = st.columns([2, 1])

with col1:
    st.subheader("📤 Upload Excel File")
    uploaded_file = st.file_uploader(
        "Choose an Excel file",
        type=["xlsx", "xls"],
        help="Excel file with sensor data (Serial, Latitude, Longitude, Battery, EOL columns required)",
    )

with col2:
    st.subheader("🚀 Generate Map")
    generate_button = st.button("Generate Map", type="primary", use_container_width=True)

# Process the file
if generate_button and uploaded_file is not None:
    with st.spinner("Processing Excel file..."):
        try:
            # Read the uploaded file
            df = pd.read_excel(uploaded_file)
            
            # If multiple sheets, use first one
            if isinstance(df, dict):
                sheet_names = list(df.keys())
                st.info(f"Multiple sheets found. Using: {sheet_names[0]}")
                df = df[sheet_names[0]]
            
            st.success(f"✓ Loaded {len(df)} rows from Excel")
            
            # Resolve columns
            mapping = {
                "serial": serial_col,
                "latitude": latitude_col,
                "longitude": longitude_col,
                "battery": battery_col,
                "eol": eol_col,
            }
            
            cols = resolve_columns(df, mapping)
            st.info(f"Auto-detected columns: {cols}")
            
            # Parse markers
            markers, center_lat, center_lon = parse_markers(df, cols, threshold_v)
            st.success(f"✓ Plotted {len(markers)} sensor markers")
            
            # Store in session state
            st.session_state.markers = markers
            st.session_state.center_lat = center_lat
            st.session_state.center_lon = center_lon
            
        except Exception as e:
            st.error(f"❌ Error: {str(e)}")
            logger.exception("Error processing file")

# Display map if data is available
if st.session_state.markers is not None:
    markers = st.session_state.markers
    center_lat = st.session_state.center_lat
    center_lon = st.session_state.center_lon
    
    try:
        # Build Folium map
        m = folium.Map(
            location=[center_lat, center_lon],
            zoom_start=7,
            tiles="OpenStreetMap",
        )
        
        # Add marker cluster group
        cluster = MarkerCluster(
            options={"maxClusterRadius": 45, "showCoverageOnHover": False}
        ).add_to(m)
        
        # Add markers
        for marker in markers:
            color = "red" if marker.low else "green"
            battery_text = (
                f"{marker.battery:.3f} V" if marker.battery is not None else "n/a"
            )
            eol_text = marker.eol if marker.eol else "n/a"
            
            popup_text = f"""
            <div style="font-family:system-ui,-apple-system,Segoe UI,Roboto,Arial,sans-serif; font-size:13px; width:200px;">
                <div><b>Serial:</b> {marker.serial}</div>
                <div><b>Battery:</b> {battery_text} {('<span style="color:red;font-weight:600;">(LOW)</span>' if marker.low else '')}</div>
                <div><b>EOL:</b> {eol_text}</div>
            </div>
            """
            
            folium.CircleMarker(
                location=[marker.lat, marker.lon],
                radius=7,
                color=color,
                weight=2,
                fill_color=color,
                fill_opacity=0.9,
                popup=folium.Popup(popup_text, max_width=300),
                tooltip=f"Serial: {marker.serial}",
            ).add_to(cluster)
        
        # Add legend
        legend_html = f"""
        <div style="position: fixed; 
                 bottom: 50px; left: 50px; width: 200px; height: 130px; 
                 background-color: white; border:2px solid grey; z-index:9999; 
                 font-size:14px; padding: 10px; border-radius: 8px;
                 box-shadow: 2px 2px 6px rgba(0,0,0,0.3); color: black;">
            <b>Legend</b>
            <div style="margin-top: 8px;">
                <span style="display:inline-block; width:12px; height:12px; background-color:#1b5e20; border-radius:50%; margin-right:8px;"></span>
                Battery ≥ {threshold_v:.2f}V
            </div>
            <div style="margin-top: 4px;">
                <span style="display:inline-block; width:12px; height:12px; background-color:#c62828; border-radius:50%; margin-right:8px;"></span>
                Battery < {threshold_v:.2f}V
            </div>
        </div>
        """
        m.get_root().html.add_child(folium.Element(legend_html))
        
        # Display map
        st.subheader("🗺️ Interactive Map")
        st_folium(m, width=1200, height=600)
        
        # Download button
        st.divider()
        st.subheader("📥 Download Map")
        
        html_str = m.get_root().render()
        
        col1, col2 = st.columns(2)
        
        with col1:
            st.download_button(
                label="⬇️ Download Interactive Map (HTML)",
                data=html_str,
                file_name="sensor_map.html",
                mime="text/html",
                use_container_width=True,
            )
        
        with col2:
            # Generate original HTML (for reference)
            html_original = build_html(markers, center_lat, center_lon, threshold_v)
            st.download_button(
                label="⬇️ Download Map (Original Format)",
                data=html_original,
                file_name="sensor_map_nl.html",
                mime="text/html",
                use_container_width=True,
            )
        
        # Display data table
        st.divider()
        st.subheader("📊 Data Preview")
        
        data_preview = []
        for marker in markers:
            battery_text = (
                f"{marker.battery:.3f} V" if marker.battery is not None else "n/a"
            )
            data_preview.append({
                "Serial": marker.serial,
                "Latitude": f"{marker.lat:.6f}",
                "Longitude": f"{marker.lon:.6f}",
                "Battery (V)": battery_text,
                "EOL": marker.eol if marker.eol else "n/a",
                "Status": "🔴 LOW" if marker.low else "🟢 OK",
            })
        
        st.dataframe(pd.DataFrame(data_preview), use_container_width=True)
    
    except Exception as e:
        st.error(f"❌ Error displaying map: {str(e)}")
        logger.exception("Error displaying map")

elif uploaded_file is None:
    st.info("👈 Please upload an Excel file to get started")
elif st.session_state.markers is None:
    st.info("👆 Click 'Generate Map' to create your sensor map")
