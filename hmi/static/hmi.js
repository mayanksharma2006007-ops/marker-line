"use strict";
// HMI client: polls /api/status twice a second and sends operator commands.

const $ = (id) => document.getElementById(id);
const fmtTime = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const fmt1 = new Intl.NumberFormat(undefined, { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const fmt2 = new Intl.NumberFormat(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const fmt0 = new Intl.NumberFormat(undefined);

const STATION_KEYS = {
  S1: [["body_length", "Length", "mm"]],
  S2: [["fill_volume", "Fill", "ml"], ["ink_temp", "Ink", "°C"]],
  S3: [["tip_force", "Force", "N"], ["tip_depth", "Depth", "mm"]],
  S4: [["cap_force", "Snap", "N"]],
  S5: [["line_continuity", "Line", "%"]],
};

let last = null;
const trend = [];            // [{t, v}] motor temperature, last 180 s

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

// ---- marker drawing: the part grows as it passes each station ----------
function markerSvg(stage) {
  const body = '<rect x="18" y="5" width="92" height="16" rx="3" fill="#d4d8dd" stroke="#59626d" stroke-width="1.2"/>' +
               '<rect x="10" y="7" width="9" height="12" rx="2" fill="#59626d"/>';
  const ink = '<rect x="26" y="9.5" width="76" height="7" rx="2" fill="#1f4e8c"/>';
  const tip = '<path d="M110 8h8l10 5-10 5h-8z" fill="#1f4e8c" stroke="#16365f" stroke-width="1"/>';
  const cap = '<rect x="102" y="2.5" width="34" height="21" rx="4" fill="#2a3139"/><rect x="104" y="0.5" width="20" height="3" rx="1" fill="#2a3139"/>';
  let s = body;
  if (stage >= 1) s += ink;
  if (stage >= 2) s += tip;
  if (stage >= 3) s += cap;
  return `<svg viewBox="0 0 140 26" aria-hidden="true">${s}</svg>`;
}

// ---- rendering --------------------------------------------------------
function renderMimic(d) {
  const html = d.stations.map((st, i) => {
    const nok = st.last && !st.last.ok;
    const ok = st.serial && st.last && st.last.ok;
    const cls = ["station", nok ? "nok" : ok ? "ok" : "", st.faulted ? "faulted" : ""].join(" ");
    const meas = st.serial
      ? STATION_KEYS[st.id].filter(([k]) => k in st.measurements)
          .map(([k, label, unit]) => `${label} ${fmt2.format(st.measurements[k])} ${unit}`).join("<br>")
      : "";
    const part = st.serial ? markerSvg(i) : "";
    const why = nok ? `<div class="why" title="${esc(st.last.reason)}"><b>${esc(st.last.code)}</b> ${esc(st.last.serial)} rejected<span>${esc(st.last.reason.split(":")[0])}</span></div>` : "";
    return `<div class="${cls}">
      <span class="lamp" aria-hidden="true"></span>
      <span class="sid">${st.id}</span>
      <span class="sname">${esc(st.name)}</span>
      <div class="part">${part}</div>
      <span class="serial">${st.serial ? esc(st.serial) : "empty"}</span>
      <div class="meas">${meas}</div>${why}
    </div>`;
  }).join("");
  const c = d.counters;
  $("mimic").innerHTML = html + `<div class="bins">
      <div class="bin bin-good"><b>${fmt0.format(c.good)}</b><span>Good out</span></div>
      <div class="bin bin-bad"><b>${fmt0.format(c.defective)}</b><span>Reject bin</span></div></div>`;
  $("mimic").classList.toggle("running", d.state === "RUNNING");
}

function renderHeader(d) {
  $("statePill").dataset.state = d.state;
  $("stateText").textContent = d.state;
  const db = $("dbStatus");
  db.dataset.db = d.database;
  db.querySelector("b").textContent = { connected: "connected", error: "not reachable", off: "off" }[d.database];
  $("clock").textContent = fmtTime.format(new Date(d.time * 1000));

  const f = d.active_fault;
  $("faultBanner").hidden = !f;
  if (f) {
    $("faultTitle").textContent = `FAULT ${f.code}`;
    $("faultMsg").textContent = f.message;
    $("faultHint").textContent = {
      OVERTEMP: `Wait until the motor is below 55 °C, then press Reset`,
      INK_EMPTY: "Refill the ink tank, then press Reset",
      JAM: "Clear the jam: press Reset (the jammed part is scrapped)",
      ESTOP: "Check the line is safe, then press Reset",
    }[f.code] || "Press Reset";
  }
  const w = $("warnBanner");
  w.hidden = d.warnings.length === 0;
  w.innerHTML = d.warnings.map((x) => `<span>${esc(x)}</span>`).join("&emsp;");
}

function renderControls(d) {
  const s = d.state;
  $("btnStart").disabled = !(s === "IDLE" || s === "STOPPED");
  $("btnStop").disabled = s !== "RUNNING";
  $("btnReset").disabled = s === "RUNNING";
  const ink = $("inkFill");
  ink.style.width = `${Math.max(0, d.ink_level_pct)}%`;
  ink.classList.toggle("low", d.ink_level_pct <= d.limits.ink_low);
  ink.classList.toggle("empty", d.ink_level_pct <= 2);
  $("inkLevel").textContent = fmt1.format(Math.max(0, d.ink_level_pct));
  if (document.activeElement !== $("speed")) {
    $("speed").value = d.cycle_time;
    showSpeed(d.cycle_time);
  }
}

function renderKpis(d) {
  const c = d.counters;
  $("kProduced").textContent = fmt0.format(c.produced);
  $("kGood").textContent = fmt0.format(c.good);
  $("kDefective").textContent = fmt0.format(c.defective);
  $("kYield").textContent = fmt1.format(c.yield_pct);
  $("kRate").textContent = fmt0.format(d.rate_per_min);
  $("kMotor").textContent = fmt1.format(d.motor_temp);
  $("kInk").textContent = fmt1.format(d.ink_temp);
  const motorKpi = $("kMotor").closest(".kpi");
  motorKpi.classList.toggle("alarm", d.motor_temp >= d.limits.motor_trip);
  motorKpi.classList.toggle("alert", d.motor_temp >= d.limits.motor_warn && d.motor_temp < d.limits.motor_trip);
  const [lo, hi] = d.limits.ink_temp_range;
  $("kInk").closest(".kpi").classList.toggle("alert", d.ink_temp < lo || d.ink_temp > hi);
}

function renderDefects(d) {
  const rows = d.quality.recent_defects;
  $("cDefects").textContent = fmt0.format(d.counters.defective);
  $("defectEmpty").hidden = rows.length > 0;
  $("defectRows").closest(".table-wrap").hidden = rows.length === 0;
  $("defectRows").innerHTML = rows.map((x) => `<tr>
      <td class="mono">${fmtTime.format(new Date(x.timestamp * 1000))}</td>
      <td class="mono">${esc(x.serial)}</td><td>${esc(x.station)}</td>
      <td><span class="code">${esc(x.code)}</span></td><td>${esc(x.reason)}</td></tr>`).join("");
}

function renderEvents(d) {
  $("eventList").innerHTML = d.events.map((e) => `<li>
      <time>${fmtTime.format(new Date(e.timestamp * 1000))}</time>
      <span class="lvl lvl-${e.level}">${e.level}</span><span>${esc(e.message)}</span></li>`).join("");
}

function renderQuality(d) {
  const p = d.quality.pareto;
  $("paretoEmpty").hidden = p.length > 0;
  const max = Math.max(1, ...p.map((x) => x.count));
  $("pareto").innerHTML = p.map((x) => `<div class="pbar">
      <span class="pname" title="${esc(x.code)}">${esc(x.code)}</span>
      <span class="ptrack"><span class="pfill" style="display:block;width:${(100 * x.count / max).toFixed(1)}%"></span></span>
      <span class="pnum">${x.count}</span></div>`).join("");
  $("capRows").innerHTML = d.quality.capability.map((r) => {
    const cpkCls = r.cpk == null ? "" : r.cpk < 1 ? "cpk-bad" : r.cpk < 1.33 ? "cpk-mid" : "cpk-good";
    const lim = r.lsl != null ? `${r.lsl} to ${r.usl}` : "";
    return `<tr><td>${esc(r.parameter.replace(/_/g, " "))} (${esc(r.unit)})</td>
      <td class="num">${r.n}</td><td class="num">${r.mean ?? "–"}</td><td class="num">${r.std ?? "–"}</td>
      <td class="num">${lim}</td><td class="num ${cpkCls}">${r.cpk ?? "–"}</td></tr>`;
  }).join("");
}

function renderMaint(d) {
  const m = d.cmms;
  $("cWo").textContent = m.open_work_orders;
  $("mFaults").textContent = m.fault_count;
  $("mMtbf").textContent = m.mtbf_s ? `${fmt1.format(m.mtbf_s / 60)} min` : "–";
  $("mMttr").textContent = m.mttr_s ? `${fmt0.format(m.mttr_s)} s` : "–";
  $("pmBars").innerHTML = m.stations.map((s) => {
    const cls = s.pm_due_pct >= 100 ? "over" : s.pm_due_pct >= 80 ? "due" : "";
    return `<div class="pm-item"><b>${s.station} · ${esc(s.name)}</b>
      <div class="pm-track"><div class="pm-fill ${cls}" style="width:${Math.min(100, s.pm_due_pct)}%"></div></div>
      ${fmt0.format(s.cycles_since_pm)} / ${fmt0.format(s.pm_interval)} cycles since service<br>wear factor ${s.wear_factor}</div>`;
  }).join("");
  $("woEmpty").hidden = m.work_orders.length > 0;
  $("woRows").closest(".table-wrap").hidden = m.work_orders.length === 0;
  $("woRows").innerHTML = m.work_orders.map((w) => `<tr>
      <td class="num">${w.id}</td><td>${esc(w.station)}</td><td>${w.kind.toLowerCase()}</td>
      <td>${esc(w.description)}</td><td class="status-${w.status}">${w.status.toLowerCase()}</td>
      <td>${w.status === "OPEN" ? `<button class="btn-small" data-wo="${w.id}">Mark done</button>` : ""}</td></tr>`).join("");
}

function drawTrend(d) {
  const now = d.time;
  // the container clock can step back during a time sync: keep the series ordered
  if (!trend.length || now > trend[trend.length - 1].t) trend.push({ t: now, v: d.motor_temp });
  while (trend.length && now - trend[0].t > 180) trend.shift();
  const cv = $("trend");
  const dpr = window.devicePixelRatio || 1;
  const w = cv.clientWidth, h = cv.clientHeight;
  if (cv.width !== w * dpr) { cv.width = w * dpr; cv.height = h * dpr; }
  const g = cv.getContext("2d");
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  const lo = 20, hi = 85, padL = 34, padR = 8, padT = 8, padB = 18;
  const x = (t) => padL + (w - padL - padR) * (1 - (now - t) / 180);
  const y = (v) => padT + (h - padT - padB) * (1 - (v - lo) / (hi - lo));
  g.font = "11px Segoe UI, system-ui, sans-serif";
  g.fillStyle = "#59626d";
  g.strokeStyle = "#e3e6e9";
  g.lineWidth = 1;
  for (const v of [20, 40, 60, 80]) {
    g.beginPath(); g.moveTo(padL, y(v)); g.lineTo(w - padR, y(v)); g.stroke();
    g.fillText(`${v}`, 8, y(v) + 4);
  }
  g.fillText("−3 min", padL, h - 4);
  g.fillText("now", w - padR - 22, h - 4);
  const hline = (v, c) => { g.strokeStyle = c; g.setLineDash([5, 4]); g.beginPath(); g.moveTo(padL, y(v)); g.lineTo(w - padR, y(v)); g.stroke(); g.setLineDash([]); };
  hline(d.limits.motor_warn, "#b7791f");
  hline(d.limits.motor_trip, "#c0262d");
  g.strokeStyle = "#1b2026"; g.lineWidth = 2;
  g.beginPath();
  trend.forEach((p, i) => (i ? g.lineTo(x(p.t), y(p.v)) : g.moveTo(x(p.t), y(p.v))));
  g.stroke();
}

function render(d) {
  last = d;
  renderHeader(d); renderControls(d); renderMimic(d); renderKpis(d);
  renderDefects(d); renderEvents(d); renderQuality(d); renderMaint(d); drawTrend(d);
}

async function poll() {
  try {
    const r = await fetch("/api/status", { cache: "no-store" });
    if (!r.ok) throw new Error(r.statusText);
    render(await r.json());
  } catch (e) {
    toast("Lost connection to the line controller. Retrying…", true);
  } finally {
    setTimeout(poll, 500);
  }
}

// ---- commands -----------------------------------------------------------
let toastTimer;
function toast(msg, bad = false) {
  const t = $("toast");
  t.textContent = msg;
  t.classList.toggle("bad", bad);
  t.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove("show"), 3500);
}

async function post(url, body) {
  try {
    const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
    const j = await r.json();
    toast(j.message, !j.ok);
    return j;
  } catch (e) {
    toast("Command not sent: the line controller is not reachable", true);
  }
}

function command(name) {
  if (name === "reset" && last && last.state !== "FAULTED" && last.counters.produced > 0) {
    const dlg = $("confirmReset");
    dlg.returnValue = "";
    dlg.showModal();
    dlg.addEventListener("close", () => { if (dlg.returnValue === "ok") post("/api/command/reset"); }, { once: true });
    return;
  }
  post(`/api/command/${name}`);
}

document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-cmd]");
  if (b) { command(b.dataset.cmd); return; }
  const wo = e.target.closest("[data-wo]");
  if (wo) post(`/api/workorders/${wo.dataset.wo}/complete`);
});

$("btnInject").addEventListener("click", () => post(`/api/inject/${$("disturbance").value}`));

function showSpeed(v) {
  $("speedOut").textContent = `${fmt2.format(v)} s`;
  $("speedRate").textContent = fmt0.format(Math.round(60 / v));
}
$("speed").addEventListener("input", (e) => showSpeed(+e.target.value));
$("speed").addEventListener("change", (e) => post("/api/speed", { cycle_time: +e.target.value }));

// ---- tabs (state kept in the URL hash) -----------------------------------
const tabs = [...document.querySelectorAll('[role="tab"]')];
function selectTab(id, focus = false) {
  tabs.forEach((t) => {
    const on = t.id === id;
    t.setAttribute("aria-selected", on);
    t.tabIndex = on ? 0 : -1;
    $(t.getAttribute("aria-controls")).hidden = !on;
    if (on && focus) t.focus();
  });
  history.replaceState(null, "", `#${id.replace("tab-", "")}`);
}
tabs.forEach((t, i) => {
  t.addEventListener("click", () => selectTab(t.id));
  t.addEventListener("keydown", (e) => {
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
      const n = (i + (e.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length;
      selectTab(tabs[n].id, true);
    }
  });
});
const initial = `tab-${location.hash.slice(1)}`;
selectTab(tabs.some((t) => t.id === initial) ? initial : "tab-defects");

poll();
