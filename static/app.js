// ReliefSwarm dashboard. All server data is rendered with textContent /
// setAttribute only (never innerHTML), so agent or user text cannot inject markup.
"use strict";

const POLL_MS = 2000;
const SVG_NS = "http://www.w3.org/2000/svg";
const BOUNDS = { latMin: 12.88, latMax: 13.18, lonMin: 80.04, lonMax: 80.34 };
const VIEW = { w: 600, h: 620, pad: 34 };
const PX_PER_KM = (VIEW.h - 2 * VIEW.pad) / ((BOUNDS.latMax - BOUNDS.latMin) * 111.2);
const STORM_RADIUS_KM = 7;
const ROAD_STYLE = {
  open: { stroke: "#7d8ea3", dash: "", width: 3 },
  risky: { stroke: "#f5b83d", dash: "8 5", width: 3.5 },
  flooded: { stroke: "#4ea8ff", dash: "2 5", width: 4.5 },
  blocked: { stroke: "#ff5d5d", dash: "10 6", width: 3.5 },
};
const VEHICLE_COLOUR = { truck: "#f5b83d", van: "#5eead4", boat: "#7cc4ff" };
const PHASE_TEXT = { idle: "Idle", to_pickup: "To pickup", to_dropoff: "Delivering" };

const $ = (id) => document.getElementById(id);
const state = { zones: new Map(), roads: [], initialised: false, lastAlertTick: -1, vehicles: new Map() };

// ------------------------------------------------------------------ helpers
function el(tag, props = {}, children = []) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key === "text") node.textContent = value;
    else if (key === "className") node.className = value;
    else node.setAttribute(key, value);
  }
  for (const child of children) node.append(child);
  return node;
}

function svg(tag, attrs = {}) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, String(value));
  return node;
}

function project(lat, lon) {
  const x = VIEW.pad + ((lon - BOUNDS.lonMin) / (BOUNDS.lonMax - BOUNDS.lonMin)) * (VIEW.w - 2 * VIEW.pad);
  const y = VIEW.pad + ((BOUNDS.latMax - lat) / (BOUNDS.latMax - BOUNDS.latMin)) * (VIEW.h - 2 * VIEW.pad);
  return [x, y];
}

function zoneName(id) {
  return state.zones.get(id)?.name ?? id;
}

function fmtItems(items) {
  const parts = Object.entries(items || {}).filter(([, q]) => q > 0).map(([k, q]) => `${q} ${k}`);
  return parts.length ? parts.join(", ") : "–";
}

function hazardLabel(h) {
  if (h >= 0.8) return "Flooded";
  if (h >= 0.5) return "Rising";
  return "Clear";
}

async function api(path, body) {
  const options = body === undefined
    ? { method: "GET" }
    : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  const response = await fetch(path, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join("; ") : data.detail;
    throw new Error(detail || `Request failed (${response.status})`);
  }
  return data;
}

function setStatus(message, kind = "") {
  const node = $("form-status");
  node.textContent = message;
  node.className = `form-status ${kind}`;
}

// ------------------------------------------------------------------ map
const map = $("map");
const layers = {};

function initMap() {
  const defs = svg("defs");
  const grad = svg("radialGradient", { id: "storm-grad" });
  grad.append(svg("stop", { offset: "0%", "stop-color": "#4ea8ff", "stop-opacity": "0.45" }));
  grad.append(svg("stop", { offset: "100%", "stop-color": "#4ea8ff", "stop-opacity": "0" }));
  defs.append(grad);
  map.append(defs);
  for (const name of ["storm", "roads", "zones", "vehicles"]) {
    layers[name] = svg("g", { "aria-hidden": "true" });
    map.append(layers[name]);
  }
  const seaX = VIEW.w - 14;
  const sea = svg("text", { x: seaX, y: VIEW.h / 2, class: "map-label", "text-anchor": "middle", "aria-hidden": "true" });
  sea.textContent = "Bay of Bengal";
  sea.setAttribute("transform", `rotate(90 ${seaX} ${VIEW.h / 2})`);
  map.append(sea);
}

function drawStorm(storm) {
  layers.storm.replaceChildren();
  if (!storm) return;
  const [x, y] = project(storm.lat, storm.lon);
  layers.storm.append(svg("circle", { cx: x, cy: y, r: STORM_RADIUS_KM * PX_PER_KM * 2.2, fill: "url(#storm-grad)" }));
  layers.storm.append(svg("circle", { cx: x, cy: y, r: 5, fill: "#4ea8ff" }));
}

function drawRoads(roads) {
  layers.roads.replaceChildren();
  for (const road of roads) {
    const a = state.zones.get(road.a);
    const b = state.zones.get(road.b);
    const [x1, y1] = project(a.lat, a.lon);
    const [x2, y2] = project(b.lat, b.lon);
    const style = ROAD_STYLE[road.status] || ROAD_STYLE.open;
    layers.roads.append(svg("line", {
      x1, y1, x2, y2, stroke: style.stroke, "stroke-width": style.width,
      "stroke-dasharray": style.dash, "stroke-linecap": "round",
    }));
  }
}

function drawZones(zones, suppliers) {
  layers.zones.replaceChildren();
  const supplierZones = new Set(suppliers.map((s) => s.zone));
  for (const zone of zones) {
    const [x, y] = project(zone.lat, zone.lon);
    const r = 9 + zone.hazard * 16;
    layers.zones.append(svg("circle", {
      cx: x, cy: y, r, fill: "#4ea8ff", "fill-opacity": (0.12 + zone.hazard * 0.6).toFixed(2),
      stroke: zone.shelter ? "#f97316" : "#4ea8ff", "stroke-width": zone.shelter ? 2.5 : 1,
    }));
    if (supplierZones.has(zone.id)) {
      layers.zones.append(svg("rect", { x: x - 7, y: y - 7, width: 14, height: 14, fill: "#123", stroke: "#4ade80", "stroke-width": 2.5 }));
    }
    const label = svg("text", { x: x + 12, y: y - 10, class: "map-label" });
    label.textContent = zone.name;
    layers.zones.append(label);
  }
}

function vehiclePosition(v) {
  const from = state.zones.get(v.zone);
  let [x, y] = project(from.lat, from.lon);
  if (v.next) {
    const to = state.zones.get(v.next);
    const road = state.roads.find((r) => (r.a === v.zone && r.b === v.next) || (r.b === v.zone && r.a === v.next));
    const t = road ? Math.min(1, v.progress_km / road.km) : 0;
    const [x2, y2] = project(to.lat, to.lon);
    x += (x2 - x) * t;
    y += (y2 - y) * t;
  }
  return [x, y];
}

function drawVehicles(vehicles) {
  const seen = new Set();
  vehicles.forEach((v, i) => {
    seen.add(v.id);
    let group = state.vehicles.get(v.id);
    if (!group) {
      group = svg("g", { class: "veh" });
      const shape = v.kind === "boat"
        ? svg("path", { d: "M-11 -3 L11 -3 L7 6 L-7 6 Z" })
        : svg("rect", { x: -11, y: -7, width: 22, height: 14, rx: 3 });
      shape.setAttribute("fill", VEHICLE_COLOUR[v.kind]);
      shape.setAttribute("stroke", "#000");
      const label = svg("text", { class: "veh-label", "text-anchor": "middle", y: 3 });
      label.textContent = v.id.replace("-", "");
      group.append(shape, label);
      layers.vehicles.append(group);
      state.vehicles.set(v.id, group);
    }
    const [x, y] = vehiclePosition(v);
    const jitter = v.next ? 0 : ((i % 3) - 1) * 9; // spread parked vehicles
    group.style.transform = `translate(${x + jitter}px, ${y + 14 + jitter}px)`;
    group.setAttribute("opacity", v.phase === "idle" ? "0.55" : "1");
  });
  for (const [id, group] of state.vehicles) {
    if (!seen.has(id)) { group.remove(); state.vehicles.delete(id); }
  }
}

// ------------------------------------------------------------------ tables
function renderRows(tbodyId, rows) {
  $(tbodyId).replaceChildren(...rows);
}

function pill(text, cls) {
  return el("span", { className: `pill ${cls}`, text });
}

function renderTables(s) {
  renderRows("zone-rows", s.zones.map((z) => el("tr", {}, [
    el("th", { scope: "row", text: z.name }),
    el("td", { className: "num", text: z.hazard.toFixed(2) }),
    el("td", { text: hazardLabel(z.hazard) }),
    el("td", { className: "num", text: z.live_rain_mm.toFixed(1) }),
  ])));

  const orders = s.orders.length ? s.orders.map((o) => el("tr", {}, [
    el("th", { scope: "row", text: o.id }),
    el("td", { text: zoneName(o.destination) }),
    el("td", {}, [pill(o.priority, `p-${o.priority}`)]),
    el("td", {}, [pill(o.status, `s-${o.status}`)]),
    el("td", { text: Object.keys(o.requested).map((k) => `${k} ${o.delivered[k] || 0}/${o.requested[k]}`).join(" · ") }),
  ])) : [el("tr", {}, [el("td", { colspan: "5", className: "muted", text: "No orders yet. The DemandAgent raises them automatically as shelters flood." })])];
  renderRows("order-rows", orders);

  renderRows("fleet-rows", s.vehicles.map((v) => el("tr", {}, [
    el("th", { scope: "row", text: `${v.id} (${v.kind}, ${v.capacity})` }),
    el("td", { text: v.next ? `${zoneName(v.zone)} → ${zoneName(v.next)}` : zoneName(v.zone) }),
    el("td", { text: v.target ? `${PHASE_TEXT[v.phase]}: ${zoneName(v.target)}` : PHASE_TEXT[v.phase] }),
    el("td", { text: fmtItems(v.load) }),
  ])));

  renderRows("supply-rows", s.suppliers.map((sup) => el("tr", {}, [
    el("th", { scope: "row", text: sup.name }),
    ...s.item_types.map((item) => el("td", { className: "num", text: String(sup.stock[item] ?? 0) })),
  ])));
}

function renderEvents(events) {
  $("event-log").replaceChildren(...events.map((e) => el("li", { className: `ev-${e.kind}` }, [
    el("span", { className: "ev-tick", text: `${e.tick}′` }),
    el("span", { className: "ev-agent", text: e.agent }),
    el("span", { className: "ev-msg", text: e.message }),
  ])));
  // Announce only new flood alerts to screen readers, not every event.
  const alerts = events.filter((e) => e.kind === "alert" && e.tick > state.lastAlertTick);
  if (alerts.length && state.initialised) $("sr-alerts").textContent = alerts[0].message;
  if (events.length) state.lastAlertTick = Math.max(state.lastAlertTick, events[0].tick);
}

function renderMetrics(s) {
  const m = s.metrics;
  $("clock").textContent = s.tick;
  $("m-flooded").textContent = m.flooded_zones;
  $("m-orders").textContent = m.orders_total;
  $("m-delivered").textContent = m.orders_delivered;
  $("m-units").textContent = m.units_delivered.toLocaleString();
  $("m-avg").textContent = m.avg_delivery_minutes ?? "–";
  $("m-busy").textContent = s.vehicles.filter((v) => v.phase !== "idle").length;
  const ai = $("ai-status");
  ai.textContent = s.ai_online ? "online" : "fallback";
  ai.className = s.ai_online ? "state-ok" : "state-off";
  const wx = $("weather-status");
  wx.textContent = s.live_weather;
  wx.className = s.live_weather === "ok" ? "state-ok" : "state-off";
}

function initSelects(s) {
  const zoneOptions = (filter) => s.zones.filter(filter).map((z) => el("option", { value: z.id, text: z.name }));
  $("o-dest").replaceChildren(...zoneOptions((z) => z.shelter), ...zoneOptions((z) => !z.shelter));
  $("h-zone").replaceChildren(...zoneOptions(() => true));
  $("r-road").replaceChildren(...s.roads.map((r) => el("option", {
    value: `${r.a}|${r.b}`, text: `${zoneName(r.a)} ↔ ${zoneName(r.b)}`,
  })));
}

function render(s) {
  s.zones.forEach((z) => state.zones.set(z.id, z));
  state.roads = s.roads;
  if (!state.initialised) initSelects(s);
  renderMetrics(s);
  drawStorm(s.storm);
  drawRoads(s.roads);
  drawZones(s.zones, s.suppliers);
  drawVehicles(s.vehicles);
  renderTables(s);
  renderEvents(s.events);
  if (s.sitrep && !$("sitrep").dataset.tick) showSitrep(s.sitrep);
  state.initialised = true;
}

function showSitrep(report) {
  const box = $("sitrep");
  box.dataset.tick = report.tick;
  box.replaceChildren(el("p", { text: report.text }), el("p", { className: "muted", text: `Generated at minute ${report.tick}` }));
  const badge = $("sitrep-source");
  badge.hidden = false;
  badge.textContent = report.source === "gemini" ? "Gemini" : "Rule-based";
}

// ------------------------------------------------------------------ polling
let pollTimer = null;
async function poll() {
  clearTimeout(pollTimer);
  if (!document.hidden) {
    try {
      render(await api("/api/state"));
    } catch (err) {
      $("clock").textContent = "offline";
    }
  }
  pollTimer = setTimeout(poll, POLL_MS);
}

// ------------------------------------------------------------------ forms
function withBusy(button, fn) {
  return async (event) => {
    event?.preventDefault();
    if (button.getAttribute("aria-busy") === "true") return;
    button.setAttribute("aria-busy", "true");
    button.disabled = true;
    try { await fn(); } finally {
      button.removeAttribute("aria-busy");
      button.disabled = false;
    }
  };
}

function bindForms() {
  const nlForm = $("nl-form");
  nlForm.addEventListener("submit", withBusy(nlForm.querySelector("button"), async () => {
    const text = $("nl-text").value.trim();
    if (text.length < 3) { setStatus("Type a request first.", "error"); $("nl-text").focus(); return; }
    setStatus("Asking the CommanderAgent to read the request…");
    try {
      const draft = await api("/api/orders/parse", { text });
      if (draft.destination) $("o-dest").value = draft.destination;
      $("o-priority").value = draft.priority;
      for (const item of ["water", "food", "medical", "blankets"]) $(`o-${item}`).value = draft.items?.[item] ?? 0;
      $("o-notes").value = draft.notes || "";
      const via = draft.source === "gemini" ? "Gemini" : "rule-based parser";
      const missing = !draft.destination ? " Choose a destination." : "";
      setStatus(`Parsed by ${via}. Review the order below, then dispatch.${missing}`, "success");
      $("o-dest").focus();
    } catch (err) { setStatus(err.message, "error"); }
  }));

  const orderForm = $("order-form");
  orderForm.addEventListener("submit", withBusy(orderForm.querySelector("button[type=submit]"), async () => {
    const items = {};
    for (const item of ["water", "food", "medical", "blankets"]) {
      const qty = Number.parseInt($(`o-${item}`).value, 10);
      if (Number.isFinite(qty) && qty > 0) items[item] = Math.min(qty, 5000);
    }
    if (!Object.keys(items).length) { setStatus("Enter at least one quantity above 0.", "error"); $("o-water").focus(); return; }
    try {
      const res = await api("/api/orders", {
        destination: $("o-dest").value, priority: $("o-priority").value, items, notes: $("o-notes").value.trim(),
      });
      setStatus(`Order ${res.id} accepted: the swarm is dispatching it now.`, "success");
      orderForm.reset();
      poll();
    } catch (err) { setStatus(err.message, "error"); }
  }));

  const hazardForm = $("hazard-form");
  hazardForm.addEventListener("submit", withBusy(hazardForm.querySelector("button"), async () => {
    try {
      await api("/api/hazards", { node_id: $("h-zone").value, severity: Number($("h-sev").value) });
      setStatus(`Field report recorded for ${zoneName($("h-zone").value)}.`, "success");
      poll();
    } catch (err) { setStatus(err.message, "error"); }
  }));

  const roadForm = $("road-form");
  roadForm.addEventListener("submit", withBusy(roadForm.querySelector("button"), async () => {
    const [a, b] = $("r-road").value.split("|");
    const blocked = $("r-state").value === "true";
    try {
      await api("/api/roads", { a, b, blocked });
      setStatus(`Road ${zoneName(a)} ↔ ${zoneName(b)} ${blocked ? "closed" : "reopened"}.`, "success");
      poll();
    } catch (err) { setStatus(err.message, "error"); }
  }));

  const sitrepBtn = $("btn-sitrep");
  sitrepBtn.addEventListener("click", withBusy(sitrepBtn, async () => {
    $("sitrep").replaceChildren(el("p", { className: "muted", text: "Commander is assessing the situation…" }));
    try { showSitrep(await api("/api/sitrep", {})); } catch (err) {
      $("sitrep").replaceChildren(el("p", { className: "muted", text: err.message }));
    }
  }));

  const resetBtn = $("btn-reset");
  resetBtn.addEventListener("click", withBusy(resetBtn, async () => {
    if (!window.confirm("Reset the scenario? All orders and progress will be cleared.")) return;
    await api("/api/reset", {});
    state.vehicles.forEach((g) => g.remove());
    state.vehicles.clear();
    state.lastAlertTick = -1;
    delete $("sitrep").dataset.tick;
    $("sitrep").replaceChildren(el("p", { className: "muted", text: "Scenario reset." }));
    $("sitrep-source").hidden = true;
    poll();
  }));
}

// ------------------------------------------------------------------ boot
document.addEventListener("DOMContentLoaded", () => {
  document.body.append(el("div", { id: "sr-alerts", className: "visually-hidden", role: "alert" }));
  initMap();
  bindForms();
  document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
  poll();
});
