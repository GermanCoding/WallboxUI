<script>
import {Line} from "vue-chartjs";
import {Chart, LinearScale, LineElement, PointElement, Tooltip} from "chart.js";
import {session} from "../session.js";
import {chartSettings, isIsolated, METRICS, timeTicks, toPoints} from "@/measurements";

// Draws a vertical line at the time the tooltip belongs to
const crosshair = {
  id: "crosshair",
  afterDatasetsDraw(chart, args, options) {
    const active = chart.tooltip?.getActiveElements() ?? [];
    if (active.length < 1) {
      return;
    }
    const {ctx, chartArea} = chart;
    const x = active[0].element.x;
    ctx.save();
    ctx.beginPath();
    ctx.moveTo(x, chartArea.top);
    ctx.lineTo(x, chartArea.bottom);
    ctx.lineWidth = 1;
    ctx.strokeStyle = options.color;
    ctx.stroke();
    ctx.restore();
  },
};

Chart.register(LinearScale, LineElement, PointElement, Tooltip, crosshair);

const COLORS = {
  light: {
    total: "#191919", phase1: "#257de0", phase2: "#d9541e", phase3: "#009478",
    text: "#666666", grid: "#e7e7e7", axis: "#c2c2c2"
  },
  dark: {
    total: "#efefef", phase1: "#338ced", phase2: "#e76624", phase3: "#00a888",
    text: "#b0b0b0", grid: "#383838", axis: "#5a5a5a"
  },
};
// Phases often have (nearly) the same values. Lines with larger gaps are drawn on top, so all of them remain visible.
const DASHES = {total: [], phase1: [], phase2: [8, 5], phase3: [2, 5]};
const DRAW_ORDER = {phase3: 1, phase2: 2, phase1: 3, total: 4};
// Same for all charts, such that their time axes are aligned
const Y_AXIS_WIDTH = 56;
// Don't zoom in further than this
const MIN_ZOOM_SPAN = 10;
// Start and end zoomed axes at a multiple of this
const ZOOM_STEP = 5;

export default {
  components: {Line},
  props: {
    serial: {type: String, required: true},
    sessionId: {type: Number, required: true},
    // Session start
    start: {type: String, default: null},
    // Session end, null if it is still running
    end: {type: String, default: null},
    // Measurements are reloaded whenever this changes
    refreshKey: {type: String, default: null},
  },
  data() {
    return {
      METRICS,
      settings: chartSettings,
      loading: false,
      error: null,
      // null until loaded
      points: null,
      loadedAt: null,
      requestCounter: 0,
    }
  },
  methods: {
    fetch() {
      // Ignore late responses if another session was selected in the meantime
      const request = ++this.requestCounter;
      this.loading = true;
      session.sendGetToAPI(`measurements/${encodeURIComponent(this.serial)}/${this.sessionId}/`, null).then(response => {
        if (request !== this.requestCounter) {
          return;
        }
        this.error = null;
        this.loadedAt = Date.now();
        this.points = Object.freeze(toPoints(response.data));
      }).catch(error => {
        console.log(error);
        if (request === this.requestCounter) {
          this.error = error;
        }
      }).finally(() => {
        if (request === this.requestCounter) {
          this.loading = false;
        }
      });
    },
    isVisible(metric, line) {
      return this.settings.lines[metric.key].includes(line.key);
    },
    toggleLine(metric, line) {
      const visible = this.settings.lines[metric.key];
      this.settings.lines[metric.key] = this.isVisible(metric, line)
        ? visible.filter(key => key !== line.key)
        : [...visible, line.key];
    },
    dash(line) {
      return DASHES[line.key].join(" ");
    },
    formatTick(time, multipleDays) {
      const date = new Date(time);
      const clock = date.toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"});
      return multipleDays ? [clock, date.toLocaleDateString([], {day: "2-digit", month: "2-digit"})] : clock;
    },
    chartData(metric) {
      return {
        datasets: metric.lines.filter(line => this.isVisible(metric, line)).map(line => {
          const points = this.points[metric.key][line.key];
          const color = this.colors[line.key];
          return {
            label: line.title,
            data: points,
            order: DRAW_ORDER[line.key],
            borderColor: color,
            backgroundColor: color,
            borderDash: DASHES[line.key],
            borderWidth: 2,
            pointRadius: context => isIsolated(points, context.dataIndex) ? 3 : 0,
            pointHoverRadius: 4,
          };
        }),
      };
    },
    zoomRange(metric) {
      let min = Infinity;
      let max = -Infinity;
      metric.lines.filter(line => this.isVisible(metric, line)).forEach(line => {
        this.points[metric.key][line.key].forEach(({y}) => {
          if (y !== null) {
            min = Math.min(min, y);
            max = Math.max(max, y);
          }
        });
      });
      if (min > max) {
        return {};
      }
      const padding = Math.max(1, (MIN_ZOOM_SPAN - (max - min)) / 2);
      return {
        min: Math.max(0, Math.floor((min - padding) / ZOOM_STEP) * ZOOM_STEP),
        max: Math.ceil((max + padding) / ZOOM_STEP) * ZOOM_STEP,
      };
    },
    chartOptions(metric) {
      const {min, max} = this.timeRange;
      const colors = this.colors;
      const formatTick = this.formatTick;
      const multipleDays = new Date(min).toDateString() !== new Date(max).toDateString();
      const format = value => value.toLocaleString([], {maximumFractionDigits: metric.digits});
      return {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        // All lines at the time closest to the cursor
        interaction: {mode: "index", axis: "x", intersect: false},
        scales: {
          x: {
            type: "linear",
            min, max,
            grid: {display: false},
            border: {color: colors.axis},
            ticks: {
              color: colors.text,
              maxRotation: 0,
              autoSkip: false,
              callback: value => formatTick(value, multipleDays),
            },
            afterBuildTicks(axis) {
              axis.ticks = timeTicks(min, max, Math.max(2, Math.floor(axis.width / 70))).map(value => ({value}));
            },
          },
          y: {
            ...(metric.zoom ? this.zoomRange(metric) : {beginAtZero: true, suggestedMax: 1}),
            grid: {color: colors.grid},
            border: {display: false},
            ticks: {color: colors.text, maxTicksLimit: 6, callback: format},
            afterFit(axis) {
              axis.width = Y_AXIS_WIDTH;
            },
          },
        },
        plugins: {
          crosshair: {color: colors.axis},
          tooltip: {
            // Datasets are drawn in reverse, but should be listed like the buttons
            itemSort: (a, b) => a.datasetIndex - b.datasetIndex,
            callbacks: {
              title: items => items.length ? new Date(items[0].parsed.x).toLocaleString() : "",
              label: item => ` ${item.dataset.label}: ${format(item.parsed.y)} ${metric.unit}`,
            },
          },
        },
      };
    },
  },
  computed: {
    colors() {
      return this.$vuetify.theme.current.dark ? COLORS.dark : COLORS.light;
    },
    hasData() {
      return this.points !== null && this.points.power.total.length > 0;
    },
    visibleMetrics() {
      return METRICS.filter(metric => this.settings.metrics.includes(metric.key));
    },
    // Always covers the whole session, even if parts of it were not recorded
    timeRange() {
      const recorded = this.points.power.total;
      const first = recorded[0].x;
      const last = recorded[recorded.length - 1].x;
      // The clocks of wallbox and server may differ, never cut off measurements because of that
      const min = this.start ? Math.min(new Date(this.start).getTime(), first) : first;
      const max = Math.max(this.end ? new Date(this.end).getTime() : this.loadedAt, last);
      return {min, max: Math.max(max, min + 60 * 1000)};
    },
    charts() {
      if (!this.hasData) {
        return [];
      }
      return this.visibleMetrics.map(metric => ({
        metric,
        data: this.chartData(metric),
        options: this.chartOptions(metric),
      }));
    },
  },
  created() {
    this.$watch(() => [this.serial, this.sessionId], () => {
      this.points = null;
      this.error = null;
    });
    this.$watch(() => [this.serial, this.sessionId, this.end, this.refreshKey], this.fetch);
    this.fetch();
  },
}
</script>

<template>
  <div>
    <v-alert v-if="error"
             color="error"
             icon="$error"
             class="mb-4"
             variant="tonal"
             :text="String(error)"
    ></v-alert>

    <div v-if="points === null && loading" class="text-center py-12">
      <v-progress-circular indeterminate color="primary"></v-progress-circular>
    </div>
    <div v-else-if="points !== null && !hasData" class="text-center text-medium-emphasis py-12">
      Keine Messdaten für diese Sitzung
    </div>
    <template v-else-if="hasData">
      <v-btn-toggle
        v-model="settings.metrics"
        multiple
        mandatory
        divided
        density="comfortable"
        variant="outlined"
        color="primary"
        aria-label="Angezeigte Messwerte"
      >
        <v-btn v-for="metric in METRICS" :key="metric.key" :value="metric.key" :prepend-icon="metric.icon"
               size="small">
          {{ metric.title }}
        </v-btn>
      </v-btn-toggle>

      <section v-for="{metric, data, options} in charts" :key="metric.key" class="mt-6">
        <div class="d-flex flex-wrap align-center ga-1">
          <h3 class="text-body-large font-weight-bold mr-3">
            {{ metric.title }} ({{ metric.unit }})
            <v-icon v-if="metric.hint" icon="mdi-information-outline" size="x-small" :title="metric.hint"></v-icon>
          </h3>
          <v-btn v-for="line in metric.lines" :key="line.key"
                 size="small"
                 variant="text"
                 class="text-none"
                 :class="{'line-hidden': !isVisible(metric, line)}"
                 :aria-pressed="isVisible(metric, line)"
                 :title="isVisible(metric, line) ? 'Ausblenden' : 'Einblenden'"
                 @click="toggleLine(metric, line)"
          >
            <svg width="26" height="4" class="mr-2" aria-hidden="true">
              <line x1="0" y1="2" x2="26" y2="2" stroke-width="3" :stroke="colors[line.key]"
                    :stroke-dasharray="dash(line)"/>
            </svg>
            {{ line.title }}
          </v-btn>
        </div>
        <div class="chart">
          <Line :data="data" :options="options" :aria-label="metric.title + ' im Verlauf der Ladesitzung'"/>
        </div>
      </section>
    </template>
  </div>
</template>

<style scoped>
.chart {
  position: relative;
  height: 260px;
}

.line-hidden {
  opacity: 0.5;
  text-decoration: line-through;
}
</style>
