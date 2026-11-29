/*
 * Cold-Room Guardian - ESP32 firmware (Wokwi simulation and real hardware)
 * Team 7ARA YAGHORT, TSYP14 IEEE IAS Challenge.
 *
 * Based on the team's Wokwi sketch (https://wokwi.com/projects/481942461544158209): pins, the
 * event rules and the serial CSV come from it. This version adds a 4th DS18B20 (ambient, T_out),
 * WiFi + MQTT following docs/interfaces.md (v1.2), NTP time, a TWIN mode (digital twin in the
 * loop) and a staggered-restart relay output.
 *
 * Contract (docs/interfaces.md):
 *   publishes  {prefix}/guardian/data    one CSV row as JSON, every 10 s (and at once on an event;
 *                                        TWIN mode: at most 1/s, see TWIN_DATA_MIN_MS)
 *              {prefix}/guardian/events  one message per event
 *   subscribes {prefix}/twin/sensors     TWIN mode only
 * Serial: CSV "timestamp,T_room,T_evap,T_cond,door_open,current_A,compressor_on,mains_ok,event,T_out".
 * Lines starting with '#' are log lines, not CSV.
 *
 * Every constant below carries its source, or is labelled ASSUMPTION or choice.
 * No secrets: the WiFi network is the public Wokwi simulator network and the broker is public.
 */
#include <WiFi.h>
#include <time.h>
#include <math.h>
#include <string.h>
#include "esp_timer.h"
#if __has_include("esp_random.h")
#include "esp_random.h"                  // esp_random(), newer ESP-IDF
#else
#include "esp_system.h"                  // esp_random(), older ESP-IDF
#endif
#include <OneWire.h>
#include <DallasTemperature.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>

// =============================== build options ===============================
// Sensor source, define exactly one:
//   SENSOR_MODE_REAL  DS18B20 probes, switches and current input (Wokwi parts or real hardware)
//   SENSOR_MODE_TWIN  readings come from the digital twin on {prefix}/twin/sensors
#define SENSOR_MODE_REAL
// #define SENSOR_MODE_TWIN

// Current input in REAL mode, define exactly one:
//   CURRENT_INPUT_POT     Wokwi potentiometer, DC level 0-3.3 V read as 0-5 A (team's sketch)
//   CURRENT_INPUT_SCT013  SCT-013 clamp on a mid-rail bias, AC RMS over CURRENT_WINDOW_MS
#define CURRENT_INPUT_POT
// #define CURRENT_INPUT_SCT013

#if defined(SENSOR_MODE_REAL) == defined(SENSOR_MODE_TWIN)
#error "Define exactly one of SENSOR_MODE_REAL and SENSOR_MODE_TWIN"
#endif
#if defined(CURRENT_INPUT_POT) == defined(CURRENT_INPUT_SCT013)
#error "Define exactly one of CURRENT_INPUT_POT and CURRENT_INPUT_SCT013"
#endif

// =============================== room identity ===============================
#define ROOM_ID "room-1"          // contract room id (docs/interfaces.md 2.2 example)
// Position of this room in the restart sequence: room i waits i x RESTART_STEP_S after the mains
// return (same convention as coldroom.restart). Choice: 1, so the Wokwi demo shows a delay.
#define ROOM_INDEX 1

// =================================== pins ====================================
#define PIN_ONEWIRE 4             // team's sketch: DS18B20 bus on GPIO4, 4.7 kOhm pull-up
#define PIN_DOOR 15               // team's sketch: door switch, HIGH = open
#define PIN_MAINS 16              // team's sketch: mains sense, HIGH = 230 V present
#define PIN_CURRENT 34            // team's sketch: compressor current (ADC1, input only)
#define PIN_RELAY 26              // choice: free output GPIO; the LED stands for the
                                  // compressor-enable relay (staggered restart)

// ============================ network (no secrets) ============================
#define WIFI_SSID "Wokwi-GUEST"   // public Wokwi simulator network, empty password
#define WIFI_PASSWORD ""
#define WIFI_CHANNEL 6            // Wokwi docs: Wokwi-GUEST is on channel 6 (skips the scan)
#define MQTT_HOST "broker.hivemq.com"  // docs/interfaces.md 2: demo broker
#define MQTT_PORT 1883                 // docs/interfaces.md 2
#define MQTT_PREFIX "coldroom/7ara"    // docs/interfaces.md 2: default topic prefix
#define NTP_SERVER "pool.ntp.org"      // choice: public NTP pool
#define TZ_OFFSET_S 3600          // Tunisia: CET = UTC+1 all year, no daylight saving time
#define TZ_DST_S 0

// =================================== timing ==================================
#define SAMPLE_PERIOD_S 10        // docs/interfaces.md 1: one row every 10 s
#define DS18B20_CONV_MS 750       // DS18B20 datasheet: 12-bit conversion time, max 750 ms
#define CURRENT_WINDOW_MS 200     // task brief: SCT-013 RMS over 200 ms (10 cycles at 50 Hz)
#define CURRENT_SAMPLE_US 500     // choice: up to 2 kHz, i.e. 40 samples per 50 Hz cycle
#define DEBOUNCE_MS 50            // ASSUMPTION: switch and reed contacts settle within 50 ms
#define WIFI_RETRY_MS 10000       // choice: WiFi reconnect attempt every 10 s
#define MQTT_BACKOFF_MIN_MS 1000  // choice: reconnect backoff 1 s doubling up to 30 s,
#define MQTT_BACKOFF_MAX_MS 30000 //         same range as scripts/twin_publisher.py
#define MQTT_SOCKET_TIMEOUT_S 5   // choice: bounds the one blocking call (MQTT connect)
#define MQTT_BUFFER_BYTES 512     // choice: data frame is about 260 bytes (PubSubClient default 256)
#define TWIN_WAIT_LOG_MS 30000    // choice: "waiting for twin" log period in TWIN mode
// Design choice: in TWIN mode guardian/data goes out at most once per second of real time (a
// frame that carries an event always goes out). The rules, relay and serial CSV still run on
// every twin frame. The Python side takes its sampling step from the data (io: median step).
#define TWIN_DATA_MIN_MS 1000

// ================================ event rules ================================
// spec: thermostat band 2-4 degC, set point 3 +- 1 (ROOM.T_set); SOURCE.md's 4 is the band's
// upper edge
#define SETPOINT_C 3.0
#define NO_COOLING_MARGIN_C 2.0   // docs/interfaces.md 2.3, AlertConfig.no_cooling_margin_C
#define NO_COOLING_S 600          // docs/interfaces.md 2.3, AlertConfig.no_cooling_s (10 min)
#define DOOR_ALARM_S 120          // docs/interfaces.md 2.3, AlertConfig.door_alarm_s (2 min)
#define COMPRESSOR_ON_A 0.5       // docs/interfaces.md 1: compressor_on if current > 0.5 A
// Defrost exclusion, mirrors coldroom.alerts (_Builder.defrost / no_cooling):
#define DEFROST_EVAP_ABOVE_C 1.0  // AlertConfig.defrost_evap_above_C (ASSUMPTION there)
#define DEFROST_MAX_S (30 * 60)   // AlertConfig.defrost_max_min = V2Params.defrost_min 20 min
                                  // + 10 min drip time (both ASSUMPTIONS there)

// ============================= staggered restart =============================
#define RESTART_STEP_S 60         // RestartParams.delay_s (ASSUMPTION there: 60 s per room)
#define RESTART_DELAY_S (ROOM_INDEX * RESTART_STEP_S)
#define MIN_OFF_S 180             // V2Params.min_off_s (ASSUMPTION there: 3-min anti-short-cycle)

// =============================== current input ===============================
#define ADC_FULL_SCALE 4095.0     // ESP32 ADC, 12 bits
#define POT_MAX_A 5.0             // team's sketch: potentiometer 0-5 A
#define SCT013_A_PER_V 5.0        // SCT-013-005 datasheet: 5 A gives 1 V (built-in burden)

// =============================== probe handling ==============================
#define N_PROBES 4                // room, evaporator, condenser, ambient (ruling R3: 4th probe)
// Optional fixed probe addresses, order room, evap, cond, out (paste them from the boot log).
// All zero = automatic: probes sorted by ascending serial number.
static const uint8_t PROBE_ADDR[N_PROBES][8] = {{0}, {0}, {0}, {0}};
static const char *PROBE_NAME[N_PROBES] = {"T_room", "T_evap", "T_cond", "T_out"};

// ================================== types ====================================
struct Sample {
  char ts[24];        // timestamp text: ISO 8601, or seconds since boot before NTP sync
  double t_s;         // logic clock (s): uptime in REAL mode, twin time in TWIN mode
  float T_room, T_evap, T_cond, T_out;
  bool has_T_out;
  int door_open, mains_ok;
  float current_A;
};

struct EventState {   // event rules (same in both modes)
  bool init;
  int prevMains, prevDoor;
  double doorSince;
  bool doorAlarmSent;
  bool defrostLike;
  double defrostSince;
  bool noCooling;
  double noCoolingSince;
  bool noCoolingSent;
};

struct RelayState {   // staggered restart output
  bool init, closed;
  int prevMains;
  double openedAt, mainsBackAt;
};

struct Debounced {
  uint8_t pin;
  int stable, last;
  uint32_t changedAt;
};

struct CurrentMeter {
  uint32_t n;
  double sum, sum2;
  int64_t windowStartUs, lastUs;
  float amps;
};

// ================================== globals ==================================
WiFiClient net;
PubSubClient mqtt(net);
char topicData[64], topicEvents[64], topicTwin[64], clientId[40];
uint32_t lastWifiTry = 0, lastMqttTry = 0, mqttBackoff = MQTT_BACKOFF_MIN_MS;
bool mqttWasConnected = false;
bool dataSentOnce = false;
uint32_t lastDataAt = 0;           // millis() of the last guardian/data publish

EventState ev = {};
RelayState relay = {};

#ifdef SENSOR_MODE_REAL
OneWire oneWire(PIN_ONEWIRE);
DallasTemperature probes(&oneWire);
DeviceAddress probeAddr[N_PROBES];
bool probeFound[N_PROBES] = {false, false, false, false};
float lastTemp[N_PROBES] = {DEVICE_DISCONNECTED_C, DEVICE_DISCONNECTED_C,
                            DEVICE_DISCONNECTED_C, DEVICE_DISCONNECTED_C};
uint32_t convRequestedAt = 0, lastSampleAt = 0;
Debounced door = {PIN_DOOR, 0, 0, 0};
Debounced mains = {PIN_MAINS, 0, 0, 0};
CurrentMeter meter = {};
#else
Sample twinSample;
volatile bool twinPending = false;
double lastTwinT = -1.0;
uint32_t lastTwinAt = 0, lastWaitLog = 0;
#endif

// ================================= helpers ===================================
double uptimeS() { return esp_timer_get_time() / 1e6; }

void logLine(const char *msg) {
  Serial.print("# ");
  Serial.println(msg);
}

void makeTimestamp(char *out, size_t n) {
  struct tm now;
  if (getLocalTime(&now, 0)) {           // 0 ms: do not wait for NTP
    strftime(out, n, "%Y-%m-%dT%H:%M:%S", &now);
  } else {                               // contract: seconds since boot before NTP sync
    snprintf(out, n, "%llu", (unsigned long long)(esp_timer_get_time() / 1000000LL));
  }
}

// "YYYY-MM-DDTHH:MM:SS" to seconds since 1970 (days-from-civil algorithm, H. Hinnant).
bool isoToSeconds(const char *s, double &out) {
  int Y, M, D, h, m, sec;
  if (sscanf(s, "%4d-%2d-%2dT%2d:%2d:%2d", &Y, &M, &D, &h, &m, &sec) != 6) return false;
  Y -= M <= 2;
  long era = (Y >= 0 ? Y : Y - 399) / 400;
  long yoe = Y - era * 400;
  long doy = (153L * (M + (M > 2 ? -3 : 9)) + 2) / 5 + D - 1;
  long doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
  long days = era * 146097L + doe - 719468L;
  out = days * 86400.0 + h * 3600.0 + m * 60.0 + sec;
  return true;
}

void addEvent(char *events, size_t n, const char *name) {
  if (events[0] != '\0') strncat(events, "|", n - strlen(events) - 1);
  strncat(events, name, n - strlen(events) - 1);
}

// ================================ MQTT output ================================
void publishEvent(const Sample &s, const char *name) {
  if (!mqtt.connected()) return;
  JsonDocument doc;
  doc["room"] = ROOM_ID;
  doc["timestamp"] = s.ts;
  doc["event"] = name;
  doc["T_room"] = serialized(String(s.T_room, 3));
  char buf[160];
  size_t len = serializeJson(doc, buf, sizeof(buf));
  mqtt.publish(topicEvents, (const uint8_t *)buf, len, false);
}

void publishData(const Sample &s, int compressorOn, const char *events) {
  if (!mqtt.connected()) return;
  JsonDocument doc;
  doc["room"] = ROOM_ID;
  doc["timestamp"] = s.ts;
  doc["T_room"] = serialized(String(s.T_room, 3));
  doc["T_evap"] = serialized(String(s.T_evap, 3));
  doc["T_cond"] = serialized(String(s.T_cond, 3));
  doc["door_open"] = s.door_open;
  doc["current_A"] = serialized(String(s.current_A, 3));
  doc["compressor_on"] = compressorOn;
  doc["mains_ok"] = s.mains_ok;
  doc["event"] = events;
  if (s.has_T_out) doc["T_out"] = serialized(String(s.T_out, 3));   // optional (v1.2)
  char buf[MQTT_BUFFER_BYTES];
  size_t len = serializeJson(doc, buf, sizeof(buf));
  mqtt.publish(topicData, (const uint8_t *)buf, len, false);
}

void printCsv(const Sample &s, int compressorOn, const char *events) {
  char line[200];
  char tout[16] = "";
  if (s.has_T_out) snprintf(tout, sizeof(tout), "%.3f", s.T_out);
  snprintf(line, sizeof(line), "%s,%.3f,%.3f,%.3f,%d,%.3f,%d,%d,%s,%s", s.ts, s.T_room,
           s.T_evap, s.T_cond, s.door_open, s.current_A, compressorOn, s.mains_ok, events, tout);
  Serial.println(line);
}

// Whether this sample goes out on guardian/data.
//   REAL: always, except before the room probe has given a valid reading (no -127 degC frames).
//   TWIN: at most once per TWIN_DATA_MIN_MS of real time; a frame with an event always goes out.
bool dataDue(bool hasEvent) {
#ifdef SENSOR_MODE_REAL
  (void)hasEvent;
  if (lastTemp[0] == DEVICE_DISCONNECTED_C) {
    logLine("no valid T_room reading yet, guardian/data skipped");
    return false;
  }
  return true;
#else
  return hasEvent || !dataSentOnce || millis() - lastDataAt >= TWIN_DATA_MIN_MS;
#endif
}

// ================================ event logic ================================
// Same rules in both modes, on the sample clock s.t_s:
//   power_cut / power_back  mains_ok edges
//   door_open               door rising edge; door_alarm once per opening after DOOR_ALARM_S
//   no_cooling              mains on, compressor off, T_room > SETPOINT_C + margin for
//                           NO_COOLING_S; a defrost-like state (T_evap > T_room + 1 degC) is
//                           excused for at most DEFROST_MAX_S, so a stuck heater still fires.
void processSample(const Sample &s) {
  char events[64] = "";
  const double t = s.t_s;
  const int compressorOn = (s.mains_ok && s.current_A > COMPRESSOR_ON_A) ? 1 : 0;

  if (!ev.init) {                        // no edge events on the first sample after boot
    ev.init = true;
    ev.prevMains = s.mains_ok;
    ev.prevDoor = s.door_open;
    ev.doorSince = t;
    ev.doorAlarmSent = false;
    ev.defrostLike = false;
    ev.noCooling = false;
  }
  if (ev.prevMains && !s.mains_ok) addEvent(events, sizeof(events), "power_cut");
  if (!ev.prevMains && s.mains_ok) addEvent(events, sizeof(events), "power_back");
  if (!ev.prevDoor && s.door_open) {
    addEvent(events, sizeof(events), "door_open");
    ev.doorSince = t;
    ev.doorAlarmSent = false;
  }
  if (s.door_open && !ev.doorAlarmSent && t - ev.doorSince >= DOOR_ALARM_S) {
    addEvent(events, sizeof(events), "door_alarm");
    ev.doorAlarmSent = true;
  }

  const bool like = s.T_evap > s.T_room + DEFROST_EVAP_ABOVE_C;
  if (like && !ev.defrostLike) ev.defrostSince = t;
  ev.defrostLike = like;
  const bool excused = like && (t - ev.defrostSince < DEFROST_MAX_S);
  const bool flag = s.mains_ok && !compressorOn &&
                    s.T_room > SETPOINT_C + NO_COOLING_MARGIN_C && !excused;
  if (flag && !ev.noCooling) {
    ev.noCoolingSince = t;
    ev.noCoolingSent = false;
  }
  ev.noCooling = flag;
  if (flag && !ev.noCoolingSent && t - ev.noCoolingSince >= NO_COOLING_S) {
    addEvent(events, sizeof(events), "no_cooling");
    ev.noCoolingSent = true;
  }
  ev.prevMains = s.mains_ok;
  ev.prevDoor = s.door_open;

  printCsv(s, compressorOn, events);
  if (dataDue(events[0] != '\0')) {
    publishData(s, compressorOn, events);
    dataSentOnce = true;
    lastDataAt = millis();
  }
  if (events[0] != '\0') {               // one guardian/events message per event
    char copy[64];
    strncpy(copy, events, sizeof(copy));
    for (char *name = strtok(copy, "|"); name != NULL; name = strtok(NULL, "|")) {
      publishEvent(s, name);
    }
  }
}

// ============================= staggered restart =============================
// The relay enables the compressor circuit; the room thermostat still cycles the compressor.
// After the mains return the relay closes only when (a) RESTART_DELAY_S have passed since the
// return (rooms restart one after the other) and (b) MIN_OFF_S have passed since the relay opened
// (anti-short-cycle). Boot counts as a mains return with the compressor just stopped.
void relayUpdate(double t, int mainsOk) {
  if (!relay.init) {
    relay.init = true;
    relay.closed = false;
    relay.prevMains = mainsOk;
    relay.openedAt = t;
    relay.mainsBackAt = t;
  }
  if (mainsOk && !relay.prevMains) relay.mainsBackAt = t;
  relay.prevMains = mainsOk;
  if (!mainsOk) {
    if (relay.closed) {
      relay.closed = false;
      relay.openedAt = t;
      logLine("relay open (mains lost)");
    }
  } else if (!relay.closed && t - relay.mainsBackAt >= RESTART_DELAY_S &&
             t - relay.openedAt >= MIN_OFF_S) {
    relay.closed = true;
    logLine("relay closed (staggered restart)");
  }
  digitalWrite(PIN_RELAY, relay.closed ? HIGH : LOW);
}

// ================================ network ====================================
void onMqttMessage(char *topic, byte *payload, unsigned int length);

void networkService() {
  if (WiFi.status() != WL_CONNECTED) {
    if (millis() - lastWifiTry >= WIFI_RETRY_MS) {
      lastWifiTry = millis();
      WiFi.reconnect();
      logLine("WiFi reconnecting");
    }
    return;
  }
  if (mqtt.connected()) {
    mqtt.loop();
    return;
  }
  if (mqttWasConnected) {
    mqttWasConnected = false;
    logLine("MQTT connection lost");
  }
  if (millis() - lastMqttTry < mqttBackoff) return;
  lastMqttTry = millis();
  if (mqtt.connect(clientId)) {
    mqttWasConnected = true;
    mqttBackoff = MQTT_BACKOFF_MIN_MS;
    logLine("MQTT connected");
#ifdef SENSOR_MODE_TWIN
    mqtt.subscribe(topicTwin, 0);
    logLine(topicTwin);
#endif
  } else {
    char msg[64];
    snprintf(msg, sizeof(msg), "MQTT connect failed (state %d), retry in %lu ms", mqtt.state(),
             (unsigned long)mqttBackoff);
    logLine(msg);
    mqttBackoff = min((uint32_t)(2 * mqttBackoff), (uint32_t)MQTT_BACKOFF_MAX_MS);
  }
}

// ================================ REAL mode ==================================
#ifdef SENSOR_MODE_REAL
bool debounce(Debounced &d) {          // true when the stable state changes
  const int r = digitalRead(d.pin);
  if (r != d.last) {
    d.last = r;
    d.changedAt = millis();
  }
  if (r != d.stable && millis() - d.changedAt >= DEBOUNCE_MS) {
    d.stable = r;
    return true;
  }
  return false;
}

void currentPoll() {                   // non-blocking: one ADC sample per call at most
  const int64_t now = esp_timer_get_time();
  if (now - meter.lastUs < CURRENT_SAMPLE_US) return;
  meter.lastUs = now;
#ifdef CURRENT_INPUT_POT
  const double v = analogRead(PIN_CURRENT);                // raw counts
#else
  const double v = analogReadMilliVolts(PIN_CURRENT) / 1000.0;   // calibrated volts
#endif
  meter.n++;
  meter.sum += v;
  meter.sum2 += v * v;
  if (now - meter.windowStartUs >= CURRENT_WINDOW_MS * 1000LL) {
    const double mean = meter.sum / meter.n;
#ifdef CURRENT_INPUT_POT
    meter.amps = mean / ADC_FULL_SCALE * POT_MAX_A;
#else
    const double var = meter.sum2 / meter.n - mean * mean;   // AC part around the bias
    meter.amps = sqrt(var > 0 ? var : 0) * SCT013_A_PER_V;
#endif
    meter.n = 0;
    meter.sum = meter.sum2 = 0;
    meter.windowStartUs = now;
  }
}

bool serialLess(const uint8_t *a, const uint8_t *b) {   // compare 48-bit serials (bytes 6..1)
  for (int i = 6; i >= 1; i--) {
    if (a[i] != b[i]) return a[i] < b[i];
  }
  return false;
}

void printAddress(const char *label, const uint8_t *a) {
  char msg[64];
  snprintf(msg, sizeof(msg), "%s {0x%02X,0x%02X,0x%02X,0x%02X,0x%02X,0x%02X,0x%02X,0x%02X}",
           label, a[0], a[1], a[2], a[3], a[4], a[5], a[6], a[7]);
  logLine(msg);
}

void readProbes();

void setupProbes() {
  probes.begin();
  const int count = probes.getDeviceCount();
  char msg[48];
  snprintf(msg, sizeof(msg), "%d DS18B20 found on GPIO%d", count, PIN_ONEWIRE);
  logLine(msg);
  if (PROBE_ADDR[0][0] != 0) {                        // fixed table
    for (int r = 0; r < N_PROBES; r++) {
      memcpy(probeAddr[r], PROBE_ADDR[r], 8);
      probeFound[r] = probes.isConnected(probeAddr[r]);
    }
  } else {                                            // discovered, sorted by serial number
    DeviceAddress found[8];
    int n = 0;
    for (int i = 0; i < count && n < 8; i++) {
      if (probes.getAddress(found[n], i)) n++;
    }
    for (int i = 1; i < n; i++) {                     // insertion sort, n <= 8
      for (int j = i; j > 0 && serialLess(found[j], found[j - 1]); j--) {
        DeviceAddress tmp;
        memcpy(tmp, found[j], 8);
        memcpy(found[j], found[j - 1], 8);
        memcpy(found[j - 1], tmp, 8);
      }
    }
    for (int r = 0; r < N_PROBES && r < n; r++) {
      memcpy(probeAddr[r], found[r], 8);
      probeFound[r] = true;
    }
  }
  for (int r = 0; r < N_PROBES; r++) {
    if (probeFound[r]) {
      printAddress(PROBE_NAME[r], probeAddr[r]);
      probes.setResolution(probeAddr[r], 12);
    } else {
      snprintf(msg, sizeof(msg), "%s probe missing", PROBE_NAME[r]);
      logLine(msg);
    }
  }
  probes.setWaitForConversion(true);    // one blocking conversion at boot (<= 750 ms), so the
  probes.requestTemperatures();         // first frame carries real readings, not -127 degC
  probes.setWaitForConversion(false);   // non-blocking conversions from now on
  readProbes();                         // reads, then requests the next conversion
}

void readProbes() {                    // keeps the last valid value if a read fails
  for (int r = 0; r < N_PROBES; r++) {
    if (!probeFound[r]) continue;
    const float c = probes.getTempC(probeAddr[r]);
    if (c == DEVICE_DISCONNECTED_C) {
      char msg[48];
      snprintf(msg, sizeof(msg), "%s read failed, keeping last value", PROBE_NAME[r]);
      logLine(msg);
    } else {
      lastTemp[r] = c;
    }
  }
  probes.requestTemperatures();        // ready long before the next sample
  convRequestedAt = millis();
}

void realSample() {
  Sample s;
  makeTimestamp(s.ts, sizeof(s.ts));
  s.t_s = uptimeS();
  s.T_room = lastTemp[0];
  s.T_evap = lastTemp[1];
  s.T_cond = lastTemp[2];
  s.T_out = lastTemp[3];
  s.has_T_out = probeFound[3] && lastTemp[3] != DEVICE_DISCONNECTED_C;
  s.door_open = door.stable == HIGH ? 1 : 0;
  s.mains_ok = mains.stable == HIGH ? 1 : 0;
  s.current_A = meter.amps;
  processSample(s);
}

void realLoop() {
  currentPoll();
  const bool edge = debounce(door) | debounce(mains);   // evaluate both
  if (edge) realSample();                               // immediate row on a door/mains change
  if (millis() - lastSampleAt >= SAMPLE_PERIOD_S * 1000UL &&
      millis() - convRequestedAt >= DS18B20_CONV_MS) {
    lastSampleAt = millis();
    readProbes();
    realSample();
  }
  relayUpdate(uptimeS(), mains.stable == HIGH ? 1 : 0);
}
#endif

// ================================ TWIN mode ==================================
#ifdef SENSOR_MODE_TWIN
void onMqttMessage(char *topic, byte *payload, unsigned int length) {
  JsonDocument doc;
  if (deserializeJson(doc, payload, length)) {
    logLine("twin/sensors: invalid JSON");
    return;
  }
  const char *t = doc["t"];
  if (t == NULL || doc["T_room"].isNull() || doc["T_evap"].isNull() ||
      doc["T_cond"].isNull() || doc["door_open"].isNull() || doc["current_A"].isNull() ||
      doc["mains_ok"].isNull()) {
    logLine("twin/sensors: missing field");
    return;
  }
  Sample s;
  strncpy(s.ts, t, sizeof(s.ts) - 1);
  s.ts[sizeof(s.ts) - 1] = '\0';
  if (!isoToSeconds(s.ts, s.t_s)) {
    logLine("twin/sensors: bad timestamp");
    return;
  }
  s.T_room = doc["T_room"].as<float>();
  s.T_evap = doc["T_evap"].as<float>();
  s.T_cond = doc["T_cond"].as<float>();
  s.door_open = doc["door_open"].as<int>() ? 1 : 0;
  s.current_A = doc["current_A"].as<float>();
  s.mains_ok = doc["mains_ok"].as<int>() ? 1 : 0;
  s.has_T_out = !doc["T_out"].isNull();
  s.T_out = s.has_T_out ? doc["T_out"].as<float>() : 0.0f;
  twinSample = s;                      // processed in loop(), outside the MQTT callback
  twinPending = true;
}

void twinLoop() {
  if (twinPending) {
    twinPending = false;
    Sample s = twinSample;
    if (s.t_s < lastTwinT) {           // twin restarted: start the rules afresh
      ev = EventState();
      relay = RelayState();
      logLine("twin time went back, state reset");
    }
    lastTwinT = s.t_s;
    lastTwinAt = millis();
    processSample(s);
    relayUpdate(s.t_s, s.mains_ok);    // twin time, so delays follow the twin's speed
  } else if (millis() - lastTwinAt >= TWIN_WAIT_LOG_MS &&
             millis() - lastWaitLog >= TWIN_WAIT_LOG_MS) {
    lastWaitLog = millis();
    logLine("waiting for twin/sensors frames");
  }
}
#else
void onMqttMessage(char *topic, byte *payload, unsigned int length) {}
#endif

// =============================== setup / loop ================================
void setup() {
  Serial.begin(115200);
  pinMode(PIN_RELAY, OUTPUT);
  digitalWrite(PIN_RELAY, LOW);
  logLine("Cold-Room Guardian, room " ROOM_ID);
#ifdef SENSOR_MODE_REAL
  logLine("mode REAL");
  pinMode(PIN_DOOR, INPUT_PULLUP);     // reed switch to GND: door closed = LOW, open = HIGH
  pinMode(PIN_MAINS, INPUT);           // driven by the mains-sense divider (or Wokwi switch)
  door.stable = door.last = digitalRead(PIN_DOOR);
  mains.stable = mains.last = digitalRead(PIN_MAINS);
  analogReadResolution(12);            // default attenuation (11 dB) = widest input range
  meter.windowStartUs = esp_timer_get_time();
  setupProbes();
#else
  logLine("mode TWIN");
#endif

  snprintf(topicData, sizeof(topicData), "%s/guardian/data", MQTT_PREFIX);
  snprintf(topicEvents, sizeof(topicEvents), "%s/guardian/events", MQTT_PREFIX);
  snprintf(topicTwin, sizeof(topicTwin), "%s/twin/sensors", MQTT_PREFIX);
  WiFi.mode(WIFI_STA);                  // radio on: esp_random() is a true RNG from here on
  // Random client id, generated once: every simulated Wokwi ESP32 has the same MAC, so a
  // MAC-based id would collide on the public broker when several instances run.
  snprintf(clientId, sizeof(clientId), "crg-%s-%08lx", ROOM_ID, (unsigned long)esp_random());

  WiFi.begin(WIFI_SSID, WIFI_PASSWORD, WIFI_CHANNEL);
  lastWifiTry = millis();
  configTime(TZ_OFFSET_S, TZ_DST_S, NTP_SERVER);      // SNTP syncs once WiFi is up
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setBufferSize(MQTT_BUFFER_BYTES);
  mqtt.setSocketTimeout(MQTT_SOCKET_TIMEOUT_S);
  mqtt.setCallback(onMqttMessage);
  lastMqttTry = millis() - MQTT_BACKOFF_MIN_MS;

  Serial.println("timestamp,T_room,T_evap,T_cond,door_open,current_A,compressor_on,"
                 "mains_ok,event,T_out");
}

void loop() {
  networkService();
#ifdef SENSOR_MODE_REAL
  realLoop();
#else
  twinLoop();
#endif
}
