const state = {
    map: null,
    metadata: null,
    selectedParameter: null,
    selectedTime: null,
    selectedWellId: null,
    borderLayer: null,
    wellsLayer: null,
    interpolationLayer: null,
    chart: null,
    lastWellsGeoJson: null,
    lastInterpolationData: null
};

const parameterSelect = document.getElementById("parameterSelect");
const timeSelect = document.getElementById("timeSelect");
const refreshButton = document.getElementById("refreshButton");
const resetSeriesButton = document.getElementById("resetSeriesButton");
const messageBox = document.getElementById("messageBox");
const chartTitle = document.getElementById("chartTitle");
const selectionInfo = document.getElementById("selectionInfo");
const legend = document.getElementById("legend");
const legendMin = document.getElementById("legendMin");
const legendMax = document.getElementById("legendMax");
const resolutionSlider = document.getElementById("resolutionSlider");
const resolutionValue = document.getElementById("resolutionValue");
const powerSlider = document.getElementById("powerSlider");
const powerValue = document.getElementById("powerValue");
const INTERPOLATION_COLOR_STOPS = ["#E6F2FF", "#0074D9", "#001F3F"];
const WELL_COLOR_STOPS = ["#2c7bb6", "#abd9e9", "#ffffbf", "#fdae61", "#d7191c"];
const DEFAULT_RESOLUTION = 100;
const DEFAULT_POWER = 2;

function setMessage(text) {
    messageBox.textContent = text;
}

async function getJson(url) {
    const response = await fetch(url);
    if (!response.ok) {
        throw new Error(`Request failed: ${response.status} ${response.statusText}`);
    }
    return response.json();
}

function createMap() {
    state.map = L.map("map", { preferCanvas: true });
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        attribution: "&copy; OpenStreetMap contributors"
    }).addTo(state.map);
}

function hexToRgb(hex) {
    const clean = hex.replace("#", "");
    return {
        r: parseInt(clean.substring(0, 2), 16),
        g: parseInt(clean.substring(2, 4), 16),
        b: parseInt(clean.substring(4, 6), 16)
    };
}

function interpolateColor(stops, value, min, max) {
    if (!Number.isFinite(value) || !Number.isFinite(min) || !Number.isFinite(max)) {
        return "#999999";
    }
    if (max === min) {
        return stops[Math.floor(stops.length / 2)];
    }

    const ratio = Math.max(0, Math.min(1, (value - min) / (max - min)));
    const scaled = ratio * (stops.length - 1);
    const lowerIndex = Math.floor(scaled);
    const upperIndex = Math.min(stops.length - 1, lowerIndex + 1);
    const mix = scaled - lowerIndex;

    const lower = hexToRgb(stops[lowerIndex]);
    const upper = hexToRgb(stops[upperIndex]);

    const r = Math.round(lower.r + (upper.r - lower.r) * mix);
    const g = Math.round(lower.g + (upper.g - lower.g) * mix);
    const b = Math.round(lower.b + (upper.b - lower.b) * mix);
    return `rgb(${r}, ${g}, ${b})`;
}

function formatValue(value) {
    if (value === null || value === undefined || Number.isNaN(value)) {
        return "No data";
    }
    return Number(value).toFixed(2);
}

function getInterpolationSettings() {
    const resolution = Number.parseInt(resolutionSlider.value, 10);
    const power = Number.parseFloat(powerSlider.value);
    return {
        resolution: Number.isFinite(resolution) ? Math.min(200, Math.max(40, resolution)) : DEFAULT_RESOLUTION,
        power: Number.isFinite(power) ? Math.min(5, Math.max(1, power)) : DEFAULT_POWER
    };
}

function updateInterpolationControlLabels() {
    const settings = getInterpolationSettings();
    resolutionValue.textContent = String(settings.resolution);
    powerValue.textContent = settings.power.toFixed(2);
}

function updateLegend(minValue, maxValue) {
    if (!Number.isFinite(minValue) || !Number.isFinite(maxValue)) {
        legend.classList.add("is-empty");
        legendMin.textContent = "-";
        legendMax.textContent = "-";
        return;
    }
    legend.classList.remove("is-empty");
    legendMin.textContent = formatValue(minValue);
    legendMax.textContent = formatValue(maxValue);
    const gradient = legend.querySelector(".legend-gradient");
    if (gradient) {
        gradient.style.background = "linear-gradient(90deg, #E6F2FF 0%, #0074D9 50%, #001F3F 100%)";
    }
}

function populateControls(metadata) {
    parameterSelect.innerHTML = "";
    metadata.parameters.forEach((item) => {
        const option = document.createElement("option");
        option.value = item.value;
        option.textContent = item.label;
        parameterSelect.appendChild(option);
    });

    timeSelect.innerHTML = "";
    metadata.times.forEach((item) => {
        const option = document.createElement("option");
        option.value = item.key;
        option.textContent = item.label;
        timeSelect.appendChild(option);
    });

    state.selectedParameter = metadata.default_parameter;
    state.selectedTime = metadata.times.length ? metadata.times[0].key : null;
    parameterSelect.value = state.selectedParameter;
    if (state.selectedTime) {
        timeSelect.value = state.selectedTime;
    }
    updateInterpolationControlLabels();
}

async function loadBorder() {
    const borderGeoJson = await getJson("/api/border");
    if (state.borderLayer) {
        state.map.removeLayer(state.borderLayer);
    }
    state.borderLayer = L.geoJSON(borderGeoJson, {
        style: {
            color: "#5c4420",
            weight: 2,
            fill: false
        }
    }).addTo(state.map);
}

function buildInterpolationUrl(parameter, time) {
    const settings = getInterpolationSettings();
    return `/api/interpolation?parameter=${encodeURIComponent(parameter)}&time=${encodeURIComponent(time)}&resolution=${encodeURIComponent(settings.resolution)}&power=${encodeURIComponent(settings.power)}`;
}

function getValueRangeFromWells() {
    if (!state.lastWellsGeoJson) {
        return { minValue: null, maxValue: null };
    }
    const values = state.lastWellsGeoJson.features
        .map((feature) => feature.properties.parameter_value)
        .filter((value) => Number.isFinite(value));
    return {
        minValue: values.length ? Math.min(...values) : null,
        maxValue: values.length ? Math.max(...values) : null
    };
}

function renderInterpolation(interpolationData, minValue, maxValue) {
    if (state.interpolationLayer) {
        state.map.removeLayer(state.interpolationLayer);
    }
    if (!interpolationData.available) {
        return;
    }
    state.interpolationLayer = L.geoJSON(interpolationData.feature_collection, {
        style: (feature) => ({
            stroke: false,
            fillOpacity: 0.62,
            fillColor: interpolateColor(
                INTERPOLATION_COLOR_STOPS,
                feature.properties.value,
                minValue,
                maxValue
            )
        })
    }).addTo(state.map);
    state.interpolationLayer.bringToFront();
    if (state.wellsLayer) {
        state.wellsLayer.bringToFront();
    }
}

async function loadInterpolationLayer(showLoadingMessage = false) {
    const parameter = parameterSelect.value;
    const time = timeSelect.value;
    state.selectedParameter = parameter;
    state.selectedTime = time;

    if (showLoadingMessage) {
        setMessage("Loading interpolation surface...");
    }

    state.lastInterpolationData = await getJson(buildInterpolationUrl(parameter, time));
    let { minValue, maxValue } = getValueRangeFromWells();

    if (state.lastInterpolationData.available && Number.isFinite(state.lastInterpolationData.min_value) && Number.isFinite(state.lastInterpolationData.max_value)) {
        minValue = minValue === null ? state.lastInterpolationData.min_value : Math.min(minValue, state.lastInterpolationData.min_value);
        maxValue = maxValue === null ? state.lastInterpolationData.max_value : Math.max(maxValue, state.lastInterpolationData.max_value);
    }

    updateLegend(minValue, maxValue);

    renderInterpolation(state.lastInterpolationData, minValue, maxValue);

    const warnings = [];
    if (state.metadata?.warnings?.length) {
        warnings.push(...state.metadata.warnings);
    }
    if (state.lastInterpolationData.warning) {
        warnings.push(state.lastInterpolationData.warning);
    }

    if (warnings.length) {
        setMessage(warnings.join("\n"));
    } else {
        setMessage("Data loaded successfully. Click a well to view its time series.");
    }
}

async function loadWellsLayer() {
    const parameter = parameterSelect.value;
    const time = timeSelect.value;
    const wellsGeoJson = await getJson(`/api/wells?parameter=${encodeURIComponent(parameter)}&time=${encodeURIComponent(time)}`);
    state.lastWellsGeoJson = wellsGeoJson;

    let { minValue, maxValue } = getValueRangeFromWells();
    if (state.lastInterpolationData?.available && Number.isFinite(state.lastInterpolationData.min_value) && Number.isFinite(state.lastInterpolationData.max_value)) {
        minValue = minValue === null ? state.lastInterpolationData.min_value : Math.min(minValue, state.lastInterpolationData.min_value);
        maxValue = maxValue === null ? state.lastInterpolationData.max_value : Math.max(maxValue, state.lastInterpolationData.max_value);
    }

    if (state.wellsLayer) {
        state.map.removeLayer(state.wellsLayer);
    }
    state.wellsLayer = L.geoJSON(wellsGeoJson, {
        pointToLayer: (feature, latlng) => {
            const value = feature.properties.parameter_value;
            return L.circleMarker(latlng, {
                radius: 7,
                color: "#402912",
                weight: 1,
                fillColor: interpolateColor(
                    WELL_COLOR_STOPS,
                    value,
                    minValue,
                    maxValue
                ),
                fillOpacity: 0.95
            });
        },
        onEachFeature: (feature, layer) => {
            const props = feature.properties;
            layer.bindPopup(`
                <strong>Well:</strong> ${props.well_id}<br>
                <strong>Longitude:</strong> ${formatValue(props.x)}<br>
                <strong>Latitude:</strong> ${formatValue(props.y)}<br>
                <strong>${props.parameter}:</strong> ${formatValue(props.parameter_value)}<br>
                <strong>Time:</strong> ${props.time_label || props.time_key || "Unknown"}
            `);

            layer.on("click", async () => {
                state.selectedWellId = String(props.well_id);
                await loadTimeseries();
            });
        }
    }).addTo(state.map);
}

async function loadWellsAndSurface() {
    const parameter = parameterSelect.value;
    const time = timeSelect.value;
    state.selectedParameter = parameter;
    state.selectedTime = time;

    const settings = getInterpolationSettings();
    selectionInfo.textContent = `Parameter: ${parameter} | Time: ${timeSelect.options[timeSelect.selectedIndex]?.text || "-"} | Resolution: ${settings.resolution} | Power: ${settings.power.toFixed(2)}`;

    setMessage("Loading wells, interpolation surface, and chart...");
    await loadWellsLayer();
    await loadInterpolationLayer();
}

async function loadTimeseries() {
    const parameter = parameterSelect.value;
    const wellQuery = state.selectedWellId ? `&well_id=${encodeURIComponent(state.selectedWellId)}` : "";
    const data = await getJson(`/api/timeseries?parameter=${encodeURIComponent(parameter)}${wellQuery}`);

    chartTitle.textContent = data.label;
    const labels = data.series.map((row) => row.time_label);
    const values = data.series.map((row) => row.value);

    if (!state.chart) {
        const ctx = document.getElementById("timeseriesChart");
        state.chart = new Chart(ctx, {
            type: "line",
            data: {
                labels,
                datasets: [{
                    label: parameter,
                    data: values,
                    borderColor: "#8f5e25",
                    backgroundColor: "rgba(143, 94, 37, 0.18)",
                    fill: true,
                    tension: 0.25,
                    spanGaps: true,
                    pointRadius: 4
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                scales: {
                    y: {
                        beginAtZero: false
                    }
                }
            }
        });
    } else {
        state.chart.data.labels = labels;
        state.chart.data.datasets[0].label = parameter;
        state.chart.data.datasets[0].data = values;
        state.chart.update();
    }
}

async function initializeDashboard() {
    createMap();
    const metadata = await getJson("/api/metadata");
    state.metadata = metadata;

    if (!metadata.available) {
        setMessage((metadata.errors || ["Unknown startup error."]).join("\n"));
        return;
    }

    populateControls(metadata);
    await loadBorder();

    if (metadata.map_bounds) {
        const [minX, minY, maxX, maxY] = metadata.map_bounds;
        state.map.fitBounds([[minY, minX], [maxY, maxX]], { padding: [20, 20] });
    } else {
        state.map.setView([metadata.map_center.lat, metadata.map_center.lon], 11);
    }

    await loadWellsAndSurface();
    await loadTimeseries();
}

refreshButton.addEventListener("click", async () => {
    state.selectedWellId = null;
    await loadWellsAndSurface();
    await loadTimeseries();
});

parameterSelect.addEventListener("change", async () => {
    state.selectedWellId = null;
    await loadWellsAndSurface();
    await loadTimeseries();
});

timeSelect.addEventListener("change", async () => {
    state.selectedWellId = null;
    await loadWellsAndSurface();
    await loadTimeseries();
});

resolutionSlider.addEventListener("input", () => {
    updateInterpolationControlLabels();
});

powerSlider.addEventListener("input", () => {
    updateInterpolationControlLabels();
});

resolutionSlider.addEventListener("change", async () => {
    updateInterpolationControlLabels();
    const parameter = parameterSelect.value;
    const time = timeSelect.value;
    const settings = getInterpolationSettings();
    selectionInfo.textContent = `Parameter: ${parameter} | Time: ${timeSelect.options[timeSelect.selectedIndex]?.text || "-"} | Resolution: ${settings.resolution} | Power: ${settings.power.toFixed(2)}`;
    await loadInterpolationLayer(true);
});

powerSlider.addEventListener("change", async () => {
    updateInterpolationControlLabels();
    const parameter = parameterSelect.value;
    const time = timeSelect.value;
    const settings = getInterpolationSettings();
    selectionInfo.textContent = `Parameter: ${parameter} | Time: ${timeSelect.options[timeSelect.selectedIndex]?.text || "-"} | Resolution: ${settings.resolution} | Power: ${settings.power.toFixed(2)}`;
    await loadInterpolationLayer(true);
});

resetSeriesButton.addEventListener("click", async () => {
    state.selectedWellId = null;
    await loadTimeseries();
});

initializeDashboard().catch((error) => {
    console.error(error);
    setMessage(`Dashboard startup failed: ${error.message}`);
});
