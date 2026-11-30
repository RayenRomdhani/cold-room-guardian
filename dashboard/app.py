"""Cold-Room Guardian dashboard (Streamlit): the cold room at a glance, for the owner and on stage.

Two data sources (sidebar):

* LIVE: MQTT ``{prefix}/guardian/data`` (ESP32), ``/guardian/events``, ``/guardian/alerts`` and,
  when no ESP32 runs, ``{prefix}/twin/sensors`` (digital twin). A background paho thread fills a
  thread-safe buffer (:mod:`dashboard.mqtt_feed`, :class:`dashboard.state.Buffer`); the page only
  reads it.
* REPLAY: a common-format CSV (``data/generated``, ``data/samples``) or a fresh v2 twin run of a
  chosen scenario, played at an adjustable speed.

The page refreshes every second (``st.fragment(run_every=...)``). Alerts are computed with
``coldroom.alerts.alerts_for`` and the food forecaster (:class:`dashboard.analysis.Analyzer`), merged
with the alerts received on MQTT, and filtered by ``coldroom.alerts.Deduplicator``.

Run from the project root::

    streamlit run dashboard/app.py
"""
from __future__ import annotations

import html
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT, ROOT / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import altair as alt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from coldroom import haccp, twin_v2  # noqa: E402
from coldroom.alerts import Alert, Deduplicator  # noqa: E402
from coldroom.config import LIMITS, ROOM, SCENARIOS  # noqa: E402
from coldroom.io import read_common  # noqa: E402
from dashboard import state  # noqa: E402
from dashboard.analysis import Analyzer, Band, no_ambient_warning  # noqa: E402
from dashboard.mqtt_feed import BrokerSettings, MqttFeed, broker_settings  # noqa: E402

REFRESH_S = 1.0                       # choice: one refresh per second
SPEEDS = (60, 120, 300, 600, 1800, 3600)   # simulated seconds per real second (60 = 1 min/s)
WINDOWS = {"Last 2 h": 2.0, "Last 6 h": 6.0, "Last 24 h": 24.0, "Everything": None}
MAX_POINTS = 1500                     # choice: points per chart line (projector, speed)
FEED_SHOWN = 4                        # choice: alerts shown as cards, newest first
SIM = "sim:"                          # option prefix of a twin simulation in the replay list
FILE_LABELS = {
    "normal": "Normal operation", "fouled_condenser": "Dirty condenser",
    "refrigerant_leak": "Refrigerant leak", "door_open": "Door left open", "power_cut": "Power cut",
    "no_pcm": "Power cut, no ice packs", "pcm_3kg": "Power cut, 3 kg ice packs",
    "pcm_6kg": "Power cut, 6 kg ice packs", "normal_6h": "Normal operation (6 h)",
    "power_cut_pcm_3kg": "Power cut, 3 kg ice packs",
}
HACCP_NAMES = {"day": "Day", "T_min": "Min °C", "T_max": "Max °C", "T_mean": "Mean °C",
               "door_openings": "Door openings", "door_open_min": "Door open (min)",
               "power_cuts": "Power cuts", "power_cut_min": "Power cut (min)", "alerts": "Alerts sent"}

CSS = f"""
<style>
.block-container {{padding-top: 1.4rem; max-width: 1700px;}}
/* The live part reruns every second (st.fragment); do not fade it while it refreshes. */
[data-stale="true"] {{opacity: 1 !important; transition: none !important;}}
.crg-head {{display: flex; align-items: baseline; gap: 18px; flex-wrap: wrap; margin-bottom: 4px;}}
.crg-head .title {{font-size: 2.3rem; font-weight: 800; color: #111;}}
.crg-head .sub {{font-size: 1.05rem; color: #444;}}
.crg-banner {{border-radius: 14px; padding: 14px 26px; margin: 6px 0 14px 0;
              display: flex; gap: 24px; align-items: baseline; flex-wrap: wrap;}}
.crg-banner .h {{font-size: 2.4rem; font-weight: 800;}}
.crg-banner .t {{font-size: 1.4rem;}}
.crg-count {{border: 5px solid {state.PALETTE['critical']}; border-radius: 16px; background: #FFF;
             padding: 12px 28px; margin: 0 0 14px 0;}}
.crg-count .big {{font-size: 4.4rem; font-weight: 800; line-height: 1.1; color: #111;}}
.crg-count .left {{font-size: 1.8rem; font-weight: 700; color: #111;}}
.crg-count .band {{font-size: 1.35rem; color: #333;}}
.crg-count .warn {{font-size: 1.2rem; font-weight: 700; color: {state.PALETTE['critical']};}}
.crg-offline {{background: {state.PALETTE['critical']}; color: #FFF; border-radius: 10px;
               padding: 8px 16px; font-size: 1.3rem; font-weight: 700; margin: 4px 0 10px 0;}}
.crg-count .amber {{font-size: 1.2rem; font-weight: 700; color: #000; background: {state.PALETTE['warning']};
                     border-radius: 8px; padding: 4px 10px; margin: 4px 0; display: inline-block;}}
.crg-count .note {{font-size: 0.95rem; color: #555;}}
.crg-tile {{border: 1px solid #D5D9DE; border-left: 10px solid #D5D9DE; border-radius: 12px;
            background: #FFF; padding: 10px 14px; min-height: 128px;}}
.crg-tile .l {{font-size: 1.05rem; font-weight: 600; color: #333;}}
.crg-tile .v {{font-size: 2.6rem; font-weight: 800; color: #111; line-height: 1.15;}}
.crg-tile.main .v {{font-size: 3.3rem;}}
.crg-tile .s {{font-size: 0.95rem; color: #555;}}
.crg-alert {{border: 1px solid #D5D9DE; border-left: 10px solid #D5D9DE; border-radius: 10px;
             background: #FFF; padding: 8px 14px; margin-bottom: 8px; color: #111;}}
.crg-alert .top {{font-size: 1.0rem; font-weight: 700; color: #333;}}
.crg-alert .sev {{font-weight: 400; color: #555; margin-left: 6px;}}
.crg-alert .msg {{font-size: 1.2rem;}}
.crg-alert .act {{font-size: 1.05rem; font-weight: 700;}}
.crg-hint {{border-left: 8px solid {state.PALETTE['warning']}; background: #FFF; border-radius: 10px;
            padding: 10px 14px; margin-bottom: 8px; font-size: 1.1rem; color: #111;}}
</style>
"""


# =============== data sources ===============
@st.cache_resource(show_spinner=False)
def feed_registry() -> dict:
    """Process-wide ``(host, port, prefix) -> (feed, buffer)`` of the running subscribers."""
    return {}


def get_live(host: str, port: int, prefix: str) -> tuple[MqttFeed, state.Buffer]:
    """The subscriber for this broker / prefix; subscribers of other settings are stopped."""
    reg, key = feed_registry(), (host, port, prefix)
    for old in [k for k in reg if k != key]:
        reg.pop(old)[0].stop()
        live_feed.clear()
    if key not in reg:
        reg[key] = live_feed(host, port, prefix)
    return reg[key]


@st.cache_resource(show_spinner=False)
def live_feed(host: str, port: int, prefix: str) -> tuple[MqttFeed, state.Buffer]:
    """One background MQTT subscriber and its buffer per broker / prefix (use :func:`get_live`)."""
    env = broker_settings()
    buf = state.Buffer()
    t = state.topics(prefix)
    feed = MqttFeed(BrokerSettings(host, port, prefix, env.user, env.password),
                    [t["data"], t["events"], t["alerts"], t["sensors"]],
                    lambda topic, payload: buf.add_message(state.kind_of(topic, prefix), payload),
                    role="dash")
    return feed.start(), buf


@st.cache_data(show_spinner="Loading the recording...", max_entries=8)
def load_recording(source: str, pcm_kg: float) -> pd.DataFrame:
    """Replay frame of a CSV path or of a v2 twin run (``sim:<scenario>``, with ``pcm_kg``)."""
    if source.startswith(SIM):
        return twin_v2.simulate(source[len(SIM):], pcm_kg=pcm_kg)
    return read_common(source)


def replay_options() -> list[str]:
    """CSV files of data/generated and data/samples, then one twin simulation per scenario."""
    files = sorted((ROOT / "data" / "generated").glob("*.csv")) + sorted((ROOT / "data" / "samples").glob("*.csv"))
    return [str(f) for f in files] + [f"{SIM}{s}" for s in SCENARIOS]


def option_label(opt: str) -> str:
    """Plain name of a replay option."""
    if opt.startswith(SIM):
        return f"Twin simulation: {FILE_LABELS.get(opt[len(SIM):], opt[len(SIM):])}"
    p = Path(opt)
    where = "sample" if p.parent.name == "samples" else "file"
    return f"{FILE_LABELS.get(p.stem, p.stem)} ({where} {p.name})"


def pcm_guess(opt: str) -> float:
    """kg of ice packs named in a file name (``pcm_3kg``), else 0."""
    m = re.search(r"pcm_(\d+(?:\.\d+)?)kg", Path(opt).name)
    return float(m.group(1)) if m else 0.0


def default_start_h(df: pd.DataFrame) -> float:
    """Half an hour before the first power cut or fault of the recording, else its start."""
    ts = state.stamps(df)
    t_h = (ts - ts.iloc[0]).dt.total_seconds().to_numpy() / 3600.0
    marks = []
    if "mains_ok" in df and (df["mains_ok"] < 1).any():
        marks.append(t_h[np.argmax(df["mains_ok"].to_numpy() < 1)])
    if "fault_active" in df and (pd.to_numeric(df["fault_active"], errors="coerce") > 0).any():
        marks.append(t_h[np.argmax(pd.to_numeric(df["fault_active"], errors="coerce").to_numpy() > 0)])
    return float(max(0.0, np.floor((min(marks) - 0.5) * 2) / 2)) if marks else 0.0


def duration_h(df: pd.DataFrame) -> float:
    """Length of a recording in hours."""
    ts = state.stamps(df)
    return float((ts.iloc[-1] - ts.iloc[0]).total_seconds() / 3600.0)


def on_replay_change() -> None:
    """New replay source: ice packs and start position follow the file."""
    opt = st.session_state["replay_file"]
    st.session_state["pcm_replay"] = pcm_guess(opt)
    df = load_recording(opt, st.session_state["pcm_replay"])
    st.session_state["start_h"] = default_start_h(df)


def restart_replay() -> None:
    """Play again from the start position."""
    st.session_state["replay_run"] = st.session_state.get("replay_run", 0) + 1


# =============== rendering ===============
def tile(col, label: str, value: str, sub: str = "", level: str = "none", main: bool = False) -> None:
    """One KPI tile; the coloured left edge carries the level (green / orange / red)."""
    edge = state.PALETTE[level] if level != "none" else "#D5D9DE"
    col.markdown(f"<div class='crg-tile{' main' if main else ''}' style='border-left-color:{edge}'>"
                 f"<div class='l'>{html.escape(label)}</div><div class='v'>{html.escape(value)}</div>"
                 f"<div class='s'>{html.escape(sub)}</div></div>", unsafe_allow_html=True)


def render_banner(b: state.Banner) -> None:
    """Status banner: health word, title and the plain-language text."""
    head = b.health if b.title == b.health else f"{b.health}: {b.title}"
    st.markdown(f"<div class='crg-banner' style='background:{b.color};color:{b.ink}'>"
                f"<span class='h'>{html.escape(head)}</span>"
                f"<span class='t'>{html.escape(b.text)}</span></div>", unsafe_allow_html=True)


def render_countdown(cd: state.Countdown, band: Band) -> None:
    """Big "Food safe until HH:MM" block during a power cut.

    The headline is the lower end of the validated range (forecast - margin_lo); the point
    forecast is shown as "expected". The range label comes from ``band`` (coverage measured on
    test cuts, or "range not validated for X kg").
    """
    since = f"Power cut since {state.fmt_clock(cd.cut_start)}"
    label, history_warn = band.range_texts(cd.history_h)
    if cd.state == "estimating":
        big = "Estimating the safe time..."
        left = f"Ready at {state.fmt_clock(cd.ready_at)} (needs the first minutes of the cut)"
        rng, note = since, "Keep the door closed."
    elif cd.state == "no_estimate":
        big, left, rng, note = "Safe time not available", cd.message, since, ""
    else:
        what = "Food" if cd.basis == "food" else "Room air"
        big = f"{what} safe until {state.fmt_clock(cd.safe_until)}"
        mins = cd.minutes_left or 0.0
        left = f"{state.fmt_duration(mins)} left" if mins > 0 else "Safe time is over"
        if cd.lo_until is not None and cd.hi_until is not None and cd.expected_until is not None:
            left += f" · expected {state.fmt_clock(cd.expected_until)}"
            rng = f"Range {state.fmt_clock(cd.lo_until)} to {state.fmt_clock(cd.hi_until)}"
            rng += f" ({label}) · {since}" if label else f" · {since}"
        elif cd.basis == "food":
            rng = f"{since} · {label}" if label else since
        else:
            rng = since
        note = ("Food = estimated food temperature (virtual probe) reaching 8 °C. Keep the door closed."
                if cd.basis == "food" else "Room air reaching 8 °C (no food estimate). Keep the door closed.")
    warn = "" if cd.ambient_probe else f"<div class='warn'>{html.escape(no_ambient_warning())}</div>"
    if history_warn and cd.state == "active" and cd.basis == "food":
        warn += f"<div class='amber'>{html.escape(history_warn)}</div>"
    st.markdown(f"<div class='crg-count'><div class='big'>{html.escape(big)}</div>"
                f"<div class='left'>{html.escape(left)}</div><div class='band'>{html.escape(rng)}</div>"
                f"{warn}<div class='note'>{html.escape(note)}</div></div>", unsafe_allow_html=True)


def render_kpis(k: state.Kpis) -> None:
    """KPI tiles: air, food, compressor, door, mains, ambient."""
    lo, hi = ROOM.T_set - ROOM.band, ROOM.T_set + ROOM.band
    c = st.columns([1.25, 1.25, 1, 1, 1, 1])
    tile(c[0], "Room air", f"{k.T_room:.1f} °C", f"target {lo:g} to {hi:g} °C", state.temp_level(k.T_room), True)
    tile(c[1], "Food (estimated)", f"{k.T_food:.1f} °C", f"virtual probe, limit {LIMITS.T_high:g} °C",
         state.temp_level(k.T_food), True)
    tile(c[2], "Compressor", "ON" if k.compressor_on else "OFF", f"{k.current_A:.1f} A")
    tile(c[3], "Door", "OPEN" if k.door_open else "Closed",
         f"open for {k.door_open_min:.0f} min" if k.door_open else "",
         "warning" if k.door_open else "ok")
    tile(c[4], "Mains power", "OK" if k.mains_ok else "CUT", "230 V present" if k.mains_ok else "power cut",
         "ok" if k.mains_ok else "critical")
    tile(c[5], "Outside the room", "n/a" if k.T_out is None else f"{k.T_out:.1f} °C",
         "ambient probe" if k.T_out is not None else "ambient probe missing")


def render_chart(df: pd.DataFrame, window_h: float | None, show_all: bool = True) -> None:
    """Air, food, evaporator and ambient, with the 2-4 °C band, the 8 °C limit and the cuts.

    Air and food are thick solid lines; evaporator and ambient thin dashed ones, and they can be
    hidden (``show_all`` False) so the room scale is easier to read on a projector.
    """
    ts = state.stamps(df)
    data = pd.DataFrame({"time": ts, "Room air": df["T_room"].to_numpy(dtype=float),
                         "Food (estimated)": state.food_series(df),
                         "Evaporator": df["T_evap"].to_numpy(dtype=float)})
    if "T_out" in df:
        data["Outside"] = pd.to_numeric(df["T_out"], errors="coerce").to_numpy()
    cut = (df["mains_ok"].to_numpy() < 1)
    if window_h is not None:
        keep = (ts >= ts.iloc[-1] - pd.Timedelta(hours=window_h)).to_numpy()
        data, cut = data[keep], cut[keep]
    step = max(1, len(data) // MAX_POINTS)
    names = {"Room air": "air", "Food (estimated)": "food", "Evaporator": "evap", "Outside": "ambient"}
    series = [s for s in names if s in data and (show_all or names[s] in ("air", "food"))]
    long = data.iloc[::step].melt("time", value_vars=series, var_name="series", value_name="temp")
    colors = [state.PALETTE[names[s]] for s in series]
    main = alt.FieldOneOfPredicate("series", ["Room air", "Food (estimated)"])
    lines = alt.Chart(long).mark_line().encode(
        strokeWidth=alt.condition(main, alt.value(3.5), alt.value(1.6)),
        strokeDash=alt.condition(main, alt.value([1, 0]), alt.value([6, 4])),
        x=alt.X("time:T", title=None, axis=alt.Axis(format="%H:%M", labelFontSize=14)),
        y=alt.Y("temp:Q", title="°C", axis=alt.Axis(labelFontSize=14, titleFontSize=14)),
        color=alt.Color("series:N", title=None, sort=series,
                        scale=alt.Scale(domain=series, range=colors),
                        legend=alt.Legend(orient="top", labelFontSize=15, symbolStrokeWidth=4)),
        tooltip=[alt.Tooltip("time:T", format="%H:%M"), "series:N", alt.Tooltip("temp:Q", format=".1f")])
    band = alt.Chart(pd.DataFrame({"lo": [ROOM.T_set - ROOM.band], "hi": [ROOM.T_set + ROOM.band]})).mark_rect(
        color=state.PALETTE["ok"], opacity=0.18).encode(y="lo:Q", y2="hi:Q")
    limit = pd.DataFrame({"y": [LIMITS.T_high], "label": [f"{LIMITS.T_high:g} °C food limit"]})
    rule = alt.Chart(limit).mark_rule(color=state.PALETTE["critical"], strokeDash=[8, 5], size=2).encode(y="y:Q")
    label = alt.Chart(limit).mark_text(align="left", dx=6, dy=-9, fontSize=14, fontWeight="bold",
                                       color=state.PALETTE["critical"]).encode(y="y:Q", x=alt.value(0), text="label:N")
    layers = [band]
    runs = np.flatnonzero(np.diff(np.r_[0, cut.astype(int), 0]))
    if len(runs):
        t = data["time"].to_numpy()
        spans = pd.DataFrame({"start": t[runs[::2]], "end": t[np.minimum(runs[1::2], len(t) - 1)]})
        layers.append(alt.Chart(spans).mark_rect(color=state.PALETTE["critical"], opacity=0.10)
                      .encode(x="start:T", x2="end:T"))
    chart = alt.layer(*layers, lines, rule, label).properties(height=380)
    st.altair_chart(chart, width="stretch")


def render_feed(sent: list[Alert], events: list[dict]) -> None:
    """Alert feed, newest first (type, severity, time, message, action), and recent events.

    The latest :data:`FEED_SHOWN` alerts are large cards (readable on a projector); the full
    list is in a table below them.
    """
    st.markdown("### Alerts")
    rows = state.alert_rows(sent)
    if not rows:
        st.markdown("No alert so far.")
    level = {"critical": "critical", "warning": "warning", "info": "ok"}
    for r in rows[:FEED_SHOWN]:
        edge = state.PALETTE[level.get(r["Severity"], "none")]
        st.markdown(f"<div class='crg-alert' style='border-left-color:{edge}'>"
                    f"<div class='top'>{html.escape(r['Time'])} · {html.escape(r['Type'])}"
                    f" <span class='sev'>{html.escape(r['Severity'])}</span></div>"
                    f"<div class='msg'>{html.escape(r['Message'])}</div>"
                    f"<div class='act'>What to do: {html.escape(r['What to do'])}</div></div>",
                    unsafe_allow_html=True)
    if len(rows) > FEED_SHOWN:
        with st.expander(f"All {len(rows)} alerts"):
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    if events:
        st.markdown("### Recent events")
        st.dataframe(pd.DataFrame(events), hide_index=True, width="stretch")


def render_maintenance(sent: list[Alert], enabled: bool) -> None:
    """Maintenance hints from the detection rules."""
    st.markdown("### Maintenance")
    if not enabled:
        st.markdown("Maintenance checks are switched off (sidebar).")
        return
    hints = [a for a in sent if a.type.startswith("maintenance_")]
    if not hints:
        st.markdown("No maintenance needed so far.")
    latest = {}
    for a in sorted(hints, key=state.alert_seconds):
        latest[a.type] = a                        # the latest hint of each kind
    for a in latest.values():
        st.markdown(f"<div class='crg-hint'><b>{html.escape(state.TYPE_LABELS[a.type])}</b>: "
                    f"{html.escape(a.message)}</div>", unsafe_allow_html=True)
    st.caption("From the fault-detection rules (compressor cycles compared with a normal profile "
               "learned on the digital twin). Needs several hours of data.")


def render_haccp(df: pd.DataFrame, sent: list[Alert]) -> None:
    """Digital HACCP log, one row per day, with a CSV download."""
    st.markdown("### HACCP daily log")
    try:
        log = haccp.daily_log(df, sent)
    except (ValueError, KeyError) as exc:
        st.markdown(f"HACCP log not available yet ({html.escape(str(exc))}).")
        return
    shown = log.rename(columns=HACCP_NAMES).round(1)
    st.dataframe(shown, hide_index=True, width="stretch")
    st.download_button("Download the HACCP log (CSV)", log.to_csv(index=False, lineterminator="\n"),
                       file_name="haccp_daily_log.csv", mime="text/csv", on_click="ignore")


def render_page(df: pd.DataFrame, all_alerts: list[Alert], sent: list[Alert], events: list[dict],
                subtitle: str, maintenance: bool, window_h: float | None, error: str | None,
                show_all: bool = True, band: Band | None = None, offline: str | None = None,
                missing: str = state.NO_ESTIMATE) -> None:
    """The whole page, top to bottom.

    ``events``: guardian/events messages (live only); ``all_alerts``: the records the banner and
    the countdown use (received records first); ``offline``: red line under the title;
    ``missing``: countdown text when no safe-time record exists after the window.
    """
    st.markdown(f"<div class='crg-head'><span class='title'>Cold-Room Guardian</span>"
                f"<span class='sub'>{html.escape(subtitle)}</span></div>", unsafe_allow_html=True)
    if offline:
        st.markdown(f"<div class='crg-offline'>{html.escape(offline)}</div>", unsafe_allow_html=True)
    render_banner(state.banner(df, all_alerts))
    k = state.kpis(df)
    if k is None:
        st.markdown("Waiting for the first reading...")
        return
    cd = state.countdown(df, all_alerts, missing_message=missing)
    if cd is not None:
        render_countdown(cd, band or Band(0.0))
    render_kpis(k)
    render_chart(df, window_h, show_all)
    left, right = st.columns([2.2, 1])
    with left:
        render_feed(sent, state.event_rows(df, events))
    with right:
        render_maintenance(sent, maintenance)
    render_haccp(df, sent)
    if error:
        st.caption(f"Analysis problem (the display keeps the last result): {error}")


# =============== views ===============
def session_slot(name: str, key: tuple) -> dict:
    """Per-viewer analysis state, recreated when ``key`` changes."""
    slot = st.session_state.get(name)
    if slot is None or slot["key"] != key:
        slot = {"key": key, "dedup": Deduplicator(), "sent": [], "analyzer": None}
        st.session_state[name] = slot
    return slot


@st.fragment(run_every=REFRESH_S)
def live_view(host: str, port: int, prefix: str, pcm: float, maintenance: bool,
              window_h: float | None, show_all: bool, compute_here: bool) -> None:
    """LIVE page, refreshed every second from the MQTT buffer.

    Alerts: by default the records of the alert engine (guardian/alerts), so the dashboard and
    the bot show the same ones. With ``compute_here`` the dashboard also computes them; a
    received record then replaces the computed one with the same id, in the feed and in the
    countdown.
    """
    feed, buf = get_live(host, port, prefix)
    snap = buf.snapshot()
    slot = session_slot("_live", (host, port, prefix, pcm, maintenance, compute_here, snap.generation))
    if slot["analyzer"] is None:
        slot["analyzer"] = Analyzer(pcm, maintenance=maintenance and compute_here)
    df = state.to_frame(snap.rows)
    received = sorted(snap.alerts, key=state.alert_seconds)
    if compute_here:
        records = state.merge_alerts(slot["analyzer"].alerts(df), received)
        missing = state.NO_ESTIMATE
    else:
        records = received
        missing = ("No safe-time alert received yet. Is dashboard/alert_engine.py running? "
                   "(or switch Alerts to 'computed here' in the sidebar)")
    state.replace_by_id(slot["sent"], received)
    slot["sent"] += slot["dedup"].filter(records)
    offline = None
    if feed.unreachable():
        offline = f"Broker {host} not reachable: switch to Replay (sidebar)"
    link = "connected" if feed.connected else "connecting to the broker..."
    source = {"esp32": "ESP32", "twin": "digital twin (no ESP32)", "none": "no data yet"}[snap.source]
    age = "" if snap.last_message_age_s is None else f", last message {snap.last_message_age_s:.0f} s ago"
    alerts_from = "computed here" if compute_here else "alert engine"
    subtitle = f"LIVE · {host} · {prefix} · {link} · source: {source}{age} · alerts: {alerts_from}"
    render_page(df, records, slot["sent"], snap.events, subtitle, maintenance, window_h,
                slot["analyzer"].error, show_all, slot["analyzer"].band, offline, missing)


@st.fragment(run_every=REFRESH_S)
def replay_view(opt: str, pcm: float, start_h: float, speed: float, maintenance: bool,
                window_h: float | None, show_all: bool) -> None:
    """REPLAY page: advance the cursor by the elapsed time x speed, then draw."""
    full = load_recording(opt, pcm)
    ts = state.stamps(full)
    t_s = (ts - ts.iloc[0]).dt.total_seconds().to_numpy()
    step_s = float(np.median(np.diff(t_s))) if len(t_s) > 1 else ROOM.dt
    slot = session_slot("_replay", (opt, pcm, start_h, maintenance, st.session_state.get("replay_run", 0)))
    now = time.monotonic()
    if slot["analyzer"] is None:
        slot["analyzer"] = Analyzer(pcm, maintenance=maintenance)
        slot["cursor"] = float(max(2, np.searchsorted(t_s, start_h * 3600.0, side="right")))
        slot["tick"] = now
    if st.session_state.get("playing"):
        slot["cursor"] = min(float(len(full)), slot["cursor"] + (now - slot["tick"]) * speed / step_s)
    slot["tick"] = now
    df = full.iloc[: int(slot["cursor"])]
    computed = slot["analyzer"].alerts(df)
    slot["sent"] += slot["dedup"].filter(computed)
    done = int(slot["cursor"]) >= len(full)
    state_txt = "end of the recording" if done else ("playing" if st.session_state.get("playing") else "paused")
    subtitle = f"REPLAY · {option_label(opt)} · x{speed:g} · {state_txt}"
    render_page(df, computed, slot["sent"], [], subtitle, maintenance, window_h,
                slot["analyzer"].error, show_all, slot["analyzer"].band)


# =============== page ===============
def sidebar() -> dict:
    """Sidebar controls; returns the chosen settings."""
    ss = st.session_state
    sb = st.sidebar
    sb.markdown("## Cold-Room Guardian")
    if "source" not in ss:      # ?source=replay opens the page in Replay (stage fallback bookmark)
        ss["source"] = "Replay" if st.query_params.get("source", "").lower() == "replay" else "Live"
    sb.radio("Data source", ["Live", "Replay"], key="source",
             format_func=lambda s: "Live (MQTT)" if s == "Live" else "Replay (file or twin)")
    out: dict = {"source": ss["source"]}
    if ss["source"] == "Live":
        env = broker_settings()
        ss.setdefault("mqtt_host", env.host)
        ss.setdefault("mqtt_port", int(env.port))
        ss.setdefault("mqtt_prefix", env.prefix)
        ss.setdefault("pcm_live", 0.0)
        sb.text_input("MQTT broker", key="mqtt_host")
        sb.number_input("Port", min_value=1, max_value=65535, step=1, key="mqtt_port")
        sb.text_input("Topic prefix", key="mqtt_prefix")
        sb.number_input("Ice packs (PCM) in the room, kg", min_value=0.0, max_value=50.0, step=1.0,
                        key="pcm_live", help="Same value as the alert engine's --pcm")
        ss.setdefault("alerts_here", False)
        sb.radio("Alerts", [False, True], key="alerts_here",
                 format_func=lambda v: "computed here" if v else "from the alert engine")
        if sb.button("Clear live data"):
            get_live(ss["mqtt_host"], int(ss["mqtt_port"]), ss["mqtt_prefix"])[1].clear()
        out.update(host=ss["mqtt_host"], port=int(ss["mqtt_port"]), prefix=ss["mqtt_prefix"],
                   pcm=float(ss["pcm_live"]), compute_here=bool(ss["alerts_here"]))
    else:
        opts = replay_options()
        default = str(ROOT / "data" / "generated" / "power_cut.csv")
        if ss.get("replay_file") not in opts:
            ss["replay_file"] = default if default in opts else f"{SIM}power_cut"
            ss.pop("pcm_replay", None)
            ss.pop("start_h", None)
        sb.selectbox("Recording", opts, key="replay_file", format_func=option_label, on_change=on_replay_change)
        ss.setdefault("pcm_replay", pcm_guess(ss["replay_file"]))
        sb.number_input("Ice packs (PCM) in the room, kg", min_value=0.0, max_value=50.0, step=1.0,
                        key="pcm_replay")
        df = load_recording(ss["replay_file"], float(ss["pcm_replay"]))
        dur = max(0.5, np.floor(duration_h(df) * 2) / 2)
        ss.setdefault("start_h", default_start_h(df))
        ss["start_h"] = float(min(max(float(ss["start_h"]), 0.0), dur))
        sb.slider("Start at hour", 0.0, float(dur), step=0.5, key="start_h",
                  help="History before this point is loaded at once")
        ss.setdefault("speed", 300)
        sb.select_slider("Speed (simulated seconds per second)", SPEEDS, key="speed",
                         format_func=lambda v: f"x{v}")
        ss.setdefault("playing", True)
        sb.toggle("Play", key="playing")
        sb.button("Restart from the start hour", on_click=restart_replay)
        out.update(opt=ss["replay_file"], pcm=float(ss["pcm_replay"]), start_h=float(ss["start_h"]),
                   speed=float(ss["speed"]))
    sb.markdown("---")
    ss.setdefault("maintenance", True)
    sb.toggle("Maintenance checks", key="maintenance")
    ss.setdefault("window", "Last 6 h")
    sb.selectbox("Chart window", list(WINDOWS), key="window")
    ss.setdefault("chart_all", True)
    sb.toggle("Chart: evaporator and outside", key="chart_all")
    out.update(maintenance=bool(ss["maintenance"]), window_h=WINDOWS[ss["window"]],
               show_all=bool(ss["chart_all"]))
    return out


def main() -> None:
    """Build the page."""
    st.set_page_config(page_title="Cold-Room Guardian", layout="wide", initial_sidebar_state="expanded")
    st.markdown(CSS, unsafe_allow_html=True)
    s = sidebar()
    if s["source"] == "Live":
        live_view(s["host"], s["port"], s["prefix"], s["pcm"], s["maintenance"], s["window_h"],
                  s["show_all"], s["compute_here"])
    else:
        replay_view(s["opt"], s["pcm"], s["start_h"], s["speed"], s["maintenance"], s["window_h"],
                    s["show_all"])


main()
