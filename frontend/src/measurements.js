import {reactive, watch} from "vue";

// Lines are interrupted if there are no measurements for this long (e.g. because the backend was offline).
// The backend stores a measurement at least every 10 minutes: Every 5 minutes while nothing changes, plus up to
// 5 minutes until the next one is taken.
const MAX_GAP = 11 * 60 * 1000;

const PHASES = [1, 2, 3].map(phase => ({key: "phase" + phase, title: "Phase " + phase}));

// Everything that can be displayed. Each metric has its own unit and therefore gets its own chart.
export const METRICS = [
  {
    key: "power", title: "Leistung", unit: "kW", digits: 2, icon: "mdi-flash",
    lines: [{key: "total", title: "Gesamt"}, ...PHASES],
    hint: "Die Wallbox misst nur die Gesamtleistung. Die Leistung der einzelnen Phasen ist anhand von Spannung und Strom berechnet.",
  },
  {key: "current", title: "Strom", unit: "A", digits: 2, icon: "mdi-current-ac", lines: PHASES},
  {key: "voltage", title: "Spannung", unit: "V", digits: 0, icon: "mdi-sine-wave", lines: PHASES, zoom: true},
];

// What is shown if the user didn't choose anything else
const DEFAULT_SETTINGS = {
  metrics: ["power"],
  lines: {
    power: ["total"],
    current: ["phase1", "phase2", "phase3"],
    voltage: ["phase1", "phase2", "phase3"],
  },
};

const STORAGE_KEY = "chart_settings";

function loadSettings() {
  let stored = null;
  try {
    stored = JSON.parse(localStorage.getItem(STORAGE_KEY));
  } catch (error) {
    console.log(error);
  }
  // Only accept known keys, the available options may have changed since
  const pick = (values, available, fallback) =>
    Array.isArray(values) ? available.map(item => item.key).filter(key => values.includes(key)) : [...fallback];
  const settings = {metrics: pick(stored?.metrics, METRICS, DEFAULT_SETTINGS.metrics), lines: {}};
  if (settings.metrics.length < 1) {
    settings.metrics = [...DEFAULT_SETTINGS.metrics];
  }
  METRICS.forEach(metric => {
    settings.lines[metric.key] = pick(stored?.lines?.[metric.key], metric.lines, DEFAULT_SETTINGS.lines[metric.key]);
  });
  return settings;
}

export const chartSettings = reactive(loadSettings());
watch(chartSettings, settings => localStorage.setItem(STORAGE_KEY, JSON.stringify(settings)));

/**
 * Converts measurements of the API to chart points ({x: milliseconds, y: value}) per metric and line.
 * A point without value is inserted wherever the line must be interrupted.
 */
export function toPoints(measurements) {
  const result = {};
  METRICS.forEach(metric => {
    result[metric.key] = {};
    metric.lines.forEach(line => result[metric.key][line.key] = []);
  });
  const add = (x, metric, line, y) => result[metric][line].push({x, y});

  let previous = null;
  measurements.forEach(measurement => {
    const x = new Date(measurement.timestamp).getTime();
    if (previous !== null && x - previous > MAX_GAP) {
      METRICS.forEach(metric => metric.lines.forEach(line => add((previous + x) / 2, metric.key, line.key, null)));
    }
    previous = x;

    // Voltage * current is the apparent power, which is larger than the (effective) power reported by the wallbox.
    // But it tells us how the reported power is distributed between the phases.
    const apparent = PHASES.map(({key}) => measurement[key + "_voltage"] * measurement[key + "_current"]);
    const apparentTotal = apparent.reduce((a, b) => a + b, 0);
    const total = measurement.power / 1e6;
    add(x, "power", "total", total);
    PHASES.forEach(({key}, i) => {
      add(x, "power", key, apparentTotal > 0 ? total * apparent[i] / apparentTotal : 0);
      add(x, "current", key, measurement[key + "_current"] / 1000);
      add(x, "voltage", key, measurement[key + "_voltage"]);
    });
  });
  return result;
}

/** A single point without neighbours can't form a line, so it must be drawn as a dot. */
export function isIsolated(points, index) {
  const missing = point => point === undefined || point.y === null;
  return missing(points[index - 1]) && missing(points[index + 1]);
}

const MINUTE = 1;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;
const TICK_STEPS = [MINUTE, 2 * MINUTE, 5 * MINUTE, 10 * MINUTE, 15 * MINUTE, 30 * MINUTE,
  HOUR, 2 * HOUR, 3 * HOUR, 6 * HOUR, 12 * HOUR, DAY, 2 * DAY, 7 * DAY, 14 * DAY, 28 * DAY];

/** Round local times between min and max (milliseconds), at most maxTicks. */
export function timeTicks(min, max, maxTicks) {
  const minutes = (max - min) / 60000;
  const step = TICK_STEPS.find(step => minutes / step <= Math.max(maxTicks - 1, 1))
    ?? Math.ceil(minutes / DAY / maxTicks) * DAY;
  const start = new Date(min);
  const ticks = [];
  for (let i = 0; ; i++) {
    // Let Date do the math, as not all days have 24 hours
    const time = new Date(start.getFullYear(), start.getMonth(), start.getDate(), 0, i * step).getTime();
    if (time > max) {
      return ticks;
    }
    if (time >= min && !(time <= ticks[ticks.length - 1])) {
      ticks.push(time);
    }
  }
}
