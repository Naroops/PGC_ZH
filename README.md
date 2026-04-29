# Well Measurement Dashboard

This project is a beginner-friendly local Flask dashboard for:

- showing wells on an interactive Leaflet map,
- selecting a measured parameter such as `temperature`,
- switching between available time steps,
- drawing a simple IDW interpolation surface inside the project border,
- viewing how the selected parameter changes over time.

## Project files

- `app.py` - Flask backend and data processing
- `templates/index.html` - dashboard page
- `static/css/style.css` - dashboard styling
- `static/js/main.js` - Leaflet and Chart.js frontend logic
- `requirements.txt` - Python dependencies

## Data used by the app

The app expects these files in the same folder as `app.py`:

- `Szeged_with_coordinates.csv`
- `border_shapefile (1)/border.shp`

If your shapefile folder has a different name, update `SHAPEFILE_CANDIDATES` in `app.py`.

## Quick start

Run these exact commands in VS Code terminal:

```bash
cd "D:\KocsmarSzabolcs\Pythonkodás\ZH"
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Then open this address in your browser:

```text
http://127.0.0.1:5000
```

## What the dashboard does

1. It reads the CSV and tries to auto-detect:
   - well ID column,
   - coordinate columns,
   - time column or year and month columns,
   - numeric parameter columns.
2. It reads the border shapefile and reprojects it to `EPSG:4326` for Leaflet.
3. It shows:
   - the border polygon,
   - the well points,
   - a colored IDW interpolation surface,
   - a time-series chart.

## Temperature default

The dashboard tries to use `temperature` by default. In this dataset the temperature column is currently `T`, so the app automatically treats `T` as the preferred default parameter.

If `temperature` or `T` is missing, the app falls back to the first valid numeric parameter and shows a warning.

## Manual column settings

If auto-detection is not correct for another dataset, open `app.py` and edit these values near the top:

- `MANUAL_WELL_ID_COLUMN`
- `MANUAL_X_COLUMN`
- `MANUAL_Y_COLUMN`
- `MANUAL_TIME_COLUMN`
- `MANUAL_YEAR_COLUMN`
- `MANUAL_MONTH_COLUMN`
- `MANUAL_PARAMETER_COLUMNS`

Example:

```python
MANUAL_WELL_ID_COLUMN = "kút"
MANUAL_X_COLUMN = "longitude"
MANUAL_Y_COLUMN = "latitude"
MANUAL_YEAR_COLUMN = "Év"
MANUAL_MONTH_COLUMN = "Hónap"
```

## Coordinate system notes

- The well coordinates in this dataset look like WGS84 longitude and latitude.
- The border shapefile is in `EPSG:3857`.
- The app converts both layers to `EPSG:4326` for map display.

If your points appear in the wrong place, check the `detect_point_crs()` function in `app.py`.

## Interpolation notes

- The interpolation method is IDW, which is simpler than kriging and easier for local beginner projects.
- The interpolation grid is clipped to the border polygon.
- If there are fewer than 3 valid well values for a selected time and parameter, the app shows a warning instead of crashing.

## Optional kriging

This project does not require kriging. If you want to add PyKrige later, you can create another API route or add a method beside `build_interpolation()` without changing the rest of the dashboard structure.

## Troubleshooting

If the app does not start:

- Make sure the CSV and shapefile are in the expected location.
- Make sure the virtual environment is activated before installing packages.
- If `geopandas` installation fails, update `pip` first:

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
```

If the map loads but no data appears:

- Check the terminal for warnings printed at startup.
- Confirm the CSV column names in `app.py`.
- Confirm the shapefile path in `SHAPEFILE_CANDIDATES`.

## Local API routes

- `/` - dashboard page
- `/api/metadata` - available parameters, times, warnings, defaults
- `/api/border` - border GeoJSON
- `/api/wells?parameter=T&time=1-10` - well points as GeoJSON
- `/api/interpolation?parameter=T&time=1-10` - interpolated surface GeoJSON
- `/api/timeseries?parameter=T` - average time series
- `/api/timeseries?parameter=T&well_id=4` - selected well time series
