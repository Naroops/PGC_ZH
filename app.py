from __future__ import annotations

import json
import math
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
from flask import Flask, render_template, request
from pyproj import CRS
from shapely.geometry import box, mapping


BASE_DIR = Path(__file__).resolve().parent
CSV_PATH = BASE_DIR / "Szeged_with_coordinates.csv"

# If your shapefile folder or name is different, change it here.
SHAPEFILE_CANDIDATES = [
    BASE_DIR / "border_shapefile" / "border.shp",
    BASE_DIR / "border_shapefile (1)" / "border.shp",
]

# Manual override section for beginners.
# If auto-detection picks the wrong columns, set the exact CSV names here.
MANUAL_WELL_ID_COLUMN = None
MANUAL_X_COLUMN = None
MANUAL_Y_COLUMN = None
MANUAL_TIME_COLUMN = None
MANUAL_YEAR_COLUMN = None
MANUAL_MONTH_COLUMN = None
MANUAL_PARAMETER_COLUMNS = None


app = Flask(__name__)

DEFAULT_INTERPOLATION_RESOLUTION = 100
MIN_INTERPOLATION_RESOLUTION = 40
MAX_INTERPOLATION_RESOLUTION = 200
DEFAULT_IDW_POWER = 2.0
MIN_IDW_POWER = 1.0
MAX_IDW_POWER = 5.0


def normalize_name(value: str) -> str:
    text = unicodedata.normalize("NFKD", str(value))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return "".join(ch.lower() for ch in text if ch.isalnum())


def find_first_existing(paths: list[Path]) -> Path | None:
    for path in paths:
        if path.exists():
            return path
    return None


def safe_json(data: Any):
    return app.response_class(
        json.dumps(data, ensure_ascii=False),
        mimetype="application/json",
    )


def parse_float(value: str | None, default: float, minimum: float, maximum: float) -> float:
    try:
        parsed = float(value) if value is not None else default
    except (TypeError, ValueError):
        return default
    return min(max(parsed, minimum), maximum)


def parse_int(value: str | None, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(float(value)) if value is not None else default
    except (TypeError, ValueError):
        return default
    return min(max(parsed, minimum), maximum)


@dataclass
class ColumnConfig:
    well_id: str
    x: str
    y: str
    time: str | None
    year: str | None
    month: str | None
    parameter_columns: list[str]


class DataRepository:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self.csv_path = CSV_PATH
        self.shapefile_path = find_first_existing(SHAPEFILE_CANDIDATES)
        self.raw_df: pd.DataFrame | None = None
        self.df: gpd.GeoDataFrame | None = None
        self.border_native: gpd.GeoDataFrame | None = None
        self.border_wgs84: gpd.GeoDataFrame | None = None
        self.border_union = None
        self.columns: ColumnConfig | None = None
        self.parameter_display_names: dict[str, str] = {}
        self.default_parameter: str | None = None
        self.time_labels: list[str] = []
        self.time_value_map: dict[str, dict[str, Any]] = {}
        self.metadata: dict[str, Any] = {}
        self.available = False

    def load(self) -> None:
        self.errors = []
        self.warnings = []
        self.available = False

        if not self.csv_path.exists():
            self.errors.append(f"Missing CSV file: {self.csv_path}")
            return

        if self.shapefile_path is None:
            self.errors.append(
                "Could not find a border shapefile. Expected something like "
                "'border_shapefile/border.shp' or 'border_shapefile (1)/border.shp'."
            )
            return

        try:
            self.raw_df = pd.read_csv(self.csv_path)
        except Exception as exc:
            self.errors.append(f"Could not read CSV file: {exc}")
            return

        self.df = gpd.GeoDataFrame(self.raw_df.copy())
        self.columns = self.detect_columns(self.df)
        self.prepare_time_column()
        self.prepare_parameter_columns()
        self.prepare_geometry()
        self.build_metadata()
        self.available = not self.errors

    def detect_columns(self, df: pd.DataFrame) -> ColumnConfig:
        normalized = {column: normalize_name(column) for column in df.columns}

        def pick_manual_or_auto(manual_value: str | None, choices: list[str]) -> str | None:
            if manual_value and manual_value in df.columns:
                return manual_value
            for choice in choices:
                for column, normalized_name in normalized.items():
                    if normalized_name == choice:
                        return column
            for choice in choices:
                for column, normalized_name in normalized.items():
                    if choice in normalized_name:
                        return column
            return None

        well_id = pick_manual_or_auto(MANUAL_WELL_ID_COLUMN, ["wellid", "well", "kut", "name", "id"])
        x_column = pick_manual_or_auto(MANUAL_X_COLUMN, ["longitude", "lon", "x", "easting"])
        y_column = pick_manual_or_auto(MANUAL_Y_COLUMN, ["latitude", "lat", "y", "northing"])
        time_column = pick_manual_or_auto(MANUAL_TIME_COLUMN, ["datetime", "date", "time", "timestamp"])
        year_column = pick_manual_or_auto(MANUAL_YEAR_COLUMN, ["year", "ev"])
        month_column = pick_manual_or_auto(MANUAL_MONTH_COLUMN, ["month", "honap"])

        if not well_id:
            well_id = df.columns[0]
            self.warnings.append(
                f"Auto-detection could not confidently find the well ID column. Using '{well_id}'."
            )

        if not x_column or not y_column:
            self.errors.append(
                "Could not detect coordinate columns. Set MANUAL_X_COLUMN and MANUAL_Y_COLUMN in app.py."
            )
            x_column = x_column or ""
            y_column = y_column or ""

        excluded_normalized = {
            "id",
            "ido",
            "recordid",
            "latitude",
            "longitude",
            "lat",
            "lon",
            "x",
            "y",
            "ev",
            "honap",
            "year",
            "month",
        }

        if MANUAL_PARAMETER_COLUMNS:
            parameter_columns = [col for col in MANUAL_PARAMETER_COLUMNS if col in df.columns]
        else:
            excluded = {well_id, x_column, y_column, time_column, year_column, month_column}
            numeric_columns = df.select_dtypes(include="number").columns.tolist()
            parameter_columns = []
            for col in numeric_columns:
                normalized_name = normalize_name(col)
                if col in excluded:
                    continue
                if normalized_name in excluded_normalized:
                    continue
                if normalized_name.startswith("log") or normalized_name.startswith("fac"):
                    continue
                parameter_columns.append(col)

        if not parameter_columns:
            self.errors.append(
                "No numeric parameter columns were detected. Set MANUAL_PARAMETER_COLUMNS in app.py."
            )

        return ColumnConfig(
            well_id=well_id,
            x=x_column,
            y=y_column,
            time=time_column,
            year=year_column,
            month=month_column,
            parameter_columns=parameter_columns,
        )

    def prepare_time_column(self) -> None:
        if self.df is None or self.columns is None:
            return

        if self.columns.time and self.columns.time in self.df.columns:
            self.df["__time_key"] = self.df[self.columns.time].astype(str)
            self.df["__time_label"] = self.df["__time_key"]
        elif self.columns.year and self.columns.month:
            year_values = pd.to_numeric(self.df[self.columns.year], errors="coerce")
            month_values = pd.to_numeric(self.df[self.columns.month], errors="coerce")
            self.df["__time_key"] = (
                year_values.fillna(-1).astype(int).astype(str)
                + "-"
                + month_values.fillna(-1).astype(int).astype(str)
            )
            self.df["__time_label"] = [
                f"Year {int(year)} / Month {int(month)}" if pd.notna(year) and pd.notna(month) else "Unknown time"
                for year, month in zip(year_values, month_values)
            ]
        else:
            self.df["__time_key"] = "all"
            self.df["__time_label"] = "All records"
            self.warnings.append(
                "No dedicated time column was detected. The dashboard will use one combined time step."
            )

        unique_times = self.df[["__time_key", "__time_label"]].drop_duplicates()
        if self.columns.year and self.columns.month and self.columns.year in self.df.columns and self.columns.month in self.df.columns:
            unique_times["__year_sort"] = pd.to_numeric(
                unique_times["__time_key"].str.split("-").str[0], errors="coerce"
            )
            unique_times["__month_sort"] = pd.to_numeric(
                unique_times["__time_key"].str.split("-").str[1], errors="coerce"
            )
            unique_times = unique_times.sort_values(["__year_sort", "__month_sort", "__time_key"])
        else:
            unique_times = unique_times.sort_values("__time_key")
        self.time_labels = unique_times["__time_key"].tolist()
        self.time_value_map = {
            row["__time_key"]: {"key": row["__time_key"], "label": row["__time_label"]}
            for _, row in unique_times.iterrows()
        }

    def prepare_parameter_columns(self) -> None:
        if self.df is None or self.columns is None:
            return

        cleaned = []
        for column in self.columns.parameter_columns:
            numeric_values = pd.to_numeric(self.df[column], errors="coerce")
            if numeric_values.notna().sum() == 0:
                continue
            self.df[column] = numeric_values
            cleaned.append(column)
            self.parameter_display_names[column] = column

        self.columns.parameter_columns = cleaned

        preferred = None
        for column in cleaned:
            if normalize_name(column) in {"temperature", "temp", "t"}:
                preferred = column
                break

        if preferred is None and cleaned:
            preferred = cleaned[0]
            self.warnings.append(
                f"Could not find a 'temperature' column. The dashboard will default to '{preferred}' instead."
            )

        self.default_parameter = preferred

    def detect_point_crs(self) -> CRS:
        if self.df is None or self.columns is None:
            return CRS.from_epsg(4326)

        x_values = pd.to_numeric(self.df[self.columns.x], errors="coerce").dropna()
        y_values = pd.to_numeric(self.df[self.columns.y], errors="coerce").dropna()

        if x_values.empty or y_values.empty:
            self.warnings.append("Coordinate columns contain no valid values. Falling back to EPSG:4326.")
            return CRS.from_epsg(4326)

        if x_values.between(-180, 180).all() and y_values.between(-90, 90).all():
            return CRS.from_epsg(4326)

        if self.border_native is not None and self.border_native.crs is not None:
            self.warnings.append(
                f"Point coordinates look projected, so the app is assuming the shapefile CRS ({self.border_native.crs})."
            )
            return CRS.from_user_input(self.border_native.crs)

        self.warnings.append(
            "Could not confidently detect the point CRS. Falling back to EPSG:4326."
        )
        return CRS.from_epsg(4326)

    def prepare_geometry(self) -> None:
        if self.df is None or self.columns is None:
            return

        try:
            self.border_native = gpd.read_file(self.shapefile_path)
        except Exception as exc:
            self.errors.append(f"Could not read border shapefile: {exc}")
            return

        if self.border_native.empty:
            self.errors.append("The border shapefile is empty.")
            return

        if self.border_native.crs is None:
            self.warnings.append("The border shapefile has no CRS. Assuming EPSG:4326.")
            self.border_native = self.border_native.set_crs(epsg=4326, allow_override=True)

        try:
            point_crs = self.detect_point_crs()
            geometry = gpd.points_from_xy(
                pd.to_numeric(self.df[self.columns.x], errors="coerce"),
                pd.to_numeric(self.df[self.columns.y], errors="coerce"),
            )
            wells_gdf = gpd.GeoDataFrame(self.df.copy(), geometry=geometry, crs=point_crs)
            self.df = wells_gdf.to_crs(epsg=4326)
        except Exception as exc:
            self.errors.append(f"Failed to create well geometry or convert it to EPSG:4326: {exc}")
            return

        try:
            self.border_wgs84 = self.border_native.to_crs(epsg=4326)
            self.border_union = self.border_native.union_all()
        except Exception as exc:
            self.errors.append(f"Failed to reproject the border shapefile: {exc}")

    def build_metadata(self) -> None:
        if self.df is None or self.columns is None or self.border_wgs84 is None:
            return

        bounds = self.border_wgs84.total_bounds.tolist()
        center_lat = float((bounds[1] + bounds[3]) / 2)
        center_lon = float((bounds[0] + bounds[2]) / 2)

        self.metadata = {
            "available": not self.errors,
            "errors": self.errors,
            "warnings": self.warnings,
            "default_parameter": self.default_parameter,
            "parameters": [
                {"value": column, "label": self.parameter_display_names.get(column, column)}
                for column in self.columns.parameter_columns
            ],
            "times": [self.time_value_map[key] for key in self.time_labels],
            "map_center": {"lat": center_lat, "lon": center_lon},
            "map_bounds": bounds,
            "well_count": int(self.df[self.columns.well_id].nunique()),
            "column_mapping": {
                "well_id": self.columns.well_id,
                "x": self.columns.x,
                "y": self.columns.y,
                "time": self.columns.time,
                "year": self.columns.year,
                "month": self.columns.month,
            },
        }

    def get_filtered_data(self, time_key: str | None) -> gpd.GeoDataFrame:
        if self.df is None:
            return gpd.GeoDataFrame()
        if not time_key:
            return self.df.copy()
        filtered = self.df[self.df["__time_key"].astype(str) == str(time_key)].copy()
        return gpd.GeoDataFrame(filtered, geometry="geometry", crs=self.df.crs)

    def get_border_geojson(self) -> dict[str, Any]:
        if self.border_wgs84 is None:
            return {"type": "FeatureCollection", "features": []}
        return json.loads(self.border_wgs84.to_json())

    def get_wells_geojson(self, parameter: str, time_key: str | None) -> dict[str, Any]:
        if self.df is None or self.columns is None:
            return {"type": "FeatureCollection", "features": []}

        subset = self.get_filtered_data(time_key)
        features = []
        for _, row in subset.iterrows():
            if row.geometry is None or row.geometry.is_empty:
                continue
            value = row.get(parameter)
            features.append(
                {
                    "type": "Feature",
                    "geometry": mapping(row.geometry),
                    "properties": {
                        "well_id": row.get(self.columns.well_id),
                        "x": row.get(self.columns.x),
                        "y": row.get(self.columns.y),
                        "time_key": row.get("__time_key"),
                        "time_label": row.get("__time_label"),
                        "parameter": parameter,
                        "parameter_value": None if pd.isna(value) else float(value),
                    },
                }
            )
        return {"type": "FeatureCollection", "features": features}

    def get_timeseries(self, parameter: str, well_id: str | None = None) -> dict[str, Any]:
        if self.df is None or self.columns is None:
            return {"series": [], "label": "No data"}

        working = self.df.copy()
        if well_id:
            working = working[working[self.columns.well_id].astype(str) == str(well_id)]
            label = f"Well {well_id}"
        else:
            label = "Average of all wells"

        rows = []
        for time_key in self.time_labels:
            time_subset = working[working["__time_key"] == time_key]
            values = pd.to_numeric(time_subset[parameter], errors="coerce").dropna()
            rows.append(
                {
                    "time_key": time_key,
                    "time_label": self.time_value_map[time_key]["label"],
                    "value": None if values.empty else float(values.mean()),
                }
            )
        return {"series": rows, "label": label}

    def build_interpolation(
        self,
        parameter: str,
        time_key: str | None,
        resolution: int = DEFAULT_INTERPOLATION_RESOLUTION,
        power: float = DEFAULT_IDW_POWER,
    ) -> dict[str, Any]:
        if self.df is None or self.columns is None or self.border_native is None or self.border_union is None:
            return {
                "available": False,
                "warning": "Interpolation is unavailable because the required spatial data could not be loaded.",
                "feature_collection": {"type": "FeatureCollection", "features": []},
            }

        subset = self.get_filtered_data(time_key)
        valid = subset[subset[parameter].notna()].copy()

        if len(valid) < 3:
            return {
                "available": False,
                "warning": (
                    f"Interpolation needs at least 3 wells with valid '{parameter}' values "
                    f"for this time step, but only {len(valid)} were found."
                ),
                "feature_collection": {"type": "FeatureCollection", "features": []},
            }

        try:
            target_crs = self.border_native.crs or CRS.from_epsg(4326)
            metric_points = valid.to_crs(target_crs)
        except Exception as exc:
            return {
                "available": False,
                "warning": f"Could not project well points into the border CRS for interpolation: {exc}",
                "feature_collection": {"type": "FeatureCollection", "features": []},
            }

        min_x, min_y, max_x, max_y = self.border_native.total_bounds
        width = max_x - min_x
        height = max_y - min_y

        # Treat the slider value as target overall detail, not cells per axis.
        # This keeps the interpolation visible and responsive in the browser.
        safe_width = width if width > 0 else 1
        safe_height = height if height > 0 else 1
        aspect_ratio = safe_width / safe_height
        grid_cols = max(1, int(round(math.sqrt(resolution * aspect_ratio))))
        grid_rows = max(1, int(round(resolution / grid_cols)))
        cell_width = width / grid_cols if width else 1
        cell_height = height / grid_rows if height else 1

        points = np.array([(geom.x, geom.y) for geom in metric_points.geometry])
        values = metric_points[parameter].astype(float).to_numpy()

        features = []
        for ix in range(grid_cols):
            for iy in range(grid_rows):
                x0 = min_x + ix * cell_width
                x1 = x0 + cell_width
                y0 = min_y + iy * cell_height
                y1 = y0 + cell_height
                cell = box(x0, y0, x1, y1)
                clipped = cell.intersection(self.border_union)
                if clipped.is_empty:
                    continue
                center = clipped.representative_point()
                interpolated_value = self.idw(points, values, center.x, center.y, power=power)
                if interpolated_value is None or math.isnan(interpolated_value):
                    continue
                feature_gdf = gpd.GeoDataFrame(
                    [{"value": float(interpolated_value)}],
                    geometry=[clipped],
                    crs=target_crs,
                ).to_crs(epsg=4326)
                features.append(
                    {
                        "type": "Feature",
                        "geometry": mapping(feature_gdf.geometry.iloc[0]),
                        "properties": {"value": float(interpolated_value)},
                    }
                )

        if not features:
            return {
                "available": False,
                "warning": "Interpolation produced no grid cells inside the border polygon.",
                "feature_collection": {"type": "FeatureCollection", "features": []},
            }

        min_value = min(feature["properties"]["value"] for feature in features)
        max_value = max(feature["properties"]["value"] for feature in features)
        return {
            "available": True,
            "warning": None,
            "feature_collection": {"type": "FeatureCollection", "features": features},
            "min_value": min_value,
            "max_value": max_value,
            "resolution": resolution,
            "grid_columns": grid_cols,
            "grid_rows": grid_rows,
            "cell_count": len(features),
            "power": power,
        }

    @staticmethod
    def idw(points: np.ndarray, values: np.ndarray, x: float, y: float, power: float = 2.0) -> float | None:
        if len(points) == 0:
            return None

        distances = np.sqrt((points[:, 0] - x) ** 2 + (points[:, 1] - y) ** 2)
        zero_mask = distances < 1e-9
        if zero_mask.any():
            return float(values[zero_mask][0])

        weights = 1.0 / np.power(distances, power)
        total_weight = np.sum(weights)
        if total_weight == 0:
            return None
        return float(np.sum(weights * values) / total_weight)


repository = DataRepository()
repository.load()


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/metadata")
def metadata():
    if not repository.available:
        return safe_json(
            {
                "available": False,
                "errors": repository.errors,
                "warnings": repository.warnings,
            }
        )
    return safe_json(repository.metadata)


@app.route("/api/border")
def border():
    if not repository.available:
        return safe_json({"type": "FeatureCollection", "features": [], "errors": repository.errors})
    return safe_json(repository.get_border_geojson())


@app.route("/api/wells")
def wells():
    parameter = request.args.get("parameter", repository.default_parameter or "")
    time_key = request.args.get("time")
    if not repository.available:
        return safe_json({"type": "FeatureCollection", "features": [], "errors": repository.errors})
    if repository.columns is None or parameter not in repository.columns.parameter_columns:
        return safe_json({"type": "FeatureCollection", "features": [], "errors": [f"Unknown parameter '{parameter}'."]})
    return safe_json(repository.get_wells_geojson(parameter, time_key))


@app.route("/api/interpolation")
def interpolation():
    parameter = request.args.get("parameter", repository.default_parameter or "")
    time_key = request.args.get("time")
    resolution = parse_int(
        request.args.get("resolution"),
        DEFAULT_INTERPOLATION_RESOLUTION,
        MIN_INTERPOLATION_RESOLUTION,
        MAX_INTERPOLATION_RESOLUTION,
    )
    power = parse_float(
        request.args.get("power"),
        DEFAULT_IDW_POWER,
        MIN_IDW_POWER,
        MAX_IDW_POWER,
    )
    if not repository.available:
        return safe_json(
            {
                "available": False,
                "feature_collection": {"type": "FeatureCollection", "features": []},
                "warning": "Application data is unavailable.",
                "errors": repository.errors,
            }
        )
    if repository.columns is None or parameter not in repository.columns.parameter_columns:
        return safe_json(
            {
                "available": False,
                "feature_collection": {"type": "FeatureCollection", "features": []},
                "warning": f"Unknown parameter '{parameter}'.",
            }
        )
    return safe_json(repository.build_interpolation(parameter, time_key, resolution=resolution, power=power))


@app.route("/api/timeseries")
def timeseries():
    parameter = request.args.get("parameter", repository.default_parameter or "")
    well_id = request.args.get("well_id")
    if not repository.available:
        return safe_json({"series": [], "label": "No data", "errors": repository.errors})
    if repository.columns is None or parameter not in repository.columns.parameter_columns:
        return safe_json({"series": [], "label": "Invalid parameter"})
    return safe_json(repository.get_timeseries(parameter, well_id))


if __name__ == "__main__":
    print("Starting local dashboard on http://127.0.0.1:5000")
    if repository.warnings:
        print("Warnings:")
        for warning in repository.warnings:
            print(f"- {warning}")
    if repository.errors:
        print("Errors:")
        for error in repository.errors:
            print(f"- {error}")
    app.run(debug=True)
