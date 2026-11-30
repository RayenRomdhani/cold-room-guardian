// Cold-Room Guardian live view. No analysis here: every number and sentence comes from the
// Python engine (guardian/state, docs/interfaces.md 2.5). This file only draws it.

const $ = (id) => document.getElementById(id);
const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

const STALE_S = 20;              // same threshold as dashboard/web_state.py
const UNREACHABLE_MS = 10000;    // same as dashboard/mqtt_feed.py
const TEMP_MIN = -2;
const TEMP_MAX = 12;
// Fallback only: the engine sends the room's own values in msg.limits (web_state.py).
const DEFAULT_LIMITS = { band_lo: 2, band_hi: 4, limit: 8 };
const TRACE_H = 6 * 3600 * 1000;
const NO_DATA_S = 15;            // connected to the broker but no state message at all
const REPLAY_AFTER_S = 20;       // offline this long: switch to the recorded run if serve.py has one

/** Target band and food limit (degC) of the room, from the last state message. */
function limits() {
  const l = S.msg && S.msg.limits;
  const ok = (v) => typeof v === "number" && Number.isFinite(v);
  return l && ok(l.band_lo) && ok(l.band_hi) && ok(l.limit) ? l : DEFAULT_LIMITS;
}

const DEFAULTS = {
  mode: "live",
  prefix: "coldroom/7ara",
  broker_urls: ["wss://broker.hivemq.com:8884/mqtt", "ws://broker.hivemq.com:8000/mqtt"],
  replay_url: "replay/events",
  analyst_url: "http://localhost:8501",
  haccp_url: "haccp.csv",
  replay: null,
};

const S = {
  config: DEFAULTS,
  source: "live",
  conn: "connecting",          // connecting | live | reconnecting | offline
  downSince: performance.now(),
  liveSince: null,
  msg: null,
  lastAt: 0,
  mode: "temp",                // temp | cut
  timeKey: "",
  alerts: new Map(),
  trace: [],
};

// ---------------------------------------------------------------- formatting
function pad(n) { return String(n).padStart(2, "0"); }

/** Naive ISO time ("2026-11-26T02:30:10", simulated clock) as milliseconds, read as UTC. */
function tms(iso) {
  if (!iso) return null;
  const m = /^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d)(?::(\d\d))?/.exec(iso);
  if (!m) return null;
  return Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0));
}
function clock(ms) {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) return "—";   // never a fake 00:00
  const d = new Date(ms);
  return `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`;
}
/** Number with a real minus sign. */
function fmt(v, digits = 1) {
  if (v === null || v === undefined || !Number.isFinite(v)) return "–";
  const s = Math.abs(v).toFixed(digits);
  return (v < 0 && Number(s) !== 0 ? "−" : "") + s;
}
function duration(min) {
  const m = Math.max(0, Math.round(min));
  const h = Math.floor(m / 60);
  return h ? `${h} h ${m % 60} min` : `${m} min`;
}

// ---------------------------------------------------------------- number tween
const easeOutQuint = (t) => 1 - Math.pow(1 - t, 5);
function tween(el, to, digits = 1, ms = 400) {
  if (!Number.isFinite(to)) { el.textContent = "–"; el._v = undefined; return; }
  const from = el._v;
  el._v = to;
  cancelAnimationFrame(el._raf);
  if (from === undefined || reduceMotion.matches || Math.abs(from - to) < 1e-9) {
    el.textContent = fmt(to, digits);
    return;
  }
  const t0 = performance.now();
  const step = (now) => {
    const k = Math.min(1, (now - t0) / ms);
    el.textContent = fmt(from + (to - from) * easeOutQuint(k), digits);
    if (k < 1) el._raf = requestAnimationFrame(step);
  };
  el._raf = requestAnimationFrame(step);
}

// ---------------------------------------------------------------- the scale
const scaleEl = $("scale");
const parts = {
  band: $("band"), range: $("range"), bandAnchor: $("band-anchor"), bandLabel: $("band-label"),
  limit: $("m-limit"), limitLabel: $("limit-label"), air: $("m-air"), airLabel: $("air-label"),
  food: $("m-food"), foodLabel: $("food-label"), ticksTemp: $("ticks-temp"), ticksTime: $("ticks-time"),
};

function width() { return scaleEl.clientWidth || 1; }

function place(anchor, x, W) {
  anchor.style.transform = `translateX(${x.toFixed(1)}px)`;
  const label = anchor.querySelector(".label");
  const half = label ? label.offsetWidth / 2 + 4 : 72;     // keep the label inside the scale
  anchor.classList.toggle("align-start", x < half);
  anchor.classList.toggle("align-end", x > W - half);
}
function span(bar, x0, x1, W) {
  const w = Math.max(0, x1 - x0);
  bar.style.transform = `translateX(${x0.toFixed(1)}px) scaleX(${Math.max(w / W, 0.0001).toFixed(5)})`;
}
function hide(el, hidden) {
  if (hidden) el.setAttribute("data-hidden", ""); else el.removeAttribute("data-hidden");
}
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));

function buildTempTicks() {
  const W = width();
  const box = parts.ticksTemp;
  box.textContent = "";
  for (let v = TEMP_MIN; v <= TEMP_MAX; v += 2) {
    const t = document.createElement("div");
    t.className = "tick";
    t.style.transform = `translateX(${((v - TEMP_MIN) / (TEMP_MAX - TEMP_MIN) * W).toFixed(1)}px)`;
    const s = document.createElement("span");
    s.textContent = v === TEMP_MAX ? `${fmt(v, 0)} °C` : fmt(v, 0);
    t.appendChild(s);
    box.appendChild(t);
  }
}

function buildTimeTicks(t0, t1) {
  const W = width();
  const box = parts.ticksTime;
  box.textContent = "";
  const maxTicks = Math.max(3, Math.floor(W / 170));
  const steps = [10, 15, 20, 30, 60, 120, 180, 240].map((m) => m * 60000);
  const step = steps.find((s) => (t1 - t0) / s <= maxTicks) || steps[steps.length - 1];
  const first = document.createElement("div");       // the cut start, label left-aligned
  first.className = "tick tick-start";
  first.innerHTML = "<span></span>";
  first.firstChild.textContent = clock(t0);
  box.appendChild(first);
  for (let t = Math.ceil(t0 / step) * step; t <= t1; t += step) {
    const x = (t - t0) / (t1 - t0) * W;
    if (x < 90 || x > W - 30) continue;
    const el = document.createElement("div");
    el.className = "tick";
    el.style.transform = `translateX(${x.toFixed(1)}px)`;
    const s = document.createElement("span");
    s.textContent = clock(t);
    el.appendChild(s);
    box.appendChild(el);
  }
}

/** Time axis of a cut: from the cut start to a little after the latest forecast mark. */
function timeDomain(cut, now) {
  const t0 = tms(cut.cut_start);
  const marks = [cut.hi_until, cut.expected, cut.safe_until].map(tms).filter((x) => x !== null);
  let end = marks.length ? Math.max(...marks, now) : Math.max(t0 + 3 * 3600e3, now + 30 * 60e3);
  end = t0 + (end - t0) * 1.12;
  return [t0, end];
}

function drawScale(msg) {
  const W = width();
  const r = msg && msg.readings;
  const cut = msg && msg.cut;
  if (!r) return;
  const { band_lo: BAND_LO, band_hi: BAND_HI, limit: LIMIT } = limits();
  if (!cut) {
    const x = (v) => clamp((v - TEMP_MIN) / (TEMP_MAX - TEMP_MIN), 0, 1) * W;
    span(parts.band, x(BAND_LO), x(BAND_HI), W);
    span(parts.range, x(LIMIT), x(LIMIT), W);
    hide(parts.range, true);
    place(parts.bandAnchor, x(BAND_HI), W);      // outside the band: the markers live inside it
    parts.bandAnchor.classList.remove("align-start", "align-end");
    parts.bandLabel.textContent = `target ${fmt(BAND_LO, 0)} to ${fmt(BAND_HI, 0)} °C`;
    const near = (v) => v > BAND_HI - 0.2 && v < BAND_HI + 2.5;   // a marker sits on the label
    hide(parts.bandAnchor, near(r.T_room) || near(r.T_food));
    place(parts.limit, x(LIMIT), W);
    parts.limitLabel.textContent = `${fmt(LIMIT, 0)} °C limit`;
    hide(parts.limit, false);
    place(parts.air, x(r.T_room), W);
    parts.airLabel.textContent = `air ${fmt(r.T_room)} °C`;
    place(parts.food, x(r.T_food), W);
    parts.foodLabel.textContent = `food ${fmt(r.T_food)} °C`;
    parts.limit.classList.toggle("is-crowded", Math.abs(x(r.T_room) - x(LIMIT)) < 150 ||
                                               x(LIMIT) > W - 110);
    scaleEl.setAttribute("aria-label",
      `Scale from ${fmt(TEMP_MIN, 0)} to ${TEMP_MAX} °C with the ${fmt(BAND_LO, 0)} to ${fmt(BAND_HI, 0)} °C ` +
      `target and the ${fmt(LIMIT, 0)} °C limit. ` +
      `Air ${fmt(r.T_room)} °C, food ${fmt(r.T_food)} °C.`);
    return;
  }
  const now = tms(msg.timestamp);
  const [t0, t1] = timeDomain(cut, now);
  const key = `${t0}-${t1}-${W}`;
  if (key !== S.timeKey) { buildTimeTicks(t0, t1); S.timeKey = key; }
  const x = (t) => clamp((t - t0) / (t1 - t0), 0, 1) * W;
  const safe = tms(cut.safe_until);
  const lo = tms(cut.lo_until);
  const hi = tms(cut.hi_until);
  const exp = tms(cut.expected);
  span(parts.band, x(t0), safe !== null ? x(safe) : x(t0), W);
  const showRange = lo !== null && hi !== null && hi > lo;
  span(parts.range, showRange ? x(lo) : x(exp ?? t0), showRange ? x(hi) : x(exp ?? t0), W);
  hide(parts.range, !showRange);
  place(parts.bandAnchor, x(t0), W);
  parts.bandAnchor.classList.remove("align-start", "align-end");
  parts.bandLabel.textContent = cut.basis === "air" ? "air safe" : "food safe";
  hide(parts.bandAnchor, safe === null || x(safe) - x(t0) < 140 || x(now) - x(t0) < 150);
  if (exp !== null) {
    place(parts.limit, x(exp), W);
    parts.limitLabel.textContent = `${cut.basis === "air" ? "air" : "food"} at ${fmt(LIMIT, 0)} °C, expected`;
    parts.limit.classList.toggle("align-end", x(exp) > W - 220);
    parts.limit.classList.remove("is-crowded");
    hide(parts.limit, false);
  } else {
    hide(parts.limit, true);
  }
  place(parts.air, x(now), W);
  place(parts.food, x(now), W);
  parts.foodLabel.textContent = `now ${clock(now)}, food ${fmt(r.T_food)} °C`;
  scaleEl.setAttribute("aria-label",
    `Time scale from the cut at ${clock(t0)}. Now ${clock(now)}.` +
    (safe !== null ? ` Food safe until ${clock(safe)}.` : "") +
    (exp !== null ? ` Expected to reach ${fmt(LIMIT, 0)} °C at ${clock(exp)}.` : ""));
}

function setMode(mode) {
  if (mode === S.mode) return;
  S.mode = mode;
  const page = $("page");
  page.classList.toggle("is-cut", mode === "cut");
  parts.ticksTemp.setAttribute("aria-hidden", mode === "cut" ? "true" : "false");
  parts.ticksTime.setAttribute("aria-hidden", mode === "cut" ? "false" : "true");
  $("fig-temp").setAttribute("aria-hidden", mode === "cut" ? "true" : "false");
  $("fig-time").setAttribute("aria-hidden", mode === "cut" ? "false" : "true");
  if (reduceMotion.matches || page.classList.contains("no-anim")) return;
  page.classList.add("is-morphing");
  clearTimeout(S.morphTimer);
  S.morphTimer = setTimeout(() => page.classList.remove("is-morphing"), 520);
}

// ---------------------------------------------------------------- trace (last 6 h)
const SVGNS = "http://www.w3.org/2000/svg";
function svg(tag, attrs, parent) {
  const el = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  if (parent) parent.appendChild(el);
  return el;
}

function setHistory(h) {
  const t0 = tms(h.t0);
  if (t0 === null) return;
  S.trace = h.t.map((dt, i) => ({ t: t0 + dt * 1000, air: h.air[i], food: h.food[i], mains: h.mains[i] }));
}
function appendTrace(msg) {
  const r = msg.readings;
  const t = tms(msg.timestamp);
  if (!r || t === null) return;
  const last = S.trace[S.trace.length - 1];
  if (last && t <= last.t) {
    if (t < last.t - 3600e3) S.trace = [];          // new recording
    else return;
  }
  S.trace.push({ t, air: r.T_room, food: r.T_food, mains: r.mains_ok ? 1 : 0 });
  const cutoff = t - TRACE_H;
  while (S.trace.length && S.trace[0].t < cutoff) S.trace.shift();
}

function drawTrace() {
  const box = $("trace");
  const W = box.clientWidth || 600;
  const { band_lo: BAND_LO, band_hi: BAND_HI, limit: LIMIT } = limits();
  const H = box.clientHeight || 200;
  box.textContent = "";
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img",
    "aria-label": "Food and air temperature over the last 6 hours" }, box);
  const pts = S.trace;
  const L = 44, R = 8, T = 6, B = 26;
  // like a chart recorder: fills from the left until 6 h are recorded, then slides
  const tLast = pts.length ? pts[pts.length - 1].t : 0;
  const tStart = pts.length ? Math.max(pts[0].t, tLast - TRACE_H) : -TRACE_H;
  const tEnd = tStart + TRACE_H;
  const vmax = Math.max(TEMP_MAX, ...pts.map((p) => Math.ceil(Math.max(p.air, p.food) / 2) * 2));
  const X = (t) => L + (t - tStart) / TRACE_H * (W - L - R);
  const Y = (v) => T + (1 - (v - TEMP_MIN) / (vmax - TEMP_MIN)) * (H - T - B);
  svg("rect", { class: "t-band", x: L, width: W - L - R, y: Y(BAND_HI), height: Y(BAND_LO) - Y(BAND_HI) }, root);
  for (const v of [0, 4, 8, 12].filter((v) => v <= vmax)) {
    if (v !== LIMIT) svg("line", { class: "t-grid", x1: L, x2: W - R, y1: Y(v), y2: Y(v) }, root);
    const tx = svg("text", { class: "t-text", x: L - 10, y: Y(v) + 5, "text-anchor": "end" }, root);
    tx.textContent = v === 12 ? "12 °C" : fmt(v, 0);
  }
  svg("line", { class: "t-limit", x1: L, x2: W - R, y1: Y(LIMIT), y2: Y(LIMIT) }, root);
  if (!pts.length) return;
  // power cuts
  let a = null;
  pts.forEach((p, i) => {
    if (!p.mains && a === null) a = p.t;
    const endRun = a !== null && (p.mains || i === pts.length - 1);
    if (endRun) {
      svg("rect", { class: "t-cut", x: X(a), width: Math.max(1, X(p.t) - X(a)), y: T, height: H - T - B }, root);
      a = null;
    }
  });
  // hour labels
  const hour = 3600e3;
  const every = W < 500 ? 2 * hour : hour;
  for (let t = Math.ceil(tStart / every) * every; t <= tEnd; t += every) {
    const tx = svg("text", { class: "t-text", x: X(t), y: H - 6, "text-anchor": "middle" }, root);
    tx.textContent = clock(t);
  }
  const line = (key) => pts.map((p) => `${X(p.t).toFixed(1)},${Y(p[key]).toFixed(1)}`).join(" ");
  svg("polyline", { class: "t-air", points: line("air") }, root);
  svg("polyline", { class: "t-food", points: line("food") }, root);
}

// ---------------------------------------------------------------- alerts list
function mergeAlert(a) {
  const old = S.alerts.get(a.id);
  S.alerts.set(a.id, { id: a.id, time: a.time, severity: a.severity,
    text: a.summary || (old && old.text) || a.message });
}

function drawLog() {
  const list = $("log");
  const items = [...S.alerts.values()].sort((p, q) => (tms(q.time) ?? 0) - (tms(p.time) ?? 0)).slice(0, 10);
  if (!items.length) {
    if (!list.querySelector(".empty")) list.innerHTML = '<li><span class="empty">No alerts yet.</span></li>';
    return;
  }
  const existing = new Map([...list.querySelectorAll("li[data-id]")].map((li) => [li.dataset.id, li]));
  list.querySelector(".empty")?.parentElement.remove();
  const fresh = [];
  items.forEach((it, i) => {
    let li = existing.get(it.id);
    if (!li) {
      li = document.createElement("li");
      li.dataset.id = it.id;
      li.innerHTML = "<time></time><span></span>";
      if (!reduceMotion.matches && S.logReady) { li.classList.add("enter"); fresh.push(li); }
    }
    const t = tms(it.time);
    li.firstChild.textContent = t === null ? it.time : clock(t);
    li.lastChild.textContent = it.text;
    li.lastChild.className = `sev-${it.severity}`;
    if (list.children[i] !== li) list.insertBefore(li, list.children[i] || null);
    existing.delete(it.id);
  });
  existing.forEach((li) => li.remove());
  if (fresh.length) {
    void list.offsetHeight;   // commit the start state, then let the transition run
    requestAnimationFrame(() => fresh.forEach((li) => li.classList.remove("enter")));
  }
  S.logReady = true;
}

// ---------------------------------------------------------------- sensors and text
function setSensor(id, text, cls = "") {
  const el = $(id);
  el.textContent = text;
  el.className = cls;
}

function drawSensors(msg) {
  const r = msg && msg.readings;
  if (!r) return;
  setSensor("s-door", r.door_open ? `open for ${duration(r.door_open_min || 0)}` : "closed",
    r.door_open ? "is-warn" : "");
  const cutStart = msg.cut && tms(msg.cut.cut_start);
  setSensor("s-power", r.mains_ok ? "on" : (cutStart ? `off since ${clock(cutStart)}` : "off"),
    r.mains_ok ? "" : "is-bad");
  setSensor("s-comp", r.compressor_on ? `on, ${fmt(r.current_A)} A` : "off");
  setSensor("s-out", r.T_out === null || r.T_out === undefined ? "no probe" : `${fmt(r.T_out)} °C`,
    r.T_out === null || r.T_out === undefined ? "is-warn" : "");
}

function drawNotes(msg) {
  const box = $("notes");
  box.textContent = "";
  const cut = msg && msg.cut;
  if (!cut) return;
  const add = (text, cls) => {
    if (!text) return;
    const s = document.createElement("span");
    s.textContent = text;
    if (cls) s.className = cls;
    box.appendChild(s);
  };
  if (cut.state === "active" && cut.expected && cut.lo_until) add(`Expected ${clock(tms(cut.expected))}.`);
  add(cut.coverage);
  add(cut.history_warning, "amber");
  add(cut.ambient_warning, "amber");
}

function drawFigure(msg) {
  const r = msg && msg.readings;
  if (r) tween($("food-value"), r.T_food, 1);
  const cut = msg && msg.cut;
  if (!cut) return;
  const cap = $("time-cap");
  const val = $("time-value");
  if (cut.state === "active" && cut.safe_until) {
    val.textContent = clock(tms(cut.safe_until));
    cap.textContent = cut.basis === "air" ? "room air safe until" : "food safe until";
  } else if (cut.state === "estimating") {
    val.textContent = clock(tms(cut.ready_at));
    cap.textContent = "safe time ready at";
  } else {
    val.textContent = "–";
    cap.textContent = "safe time not available";
  }
}

// ---------------------------------------------------------------- whole page
function viewStatus() {
  const age = (performance.now() - S.lastAt) / 1000;
  if (S.conn === "offline" && (!S.msg || age > STALE_S)) return "offline";
  if (!S.msg) {
    const live = S.conn === "live" && S.liveSince !== null;
    return live && (performance.now() - S.liveSince) / 1000 > NO_DATA_S ? "no-data" : "connecting";
  }
  if (age > STALE_S) return "client-stale";
  return S.msg.status;
}

function render() {
  const msg = S.msg;
  const status = viewStatus();
  const page = $("page");
  const age = (performance.now() - S.lastAt) / 1000;
  const flowing = S.conn === "live" && msg && age <= STALE_S && msg.status !== "stale";
  page.classList.toggle("is-alarm", status === "alarm");
  page.classList.toggle("is-warning", status === "warning");
  page.classList.toggle("is-stale", status === "stale" || status === "client-stale");
  page.classList.toggle("is-offline", ["offline", "connecting", "no-data"].includes(status));
  page.classList.toggle("is-flowing", Boolean(flowing));
  page.classList.toggle("has-readings", Boolean(msg && msg.readings));

  const head = $("headline");
  const detail = $("detail");
  detail.textContent = "";
  const replayLink = () => {
    const a = document.createElement("a");
    a.href = "?source=replay";
    a.className = "strong-link";
    a.textContent = "open the replay view";
    return a;
  };
  if (status === "offline") {
    if (S.source === "replay") {
      head.textContent = "Replay not reachable.";
      detail.textContent = "Start it with: python dashboard/web/serve.py --replay data/generated/power_cut.csv";
    } else if (S.config.replay_available) {
      head.textContent = "Broker not reachable.";
      const left = Math.max(0, Math.ceil(REPLAY_AFTER_S - (performance.now() - S.downSince) / 1000));
      detail.append("Check the internet connection, or ", replayLink(),
        `. The recorded run opens by itself in ${left} s.`);
    } else {
      head.textContent = "Broker not reachable.";
      detail.append("Check the internet connection, or ", replayLink(), ".");
    }
  } else if (status === "no-data") {
    head.textContent = "Connected, but no data.";
    detail.append("Start alert_engine.py and the publisher, or ", replayLink(), ".");
  } else if (status === "connecting") {
    head.textContent = "Connecting to the room.";
    detail.textContent = "The first reading appears in a few seconds.";
  } else if (status === "client-stale") {
    head.textContent = `No reading for ${age >= 120 ? duration(age / 60) : `${Math.round(age)} s`}. Check the device.`;
    const t = msg.timestamp ? ` from ${clock(tms(msg.timestamp))}` : "";
    detail.textContent = `The last values${t} are shown in grey. Check that the device and the alert engine are running.`;
  } else {
    head.textContent = msg.headline ?? "";
    detail.textContent = msg.detail ?? "";
  }

  $("live-word").textContent = {
    offline: "offline", connecting: "connecting", "client-stale": "no data", stale: "no data",
    "no-data": "no data",
  }[status] || (S.source === "replay" ? (msg && msg.replay && msg.replay.ended ? "replay ended" : "replay") : "live");
  if (msg && msg.room_name) $("room").textContent = msg.room_name;
  $("clock").textContent = msg && msg.timestamp ? clock(tms(msg.timestamp)) : "";

  const src = msg && msg.source;
  const rp = S.config.replay;
  $("source").textContent = S.source === "replay"
    ? (rp ? `Replay of ${rp.file} at ${rp.speed}x speed.` : "Replay.")
    : src === "esp32" ? "Data from the ESP32." : src === "twin" ? "Data from the digital twin." : "";

  setMode(msg && msg.cut ? "cut" : "temp");
  drawFigure(msg);
  drawScale(msg);
  drawSensors(msg);
  drawNotes(msg);
}

function onState(msg) {
  if (!msg || typeof msg !== "object" || msg.v !== 1) return;
  const first = !(S.msg && S.msg.readings) && Boolean(msg.readings);   // first reading, not first message
  if (first) {                       // first paint snaps into place; only later changes move
    const page = $("page");
    page.classList.add("no-anim");
    requestAnimationFrame(() => requestAnimationFrame(() => page.classList.remove("no-anim")));
  }
  S.msg = msg;
  S.lastAt = performance.now();
  if (msg.history) setHistory(msg.history); else appendTrace(msg);
  for (const a of msg.alerts || []) mergeAlert(a);
  render();
  drawLog();
  drawTrace();
}

function onAlert(a) {
  if (!a || typeof a.id !== "string") return;
  mergeAlert(a);
  drawLog();
}

// ---------------------------------------------------------------- connections
function setConn(c) {
  if (c !== "live" && S.conn === "live") S.downSince = performance.now();
  if (c === "live") { S.downSince = null; if (S.conn !== "live") S.liveSince = performance.now(); }
  S.conn = c;
  render();
}

function startMqtt(cfg) {
  if (!window.mqtt) { setConn("offline"); return; }
  const urls = cfg.broker_urls && cfg.broker_urls.length ? cfg.broker_urls : DEFAULTS.broker_urls;
  const topicState = `${cfg.prefix}/guardian/state`;
  const topicAlerts = `${cfg.prefix}/guardian/alerts`;
  // One client per attempt, no built-in reconnect: every failure moves on to the next URL
  // (wss 8884, ws 8000, ...) and wraps around, so a port blocked on the venue network costs one
  // 4 s timeout, not a minute of retries on the same port.
  let idx = 0;
  let attempt = 0;
  const connect = () => {
    const mine = ++attempt;
    const url = urls[idx];
    S.brokerUrl = url;
    const client = window.mqtt.connect(url, {
      clientId: `crg-web-${Math.random().toString(16).slice(2, 10)}`,
      clean: true, keepalive: 30, connectTimeout: 4000, reconnectPeriod: 0,
    });
    client.on("connect", () => {
      if (mine !== attempt) return;
      client.subscribe([topicState, topicAlerts], { qos: 0 });
      client.publish(`${cfg.prefix}/guardian/state/request`, "{}", { qos: 0 });
      setConn("live");
    });
    client.on("message", (topic, payload) => {
      let obj;
      try { obj = JSON.parse(new TextDecoder().decode(payload)); } catch { return; }
      if (topic === topicState) onState(obj); else if (topic === topicAlerts) onAlert(obj);
    });
    let done = false;
    const down = () => {
      if (done || mine !== attempt) return;        // close and error can both fire
      done = true;
      if (S.conn === "live") setConn("reconnecting");
      client.end(true);
      idx = (idx + 1) % urls.length;
      setTimeout(connect, 1000);
    };
    client.on("close", down);
    client.on("error", down);
  };
  connect();
}

function startReplay(cfg) {
  const es = new EventSource(cfg.replay_url || DEFAULTS.replay_url);
  es.addEventListener("state", (e) => { try { onState(JSON.parse(e.data)); } catch { /* ignore */ } });
  es.addEventListener("alert", (e) => { try { onAlert(JSON.parse(e.data)); } catch { /* ignore */ } });
  es.onopen = () => setConn("live");
  es.onerror = () => { if (S.conn === "live") setConn("reconnecting"); };
}

function watchdog() {
  if (S.conn !== "live" && S.conn !== "offline" && S.downSince !== null &&
      performance.now() - S.downSince > UNREACHABLE_MS) {
    S.conn = "offline";
  }
  // Broker blocked for 20 s and serve.py can play the recorded run: switch to it, and say so.
  if (S.source === "live" && S.conn === "offline" && S.config.replay_available && S.downSince !== null &&
      performance.now() - S.downSince > REPLAY_AFTER_S * 1000) {
    location.replace("?source=replay&reason=broker");
    return;
  }
  render();
}

async function main() {
  let cfg = DEFAULTS;
  try {
    const res = await fetch("config.json", { cache: "no-store" });
    if (res.ok) cfg = { ...DEFAULTS, ...(await res.json()) };
  } catch { /* opened without serve.py: defaults */ }
  S.config = cfg;
  const asked = new URLSearchParams(location.search).get("source");
  S.source = asked === "replay" || asked === "live" ? asked : (cfg.mode === "replay" ? "replay" : "live");
  if (S.source === "replay" && new URLSearchParams(location.search).get("reason") === "broker") {
    const note = $("notice");
    note.append("Broker blocked on this network: showing the recorded run. ");
    const back = document.createElement("a");
    back.href = "?source=live";
    back.textContent = "Try the live view again";
    note.append(back, ".");
    note.hidden = false;
  }
  $("analyst-link").href = cfg.analyst_url;
  $("haccp-link").href = cfg.haccp_url;
  buildTempTicks();
  render();
  drawTrace();
  if (S.source === "replay") startReplay(cfg); else startMqtt(cfg);
  setInterval(watchdog, 1000);
  let raf = 0;
  window.addEventListener("resize", () => {
    cancelAnimationFrame(raf);
    raf = requestAnimationFrame(() => {
      const page = $("page");
      page.classList.add("no-anim");
      buildTempTicks();
      S.timeKey = "";
      drawScale(S.msg);
      drawTrace();
      requestAnimationFrame(() => page.classList.remove("no-anim"));
    });
  });
}

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", main); else main();
