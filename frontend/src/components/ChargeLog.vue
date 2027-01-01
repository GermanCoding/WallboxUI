<script>
import {defineAsyncComponent} from "vue";
import {session} from "../session.js";
import {
  download,
  formatDuration,
  formatkWh,
  formatMilliAmpere,
  formatValue,
  STOP_REASONS,
  tokenToString
} from "@/utils";

// Table columns which are named differently in the API
const ORDERING_FIELDS = {
  authCard: "tokenName",
  hardwarePowerLimit: "hardwareCurrentLimit",
}

export default {
  components: {
    MeasurementChart: defineAsyncComponent(() => import("./MeasurementChart.vue")),
  },
  data() {
    return {
      exportTokens: null,
      notBefore: null,
      notAfter: null,
      tokens: null,
      exportValid: null,
      loading: true,
      error: null,
      simple_headers: [
        {title: "Verlauf", key: "chart", sortable: false},
        {title: "Startzeit", key: "started"},
        {title: "Ladedauer", key: "duration"},
        {title: "Geladene Energie", key: "chargedEnergy"},
        {title: "RFID-Karte", key: "authCard"},
      ],
      extended_headers: [
        {title: "Verlauf", key: "chart", sortable: false},
        {title: "Startzeit", key: "started"},
        {title: "Endzeit", key: "ended"},
        {title: "Ladedauer", key: "duration"},
        {title: "Zählerstand bei Start", key: "energyMeterAtStart"},
        {title: "Geladene Energie", key: "chargedEnergy"},
        {title: "Maximaler Ladestrom", key: "hardwarePowerLimit"},
        {title: "Beendet durch", key: "stopReason"},
        {title: "RFID-Karte", key: "authCard"},
        {title: "Sitzungs-ID", key: "sessionID"},
        {title: "Wallbox", key: "wallboxSerial"}
      ],
      viewMode: "simple",
      // Only contains the current page
      raw_data: [],
      totalItems: 0,
      // Increased with every request, to detect outdated responses
      requestID: 0,
      wallboxes: [],
      chartDialog: false,
      // The session shown in the dialog
      chartItem: null,
    }
  },
  methods: {
    // Called by the table initially, and whenever the page, the page size or the sorting changes
    fetchSessions({page, itemsPerPage, sortBy}) {
      const requestID = ++this.requestID;
      const params = {};
      if (sortBy.length) {
        params.ordering = sortBy.map(({key, order}) =>
          (order === "desc" ? "-" : "") + (ORDERING_FIELDS[key] ?? key)
        ).join();
      }
      // -1 is "all", which is what we get without a page size
      const paginate = itemsPerPage > 0;
      if (paginate) {
        params.page = page;
        params.page_size = itemsPerPage;
      }
      this.loading = true;
      this.error = null;
      session.sendGetToAPI("charge_sessions/list/", params).then(response => {
        if (requestID !== this.requestID) {
          return;
        }
        this.raw_data = paginate ? response.data.results : response.data;
        this.totalItems = paginate ? response.data.count : response.data.length;
      }).catch(error => {
        console.log(error);
        if (requestID !== this.requestID) {
          return;
        }
        // Don't show the previous page as if it was the requested one
        this.raw_data = [];
        this.error = error;
      }).finally(() => {
        if (requestID === this.requestID) {
          this.loading = false;
        }
      })
    },
    fetch() {
      session.sendGetToAPI("tokens/list/", null).then(response => {
        this.tokens = response.data
      }).catch(error => {
        console.log(error);
        this.error = error;
      }).finally(() => {
      })

      session.sendGetToAPI("wallboxes/list/", null).then(response => {
        this.wallboxes = response.data
      }).catch(error => {
        console.log(error);
        this.error = error;
      }).finally(() => {
      })
    },
    wallboxSerialToProduct(serial) {
      const result = this.wallboxes.find(({box}) => serial === serial);
      if (result) {
        return result.product;
      } else {
        return "Unbekannt";
      }
    },
    exportLogs() {
      if (!this.exportValid) {
        return;
      }
      let exportTokenIDs = null;
      if (this.exportTokens) {
        exportTokenIDs = [];
        let tokens = this.tokens;
        this.exportTokens.forEach(function (tokenName) {
          tokens.forEach(function (token) {
            if (tokenToString(token) == tokenName) {
              exportTokenIDs.push(token.id);
            }
          });
        });
      }
      session.sendGetToAPI("charge_sessions/list/", {
        not_before: this.notBefore,
        not_after: this.notAfter,
        tokens: exportTokenIDs ? exportTokenIDs.join() : null,
      }).then(response => {
        this.error = null;
        let json = response.data;

        let replacer = function (key, value) {
          if (value === null) {
            return '';
          }
          switch (key) {
            case "chargedEnergy": {
              let number = Number(value);
              return number.toLocaleString();
            }
            case "token": {
              return tokenToString(value);
            }
            case "started":
            case "ended": {
              function dateToExcelFormat(date) {
                const year = date.getFullYear();
                const month = padZero(date.getMonth() + 1);
                const day = padZero(date.getDate());
                const hour = padZero(date.getHours());
                const minute = padZero(date.getMinutes());
                const second = padZero(date.getSeconds());

                return `${year}-${month}-${day} ${hour}:${minute}:${second}`;
              }

              function padZero(number) {
                return number < 10 ? '0' + number : number;
              }

              return dateToExcelFormat(new Date(value));
            }
          }
          return value;
        }

        let export_headers = [
          {key: "token", displayName: "RFID Token"},
          {key: "started", displayName: "Beginn"},
          {key: "ended", displayName: "Ende"},
          {key: "chargedEnergy", displayName: "Geladene Energie (Wh)"},
          {key: "wallboxSerial", displayName: "Seriennummer der Wallbox"},
          {key: "wallboxProduct", displayName: "Modell"}
        ];

        for (let i = 0; i < json.length; i++) {
          let element = json[i];
          element['wallboxProduct'] = this.wallboxSerialToProduct(element['wallboxSerial']);
          for (let key in element) {
            if (!export_headers.some(header => header.key === key)) {
              delete element[key];
            }
          }
        }

        if (json.length < 1) {
          this.error = "Export enthält keine Datensätze.";
          return;
        }

        let fields = Object.keys(json[0]);
        let csv = json.map(function (row) {
          return fields.map(function (fieldName) {
            return JSON.stringify(row[fieldName], function (key, value) {
              return replacer(fieldName, value);
            });
          }).join(';')
        })
        csv.unshift(fields.map(rawKey => export_headers.find(key => key.key == rawKey).displayName).join(';'))
        csv = csv.join('\r\n');
        let export_filename = "export";
        if (this.notBefore) {
          export_filename += "__" + this.notBefore;
        }
        if (this.notAfter) {
          export_filename += "__" + this.notAfter;
        }
        if (this.exportTokens && this.exportTokens.length) {
          export_filename += "__" + this.exportTokens;
        }
        export_filename += ".csv";
        download(export_filename, csv, "text/csv;charset=utf-8");
      }).catch(error => {
        console.log(error);
        this.error = error;
      }).finally(() => {
      })
    },
    showChart(item) {
      this.chartItem = item;
      this.chartDialog = true;
    },
    required(v) {
      return !!v || 'Eingabe erforderlich'
    },
  },
  computed: {
    chargeLogItems() {
      let items = [];
      this.raw_data.forEach(function (rawItem) {
        let start = new Date(rawItem.started)
        let end = new Date(rawItem.ended)
        let duration = end - start;
        let token = tokenToString(rawItem.token);
        items.push({
          started: start.toLocaleString(),
          ended: end.toLocaleString(),
          duration: formatDuration(duration),
          hardwarePowerLimit: formatMilliAmpere(rawItem.hardwareCurrentLimit),
          energyMeterAtStart: formatkWh(rawItem.energyMeterAtStart),
          chargedEnergy: formatkWh(rawItem.chargedEnergy),
          stopReason: STOP_REASONS[rawItem.stopReason],
          authCard: token,
          sessionID: rawItem.sessionID,
          wallboxSerial: rawItem.wallboxSerial,
          hasMeasurements: rawItem.hasMeasurements,
          startedRaw: rawItem.started,
          endedRaw: rawItem.ended
        });
      });
      return items;
    },
    headers() {
      if (this.viewMode === "extended") {
        return this.extended_headers;
      } else {
        return this.simple_headers;
      }
    },
    selectableTokens() {
      let selectTokens = [];
      if (this.tokens) {
        this.tokens.forEach(function (token) {
          selectTokens.push(tokenToString(token));
        });
      }
      return selectTokens;
    },
  },
  mounted() {
    this.fetch();
  },
}
</script>

<template>
  <v-container class="fill-height">
    <v-responsive class="align-center fill-height">

      <v-container class="align-center">
        <v-row no-gutters class="justify-end">
          <v-spacer></v-spacer>
          <v-col class="text-right flex-column pa-6">
            <v-btn-toggle
              v-model="viewMode"
              divided
              color="primary"
              mandatory
            >
              <v-btn value="simple">Einfach</v-btn>
              <v-btn value="extended">Erweitert</v-btn>
            </v-btn-toggle>
          </v-col>
        </v-row>
      </v-container>

      <v-data-table-server
        :headers="headers"
        :items="chargeLogItems"
        :items-length="totalItems"
        :loading="loading"
        multi-sort
        item-key="sessionID"
        items-per-page="15"
        item-value="sessionID"
        @update:options="fetchSessions"
      >
        <template v-slot:item.chart="{ item }">
          <span :title="item.hasMeasurements ? 'Ladeverlauf anzeigen' : 'Keine Messdaten für diese Sitzung'">
            <v-btn
              icon="mdi-chart-line"
              variant="text"
              size="small"
              aria-label="Ladeverlauf anzeigen"
              :disabled="!item.hasMeasurements"
              @click="showChart(item)"
            ></v-btn>
          </span>
        </template>
      </v-data-table-server>

      <v-dialog v-model="chartDialog" max-width="1100" :fullscreen="$vuetify.display.smAndDown" scrollable>
        <v-card v-if="chartItem" prepend-icon="mdi-chart-line" title="Ladeverlauf">
          <template v-slot:subtitle>
            <span class="text-wrap">
              {{ chartItem.started }} · {{ chartItem.duration }} · {{ chartItem.chargedEnergy }}
            </span>
          </template>
          <template v-slot:append>
            <v-btn icon="mdi-close" variant="text" aria-label="Schließen" @click="chartDialog = false"></v-btn>
          </template>
          <v-card-text>
            <MeasurementChart
              :serial="chartItem.wallboxSerial"
              :session-id="chartItem.sessionID"
              :start="chartItem.startedRaw"
              :end="chartItem.endedRaw"
            />
          </v-card-text>
        </v-card>
      </v-dialog>

      <v-alert v-if="error"
               color="error"
               icon="$error"
               class="my-12"
               variant="tonal"
               :text="error"
      ></v-alert>

      <v-form v-model="exportValid" class="mt-5" @submit.prevent="exportLogs()">
        <v-row>
          <v-col class="text-h4" cols="12">Export</v-col>
        </v-row>
        <v-row>
          <v-col class="min-size-date" cols="auto">
            <v-tooltip
              location="top"
              text="Führende Nullen sind nicht erforderlich, andere Zeitformate (z.B. 2024-1-2) funktionieren ebenfalls. Leer für beliebiges Datum."
              open-delay="1500"
              :open-on-click=false
              :open-on-focus=false
              :open-on-hover=true
              close-delay="200"
              :close-on-back=true
              :close-on-content-click=false
            >
              <template v-slot:activator="{ props }">
                <v-text-field v-model="notBefore" label="Von" placeholder="dd.mm.yyyy" persistent-placeholder
                              hint="dd.mm.yyyy" v-bind="props"></v-text-field>
              </template>
            </v-tooltip>
          </v-col>
          <v-col class="min-size-date" cols="auto">
            <v-tooltip
              location="top"
              text="Führende Nullen sind nicht erforderlich, andere Zeitformate (z.B. 2024-1-2) funktionieren ebenfalls. Leer für beliebiges Datum."
              open-delay="1500"
              :open-on-click=false
              :open-on-focus=false
              :open-on-hover=true
              close-delay="200"
              :close-on-back=true
              :close-on-content-click=false
            >
              <template v-slot:activator="{ props }">
                <v-text-field v-model="notAfter" label="Bis" placeholder="dd.mm.yyyy" persistent-placeholder
                              hint="dd.mm.yyyy" v-bind="props"></v-text-field>
              </template>
            </v-tooltip>
          </v-col>
          <v-col class="min-size-tokens">
            <v-combobox
              v-model="exportTokens"
              :items="selectableTokens"
              label="Nur folgende RFID Tokens"
              hint="Leer für alle"
              persistent-hint
              multiple
            ></v-combobox>
          </v-col>
          <v-col cols="auto">
            <v-btn type="submit">Export (CSV)</v-btn>
          </v-col>
        </v-row>
      </v-form>
    </v-responsive>
  </v-container>
</template>

<script setup>
//
</script>

<style scoped>
.min-size-date {
  min-width: 150px;
}

.min-size-tokens {
  min-width: 300px;
}
</style>
