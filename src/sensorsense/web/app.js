/* SensorSense dam viewer: BIM model in CesiumJS + per-instrument analytics.
 *
 * Sections
 *   1. API helpers and shared state
 *   2. 3D scene: BIM meshes, instruments, reservoir water
 *   3. Time playback: reservoir level and instrument colours per day
 *   4. Side panel: fleet list, instrument detail tabs, agent questions
 *   5. Charts (Chart.js) styled from the CSS tokens
 */
"use strict";

// ----------------------------------------------------------------- 1. API and state
const api = async (path, options) => {
  const res = await fetch(path, options);
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || res.statusText);
  return res.json();
};

const state = {
  model: null,
  enu: null,                 // Matrix4: local ENU metres -> Earth-fixed
  health: {},                // sensor_id -> /health result
  history: {},               // sensor_id -> {values, expected, sigma}
  dates: [],                 // daily timestamps shared by all histories
  level: [],                 // reservoir level per day
  day: 0,
  selected: null,
  tab: "overview",
  charts: [],
};
const LIFT = 0.5;            // keep the model just above the bare globe (avoids z-fighting)
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const statusColor = (s) => ({ OK: css("--status-good"), WATCH: css("--status-warning"),
  ALERT: css("--status-critical") }[s] || css("--status-driver"));
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const fmt = (v, d = 2) => (v === null || v === undefined || Number.isNaN(v) ? "–"
  : Number(v).toLocaleString(undefined, { maximumFractionDigits: d }));

// ----------------------------------------------------------------- 2. 3D scene
const viewer = new Cesium.Viewer("cesium", {
  baseLayer: false,                       // no imagery service needed: the BIM is the scene
  terrainProvider: new Cesium.EllipsoidTerrainProvider(),
  baseLayerPicker: false, geocoder: false, timeline: false, animation: false,
  sceneModePicker: false, navigationHelpButton: false, fullscreenButton: false,
  infoBox: false, homeButton: true,
});
viewer.scene.globe.baseColor = Cesium.Color.fromCssColorString("#cfd2c2");
viewer.scene.skyAtmosphere.show = true;

const local = (p) => Cesium.Matrix4.multiplyByPoint(
  state.enu, new Cesium.Cartesian3(p[0], p[1], p[2] + LIFT), new Cesium.Cartesian3());

function addElement(el) {
  const positions = new Float64Array(el.mesh.positions);
  const geometry = new Cesium.Geometry({
    attributes: {
      position: new Cesium.GeometryAttribute({
        componentDatatype: Cesium.ComponentDatatype.DOUBLE,
        componentsPerAttribute: 3, values: positions,
      }),
    },
    indices: Uint32Array.from(el.mesh.indices),
    primitiveType: Cesium.PrimitiveType.TRIANGLES,
    boundingSphere: Cesium.BoundingSphere.fromVertices(positions),
  });
  Cesium.GeometryPipeline.computeNormal(geometry);
  const color = Cesium.Color.fromCssColorString(el.color).withAlpha(el.opacity);
  el.primitive = viewer.scene.primitives.add(new Cesium.Primitive({
    geometryInstances: new Cesium.GeometryInstance({
      geometry, id: el.id,
      modelMatrix: Cesium.Matrix4.multiplyByTranslation(
        state.enu, new Cesium.Cartesian3(0, 0, LIFT), new Cesium.Matrix4()),
      attributes: { color: Cesium.ColorGeometryInstanceAttribute.fromColor(color) },
    }),
    appearance: new Cesium.PerInstanceColorAppearance({
      translucent: el.opacity < 1, closed: false, faceForward: true }),
    asynchronous: false,
  }));
}

function setElementOpacity(id, alpha) {
  const el = state.model.elements.find((e) => e.id === id);
  const attrs = el?.primitive?.getGeometryInstanceAttributes(id);
  if (attrs) attrs.color = Cesium.ColorGeometryInstanceAttribute.toValue(
    Cesium.Color.fromCssColorString(el.color).withAlpha(alpha));
}

function addInstruments() {
  for (const inst of state.model.instruments) {
    viewer.entities.add({
      id: inst.id,
      position: local(inst.position),
      point: { pixelSize: 13, color: Cesium.Color.GRAY, outlineColor: Cesium.Color.WHITE,
        outlineWidth: 2, disableDepthTestDistance: Number.POSITIVE_INFINITY },
      label: { text: inst.id, font: "12px system-ui, sans-serif",
        fillColor: Cesium.Color.WHITE, showBackground: true,
        backgroundColor: Cesium.Color.fromCssColorString("#1a1a19").withAlpha(0.75),
        pixelOffset: new Cesium.Cartesian2(0, -18),
        disableDepthTestDistance: Number.POSITIVE_INFINITY,
        distanceDisplayCondition: new Cesium.DistanceDisplayCondition(0, 2500) },
    });
  }
}

function addWater() {
  const site = state.model.site;
  const [e0, e1] = site.reservoir_extent.east;
  const n0 = site.reservoir_extent.north[0];
  const height = () => (state.level[state.day] ?? site.full_supply_level) - site.datum_level;
  // The water edge meets the upstream face of the embankment at the current level.
  const corners = () => {
    const nEdge = -(site.crest_width / 2 + site.upstream_slope * (site.crest_level
      - (state.level[state.day] ?? site.full_supply_level)));
    return [[e0, n0], [e1, n0], [e1, nEdge], [e0, nEdge]].map(([e, n]) => local([e, n, 0]));
  };
  viewer.entities.add({
    id: "reservoir",
    polygon: {
      hierarchy: new Cesium.CallbackProperty(() => new Cesium.PolygonHierarchy(corners()), false),
      height: new Cesium.CallbackProperty(() => height() + LIFT, false),
      material: Cesium.Color.fromCssColorString("#2f6fa8").withAlpha(0.72),
    },
  });
}

function flyHome() {
  const o = state.model.site.origin;
  viewer.camera.setView({
    destination: Cesium.Cartesian3.fromDegrees(o.longitude + 0.0035, o.latitude + 0.0068, 330),
    orientation: { heading: Cesium.Math.toRadians(200), pitch: Cesium.Math.toRadians(-27) },
  });
}

viewer.screenSpaceEventHandler.setInputAction((click) => {
  const picked = viewer.scene.pick(click.position);
  if (!picked) return;
  if (picked.id instanceof Cesium.Entity && picked.id.id !== "reservoir") {
    selectSensor(picked.id.id);
  } else if (typeof picked.id === "string") {
    showElement(picked.id);
  }
}, Cesium.ScreenSpaceEventType.LEFT_CLICK);

// ----------------------------------------------------------------- 3. time playback
function statusOnDay(id) {
  const h = state.health[id];
  if (!h) return null;
  if (state.day === state.dates.length - 1) return h.status;     // today: full assessment
  const hist = state.history[id];
  if (!hist) return "DRIVER";
  const v = hist.values[state.day], e = hist.expected[state.day];
  if (v === null || e === null) return "OK";
  const z = Math.abs((v - e) / hist.sigma);
  return z >= 5 ? "ALERT" : z >= 3 ? "WATCH" : "OK";
}

function setDay(i) {
  state.day = i;
  document.getElementById("day").value = i;
  document.getElementById("day-label").textContent = (state.dates[i] || "").slice(0, 10);
  document.getElementById("level-label").textContent =
    `reservoir ${fmt(state.level[i], 2)} m`;
  for (const inst of state.model.instruments) {
    const entity = viewer.entities.getById(inst.id);
    const status = inst.properties.role === "driver" ? "DRIVER" : statusOnDay(inst.id);
    entity.point.color = Cesium.Color.fromCssColorString(statusColor(status));
  }
  for (const chart of state.charts) if (chart.options.plugins.cursor) chart.update("none");
}

let timer = null;
document.getElementById("day").addEventListener("input", (e) => setDay(Number(e.target.value)));
document.getElementById("play").addEventListener("click", (e) => {
  if (timer) { clearInterval(timer); timer = null; e.target.textContent = "▶"; return; }
  if (state.day >= state.dates.length - 1) setDay(0);
  e.target.textContent = "❚❚";
  timer = setInterval(() => {
    const next = Math.min(state.day + 3, state.dates.length - 1);
    setDay(next);
    if (next === state.dates.length - 1) { clearInterval(timer); timer = null;
      e.target.textContent = "▶"; }
  }, 60);
});
document.getElementById("xray").addEventListener("change", (e) => {
  setElementOpacity("embankment", e.target.checked ? 0.55 : 1.0);
});

// ----------------------------------------------------------------- 4. side panel
function renderFleet(fleet) {
  const counts = document.getElementById("fleet-counts");
  counts.innerHTML = ["ALERT", "WATCH", "OK"].map((s) =>
    `<span class="badge ${s}">${fleet.counts[s]} ${s}</span>`).join("");
  const order = { ALERT: 0, WATCH: 1, OK: 2 };
  const rows = [...fleet.sensors].sort((a, b) => order[a.status] - order[b.status]
    || a.sensor_id.localeCompare(b.sensor_id));
  document.getElementById("fleet").innerHTML = rows.map((r) => `
    <li data-id="${r.sensor_id}" class="${r.sensor_id === state.selected ? "selected" : ""}">
      <strong>${r.sensor_id}</strong>
      <span class="kind">${esc(r.kind.replace("_", " "))}</span>
      <span class="badge ${r.status}">${r.status}</span>
    </li>`).join("");
  document.querySelectorAll("#fleet li").forEach((li) =>
    li.addEventListener("click", () => selectSensor(li.dataset.id)));
}

function showElement(id) {
  const el = state.model.elements.find((e) => e.id === id);
  if (!el) return;
  document.getElementById("detail").hidden = true;
  const box = document.getElementById("element");
  box.hidden = false;
  const rows = Object.entries(el.properties).map(([k, v]) =>
    `<tr><th>${esc(k)}</th><td>${esc(v)}</td></tr>`).join("");
  const hosted = state.model.instruments.filter((i) => i.host_element === id).map((i) => i.id);
  box.innerHTML = `<h2>${esc(id.replace("_", " "))}</h2>
    <div class="muted">${esc(el.ifc_class)} · GlobalId <span class="mono">${esc(el.global_id)}</span></div>
    <table class="kv">${rows}</table>
    <p class="chart-note">Instruments hosted: ${hosted.join(", ") || "none"}</p>`;
}

async function selectSensor(id) {
  state.selected = id;
  document.getElementById("element").hidden = true;
  document.querySelectorAll("#fleet li").forEach((li) =>
    li.classList.toggle("selected", li.dataset.id === id));
  const inst = state.model.instruments.find((i) => i.id === id);
  const h = state.health[id];
  const isDriver = inst.properties.role === "driver";
  document.getElementById("detail").hidden = false;
  document.getElementById("d-title").textContent =
    `${id} · ${inst.properties.kind.replace("_", " ")}`;
  document.getElementById("d-desc").textContent =
    `${inst.properties.description} (zone: ${inst.properties.zone}, host: ${inst.host_element})`;
  const badge = document.getElementById("d-status");
  badge.className = `badge ${h.status}`;
  badge.textContent = h.status;
  document.getElementById("d-reasons").innerHTML = (h.reasons.length ? h.reasons
    : ["Behaving as the reservoir, rainfall and season predict."])
    .map((r) => `<li>${esc(r)}</li>`).join("");
  document.querySelectorAll(".tabs button").forEach((b) => {
    b.hidden = isDriver && b.dataset.tab !== "overview" && b.dataset.tab !== "quality";
  });
  viewer.flyTo(viewer.entities.getById(id), { duration: 1.2,
    offset: new Cesium.HeadingPitchRange(Cesium.Math.toRadians(200),
      Cesium.Math.toRadians(-25), 180) });
  renderTab(isDriver && !["overview", "quality"].includes(state.tab) ? "overview" : state.tab);
}

document.querySelectorAll(".tabs button").forEach((b) =>
  b.addEventListener("click", () => renderTab(b.dataset.tab)));

const TABS = { overview: tabOverview, rca: tabRca, lag: tabLag, hysteresis: tabHysteresis,
  forecast: tabForecast, quality: tabQuality };

async function renderTab(tab) {
  state.tab = tab;
  document.querySelectorAll(".tabs button").forEach((b) =>
    b.classList.toggle("active", b.dataset.tab === tab));
  destroyCharts();
  const body = document.getElementById("tab-body");
  const id = state.selected;
  body.innerHTML = `<div class="loading">Computing ${tab}…</div>`;
  try {
    const html = await TABS[tab](id, body);
    if (state.selected === id && state.tab === tab && typeof html === "string") {
      body.innerHTML = html;
    }
  } catch (err) {
    body.innerHTML = `<div class="loading">Could not compute: ${esc(err.message)}</div>`;
  }
}

async function tabOverview(id, body) {
  const unit = state.model.instruments.find((i) => i.id === id).properties.unit;
  const hist = state.history[id];
  const series = hist ? null : await api(`/sensors/${id}/series?freq=D`);
  const cps = hist ? await api(`/sensors/${id}/changepoints?on=residual`) : { changepoints: [] };
  const h = state.health[id];
  body.innerHTML = `
    <p class="chart-note">${hist ? "Daily reading vs the load-based expectation (HST model "
      + "fitted on the first year). Dashed verticals: PELT changepoints in the residual." :
      "Daily driver readings."}</p>
    <div class="chart-box"><canvas id="c-main" aria-label="Time series chart"></canvas></div>
    <table class="kv">
      <tr><th>Latest</th><td class="num">${fmt(h.latest ?? series?.values.at(-1))} ${esc(unit)}</td></tr>
      ${h.residual_z_30d !== undefined ? `<tr><th>Residual (30-day mean)</th>
        <td class="num">${fmt(h.residual_z_30d, 1)} σ</td></tr>
        <tr><th>Baseline fit (R², reference year)</th><td class="num">${fmt(h.baseline_r2, 3)}</td></tr>
        <tr><th>Design alert level</th><td class="num">${fmt(h.alert_level)} ${esc(unit)}</td></tr>` : ""}
      <tr><th>Changepoints</th><td>${cps.changepoints.map((c) => c.slice(0, 10)).join(", ") || "none"}</td></tr>
    </table>`;
  const values = hist ? hist.values : series.values;
  const datasets = [{ label: `Observed (${unit})`, data: values, color: css("--series-1") }];
  if (hist) datasets.push({ label: "Expected from loads", data: hist.expected,
    color: css("--baseline"), dash: [5, 4] });
  lineChart("c-main", state.dates, datasets, { unit, markers: cps.changepoints, cursor: true });
}

async function tabRca(id) {
  const r = await api(`/sensors/${id}/rca`);
  const hyps = r.hypotheses.map((hp) => `
    <div class="hyp">
      <div class="hyp-head"><span>${esc(hp.title)}</span>
        <span class="mono">${Math.round(hp.support * 100)}%</span></div>
      <div class="bar" role="img" aria-label="support ${Math.round(hp.support * 100)} percent">
        <span style="width:${Math.max(2, hp.support * 100)}%"></span></div>
      <span class="pill">${esc(hp.category)}</span>
      ${hp.evidence_for.length ? `<ul>${hp.evidence_for.map((e) => `<li>${esc(e)}</li>`).join("")}</ul>` : ""}
      ${hp.evidence_against.length ? `<ul class="against">${hp.evidence_against.map((e) =>
        `<li>against: ${esc(e)}</li>`).join("")}</ul>` : ""}
    </div>`).join("");
  const top = r.hypotheses[0];
  const parts = Object.entries(r.attribution.parts).map(([k, v]) =>
    `<tr><th>${esc(k)}</th><td class="num">${fmt(v, 3)}</td></tr>`).join("");
  return `
    <p><strong>${esc(r.summary)}</strong></p>
    ${r.onset ? `<p class="chart-note">Onset (first residual changepoint): ${r.onset.slice(0, 10)}</p>` : ""}
    <h3 class="section-title">Hypotheses (share of evidence score)</h3>${hyps}
    <h3 class="section-title">Recommended actions</h3>
    <ul>${top.recommended_actions.map((a) => `<li>${esc(a)}</li>`).join("")}</ul>
    <h3 class="section-title">Change since the reference year, by load group</h3>
    <table class="kv">${parts}<tr><th>total</th><td class="num">${fmt(r.attribution.total_change, 3)}</td></tr></table>
    <h3 class="section-title">Neighbouring instruments</h3>
    <table class="kv">${r.neighbours.map((n) => `<tr><th>${n.sensor_id}</th><td>${esc(n.kind)}</td>
      <td><span class="badge ${n.status}">${n.status}</span></td>
      <td class="num">${fmt(n.residual_z_30d, 1)} σ</td></tr>`).join("")}</table>
    <h3 class="section-title">Runbook references</h3>
    ${r.runbook_citations.map((c) => `<div class="cite"><strong>${esc(c.source)} › ${esc(c.heading)}</strong><br>${esc(c.text)}</div>`).join("")}`;
}

async function tabLag(id) {
  const drivers = state.model.instruments.find((i) => i.id === id).drivers || [];
  const results = await Promise.all(drivers.map((d) =>
    api(`/sensors/${id}/lag?driver=${d}`).catch((e) => ({ driver: d, error: e.message }))));
  if (!results.length) return `<p class="loading">This instrument has no modelled drivers.</p>`;
  return `<p class="chart-note">Lag is accepted only when at least 3 of 4 independent methods
    agree; otherwise it is reported as inconclusive rather than guessed.</p>` +
    results.map((r) => r.error ? `<p>${esc(r.driver)}: ${esc(r.error)}</p>` : `
    <h3 class="section-title">${esc(r.driver)} (${esc(r.resolution)} resolution)</h3>
    <p><strong>${r.accepted ? `Lag ≈ ${fmt(r.lag_hours, 0)} h` : "Inconclusive"}</strong>
      <span class="pill">${esc(r.agreement)} methods agree</span></p>
    <table class="kv"><tr><th>Method</th><th>Lag (h)</th><th>Detail</th></tr>
    ${Object.entries(r.methods).map(([m, v]) => `<tr><td>${m}${r.agreeing_methods.includes(m)
      ? " ✓" : ""}</td><td class="num">${fmt(v.lag_hours, 0)}</td><td class="muted">${esc(
      v.peak_corr !== undefined ? `peak r ${v.peak_corr}` : v.f_stat !== undefined
      ? `F ${v.f_stat}` : v.importance_share !== undefined ? `importance ${v.importance_share}`
      : `path ${v.path_length}`)}</td></tr>`).join("")}</table>`).join("");
}

async function tabHysteresis(id, body) {
  const kind = state.model.instruments.find((i) => i.id === id).properties.kind;
  const load = ["joint_meter", "soil_moisture"].includes(kind) ? "temperature" : "reservoir";
  const r = await api(`/sensors/${id}/hysteresis?load=${load}&include_loop=true`);
  if (!r.metrics || !Object.keys(r.metrics).length) return `<p class="loading">${esc(r.note)}</p>`;
  const unit = state.model.instruments.find((i) => i.id === id).properties.unit;
  const rows = Object.entries(r.metrics).map(([k, v]) =>
    `<tr><th title="${esc(r.descriptions[k])}">${esc(k.replaceAll("_", " "))}</th>
     <td class="num">${fmt(v, 4)}</td></tr>`).join("");
  body.innerHTML = `
    <p class="chart-note">Response vs ${esc(load)} (${esc(r.load_sensor)}), daily. Colour runs
      light (older) to dark (recent). ${r.metrics.n_cycles} complete cycles,
      ${r.n_metrics} metrics; hover a metric name for its definition.</p>
    <div class="chart-box square"><canvas id="c-loop" aria-label="Hysteresis loop"></canvas></div>
    <table class="kv">${rows}</table>`;
  loopChart("c-loop", r.loop, load === "reservoir" ? "Reservoir level (m)" : "Air temperature (°C)",
    `${id} (${unit})`);
}

async function tabForecast(id, body) {
  const r = await api(`/sensors/${id}/forecast?horizon_hours=72`);
  const unit = state.model.instruments.find((i) => i.id === id).properties.unit;
  body.innerHTML = `
    <p class="chart-note">${esc(r.method)}. Shaded: ${Math.round(r.coverage_target * 100)}%
      prediction interval, calibrated on held-out recent data rather than assumed.</p>
    <div class="chart-box"><canvas id="c-fc" aria-label="Forecast chart"></canvas></div>
    <table class="kv"><tr><th>Horizon</th><th>Forecast</th><th>Interval</th></tr>
    ${r.points.filter((_, i) => i % 2 === 1).map((p) => `<tr><td>+${p.horizon_hours} h</td>
      <td class="num">${fmt(p.yhat, 3)}</td><td class="num">${fmt(p.lower, 3)} – ${fmt(p.upper, 3)}
      ${esc(unit)}</td></tr>`).join("")}</table>`;
  forecastChart("c-fc", r, unit);
}

async function tabQuality(id) {
  const q = await api(`/sensors/${id}/quality`);
  const item = (name, v) => `<tr><th>${name}</th><td>${v ? `<span class="badge WATCH">found</span>
    <span class="muted mono">${esc(JSON.stringify(v).slice(0, 160))}</span>`
    : `<span class="badge OK">none</span>`}</td></tr>`;
  return `<p class="chart-note">Checks on the last ${q.window_days} days of raw hourly readings.</p>
    <table class="kv">${item("Gaps", q.gaps.length ? q.gaps : null)}${item("Stuck value", q.flatline)}
    ${item("Spikes", q.spikes.length ? q.spikes : null)}${item("Abrupt step", q.step)}
    ${item("Out of range", q.out_of_range)}</table>`;
}

document.getElementById("ask").addEventListener("submit", async (e) => {
  e.preventDefault();
  const q = document.getElementById("question").value.trim();
  if (q.length < 3) return;
  const box = document.getElementById("answer");
  box.hidden = false;
  box.textContent = "Thinking…";
  try {
    const r = await api("/ask", { method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ question: q }) });
    box.textContent = `${r.answer}\n\n(${r.mode} mode · tools: ${r.tool_calls.map((c) => c.tool).join(", ") || "none"})`;
  } catch (err) { box.textContent = `Error: ${err.message}`; }
});

// ----------------------------------------------------------------- 5. charts
function destroyCharts() { state.charts.forEach((c) => c.destroy()); state.charts = []; }

const markerPlugin = {
  id: "markers",
  afterDatasetsDraw(chart) {
    const { ctx, chartArea, scales } = chart;
    const opts = chart.options.plugins;
    ctx.save();
    ctx.setLineDash([3, 3]);
    ctx.strokeStyle = css("--text-muted");
    ctx.lineWidth = 1;
    for (const m of opts.markers?.dates || []) {
      const idx = chart.data.labels.indexOf(m.slice(0, 10));
      if (idx < 0) continue;
      const x = scales.x.getPixelForValue(idx);
      ctx.beginPath(); ctx.moveTo(x, chartArea.top); ctx.lineTo(x, chartArea.bottom); ctx.stroke();
    }
    if (opts.cursor) {   // selected date from the time slider
      ctx.setLineDash([]);
      ctx.strokeStyle = css("--text-secondary");
      const x = scales.x.getPixelForValue(state.day);
      ctx.beginPath(); ctx.moveTo(x, chartArea.top); ctx.lineTo(x, chartArea.bottom); ctx.stroke();
    }
    ctx.restore();
  },
};

function baseOptions(yTitle) {
  const grid = css("--grid"), text = css("--text-secondary");
  return {
    responsive: true, maintainAspectRatio: false, animation: false,
    interaction: { mode: "index", intersect: false },
    plugins: {
      legend: { labels: { color: text, boxWidth: 14, boxHeight: 2 } },
      tooltip: { backgroundColor: css("--surface-2"), titleColor: css("--text-primary"),
        bodyColor: css("--text-primary"), borderColor: css("--border"), borderWidth: 1 },
    },
    scales: {
      x: { ticks: { color: text, maxTicksLimit: 6, maxRotation: 0 }, grid: { color: grid } },
      y: { title: { display: !!yTitle, text: yTitle, color: text }, ticks: { color: text },
        grid: { color: grid } },
    },
  };
}

function lineChart(canvasId, dates, datasets, { unit, markers = [], cursor = false } = {}) {
  const options = baseOptions(unit);
  options.plugins.markers = { dates: markers };
  options.plugins.cursor = cursor;
  options.plugins.legend.display = datasets.length > 1;
  state.charts.push(new Chart(document.getElementById(canvasId), {
    type: "line",
    data: { labels: dates.map((d) => d.slice(0, 10)),
      datasets: datasets.map((d) => ({ label: d.label, data: d.data, borderColor: d.color,
        backgroundColor: d.color, borderWidth: 2, borderDash: d.dash || [], pointRadius: 0,
        pointHoverRadius: 4, spanGaps: true })) },
    options, plugins: [markerPlugin],
  }));
}

function loopChart(canvasId, loop, xTitle, yTitle) {
  // One hue, light (older) -> dark (recent): a sequential encoding of time.
  const ramp = ["#b7d3f6", "#86b6ef", "#5598e7", "#2a78d6", "#1c5cab", "#104281"];
  const n = loop.load.length;
  const colors = loop.load.map((_, i) => ramp[Math.min(ramp.length - 1,
    Math.floor((i / n) * ramp.length))]);
  const options = baseOptions(yTitle);
  options.interaction = { mode: "nearest", intersect: false };
  options.plugins.legend.display = false;
  options.scales.x.type = "linear";
  options.scales.x.title = { display: true, text: xTitle, color: css("--text-secondary") };
  options.plugins.tooltip.callbacks = { label: (c) =>
    `${loop.timestamps[c.dataIndex].slice(0, 10)}: load ${c.parsed.x}, response ${c.parsed.y}` };
  state.charts.push(new Chart(document.getElementById(canvasId), {
    type: "scatter",
    data: { datasets: [{ data: loop.load.map((x, i) => ({ x, y: loop.response[i] })),
      pointRadius: 2, pointHoverRadius: 5, pointBackgroundColor: colors,
      pointBorderWidth: 0, showLine: true, borderColor: css("--grid"), borderWidth: 1 }] },
    options,
  }));
}

function forecastChart(canvasId, r, unit) {
  const labels = r.points.map((p) => `+${p.horizon_hours} h`);
  const options = baseOptions(unit);
  options.plugins.legend.labels.filter = (item) => item.text !== "lower";
  state.charts.push(new Chart(document.getElementById(canvasId), {
    type: "line",
    data: { labels, datasets: [
      { label: "lower", data: r.points.map((p) => p.lower), borderWidth: 0, pointRadius: 0,
        fill: false },
      { label: `${Math.round(r.coverage_target * 100)}% interval`,
        data: r.points.map((p) => p.upper), borderWidth: 0, pointRadius: 0, fill: "-1",
        backgroundColor: css("--series-1-soft") },
      { label: "Forecast", data: r.points.map((p) => p.yhat), borderColor: css("--series-1"),
        backgroundColor: css("--series-1"), borderWidth: 2, pointRadius: 2 },
    ] },
    options,
  }));
}

// ----------------------------------------------------------------- start-up
async function init() {
  state.model = await api("/bim/model");
  document.getElementById("dam-name").textContent = state.model.project.name;
  const o = state.model.site.origin;
  state.enu = Cesium.Transforms.eastNorthUpToFixedFrame(
    Cesium.Cartesian3.fromDegrees(o.longitude, o.latitude, o.height));
  state.model.elements.forEach(addElement);
  addInstruments();
  flyHome();

  const sensors = await api("/sensors");
  for (const s of sensors.sensors) {
    state.model.instruments.find((i) => i.id === s.sensor_id).drivers = s.drivers;
  }
  const [fleet, level] = await Promise.all([api("/fleet/status"),
    api("/sensors/RL-01/series?freq=D")]);
  state.dates = level.timestamps;
  state.level = level.values;
  const slider = document.getElementById("day");
  slider.max = state.dates.length - 1;
  addWater();
  renderFleet(fleet);

  const ids = fleet.sensors.map((s) => s.sensor_id);
  const healths = await Promise.all(ids.map((id) => api(`/sensors/${id}/health`)));
  healths.forEach((h) => { state.health[h.sensor_id] = h; });
  const responses = ids.filter((id) => state.health[id].residual_sigma !== undefined);
  const series = await Promise.all(responses.map((id) => api(`/sensors/${id}/series?freq=D`)));
  series.forEach((s) => {
    state.history[s.sensor_id] = { values: s.values, expected: s.expected,
      sigma: state.health[s.sensor_id].residual_sigma };
  });
  setDay(state.dates.length - 1);
  selectSensor(fleet.sensors.find((s) => s.status === "ALERT")?.sensor_id || ids[0]);
}

init().catch((err) => {
  document.getElementById("tab-body").textContent = `Failed to load: ${err.message}`;
  console.error(err);
});
