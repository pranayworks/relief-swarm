// ReliefSwarm dashboard. All server data is rendered with textContent /
// setAttribute only (never innerHTML), so agent or user text cannot inject markup.
"use strict";

const POLL_MS = 2000;
const ITEMS = ["water", "food", "medical", "blankets"];
const ROAD_STYLE = {
  open: { stroke: "#7d8ea3", dash: "", width: 3 },
  risky: { stroke: "#f5b83d", dash: "8 5", width: 3.5 },
  flooded: { stroke: "#4ea8ff", dash: "2 5", width: 4.5 },
  blocked: { stroke: "#ff5d5d", dash: "10 6", width: 3.5 },
};
const PHASE_TEXT = { idle: "Idle", to_pickup: "To pickup", to_dropoff: "Delivering" };
const MODE_HINT = {
  drill: "Drill: a cloudburst crosses the city (1 min = 2 s). Agents act before and during flooding.",
  live: "Live: real Open-Meteo rain and forecast, real time, GPS from the driver app, stock reported by suppliers.",
};

const $ = (id) => document.getElementById(id);
const state = { zones: new Map(), roads: [], initialised: false, lastAlertTick: -1, mode: null };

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



const zoneName = (id) => state.zones.get(id)?.name ?? id;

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
  const code = sessionStorageGet("opsCode");
  if (code) options.headers = { ...(options.headers || {}), "X-Access-Code": code };
  const response = await fetch(path, options);
  const data = await response.json().catch(() => ({}));
  if (response.status === 401 && body !== undefined) {
    const entered = window.prompt("This control room is protected. Enter the access code:");
    if (entered) { sessionStorageSet("opsCode", entered); return api(path, body); }
  }
  if (!response.ok) {
    const detail = Array.isArray(data.detail) ? data.detail.map((d) => `${d.field}: ${d.msg}`).join("; ") : data.detail;
    throw new Error(detail || `Request failed (${response.status})`);
  }
  return data;
}

function sessionStorageGet(key) { try { return window.sessionStorage.getItem(key); } catch { return null; } }
function sessionStorageSet(key, value) { try { window.sessionStorage.setItem(key, value); } catch { /* ignore */ } }

function setStatus(message, kind = "") {
  const node = $("form-status");
  node.textContent = message;
  node.className = `form-status ${kind}`;
}

// ------------------------------------------------------------------ 3D map (MapLibre GL + OpenFreeMap)
const STYLE_BASE = "https://tiles.openfreemap.org/styles/";
const OFFLINE_STYLE = { version: 8, sources: {}, layers: [{ id: "bg", type: "background", paint: { "background-color": "#0a141f" } }] };
const ROUTE_COLOUR = { truck: "#f5b83d", van: "#5eead4", boat: "#7cc4ff" };
const REDUCED_MOTION = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
const geo = { shapes: {}, version: -1, provider: "straight" };
const mapState = { map: null, ready: false, offline: false, pitched: true, vehicles: new Map(), lastGps: new Map(), last: null, fitted: false, follow: null };
const compassOf = (deg) => (deg === null || deg === undefined ? "" : COMPASS[Math.round((((deg % 360) + 360) % 360) / 45) % 8]);
const EMPTY = { type: "FeatureCollection", features: [] };

function initMap() {
  if (!window.maplibregl) { $("map").textContent = "Map library failed to load; see the tables below."; return; }
  maplibregl.setWorkerUrl("/static/vendor/maplibre/maplibre-gl-csp-worker.js");
  const map = new maplibregl.Map({
    container: "map", style: `${STYLE_BASE}liberty`, center: [78.46, 17.405], zoom: 11.2,
    pitch: 55, bearing: -12, attributionControl: { compact: true }, maxPitch: 75,
  });
  map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), "top-left");
  map.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-left");
  mapState.map = map;
  map.on("style.load", () => { addOverlay(); mapState.ready = true; if (mapState.last) drawAll(mapState.last); });
  map.on("rotate", () => mapState.vehicles.forEach((entry) => rotateArrow(entry)));
  map.on("error", (event) => {
    // Tiles unreachable (offline / blocked): fall back to a plain background so the swarm stays visible.
    if (!mapState.offline && !map.isStyleLoaded() && String(event?.error?.message || "").match(/fetch|Failed|NetworkError|style/i)) {
      mapState.offline = true;
      map.setStyle(OFFLINE_STYLE);
    }
  });
  setTimeout(() => { if (!mapState.ready && !mapState.offline) { mapState.offline = true; map.setStyle(OFFLINE_STYLE); } }, 8000);
  for (const layer of ["zones-circle", "zones-flood"]) {
    map.on("click", layer, (e) => {
      const zone = state.zones.get(e.features[0].properties.id);
      if (zone) new maplibregl.Popup({ maxWidth: "280px" }).setLngLat(e.lngLat).setDOMContent(zonePopup(zone)).addTo(map);
    });
    map.on("mouseenter", layer, () => { map.getCanvas().style.cursor = "pointer"; });
    map.on("mouseleave", layer, () => { map.getCanvas().style.cursor = ""; });
  }
}

function addOverlay() {
  const map = mapState.map;
  for (const id of ["storm", "roads", "routes", "zones", "zone-cols", "suppliers"]) {
    if (!map.getSource(id)) map.addSource(id, { type: "geojson", data: EMPTY });
  }
  const add = (layer) => { if (!map.getLayer(layer.id)) map.addLayer(layer); };
  add({ id: "storm-fill", type: "fill", source: "storm", paint: { "fill-color": "#4ea8ff", "fill-opacity": 0.12 } });
  add({ id: "storm-line", type: "line", source: "storm", paint: { "line-color": "#4ea8ff", "line-width": 1.5, "line-dasharray": [2, 2] } });
  const roadLayer = (status, color, width, dash) => add({
    id: `roads-${status}`, type: "line", source: "roads", filter: ["==", ["get", "status"], status],
    layout: { "line-cap": "round", "line-join": "round" },
    paint: { "line-color": color, "line-width": width, "line-opacity": 0.9, ...(dash ? { "line-dasharray": dash } : {}) },
  });
  roadLayer("open", "#64748b", 3, null);
  roadLayer("risky", "#f5b83d", 4, [2, 1.5]);
  roadLayer("flooded", "#4ea8ff", 5, [0.5, 1.5]);
  roadLayer("blocked", "#ff5d5d", 4, [2, 1]);
  add({ id: "routes", type: "line", source: "routes", layout: { "line-cap": "round" },
    paint: { "line-color": ["get", "color"], "line-width": 4, "line-dasharray": [1, 1.2], "line-opacity": 0.95 } });
  // 3D water columns: height and colour show each area's flood level.
  add({ id: "zones-flood", type: "fill-extrusion", source: "zone-cols", paint: {
    "fill-extrusion-color": ["interpolate", ["linear"], ["get", "hazard"], 0, "#7dd3fc", 0.5, "#3b82f6", 0.8, "#1d4ed8", 1, "#312e81"],
    "fill-extrusion-height": ["*", ["get", "hazard"], 900], "fill-extrusion-base": 0, "fill-extrusion-opacity": 0.75 } });
  add({ id: "zones-circle", type: "circle", source: "zones", paint: {
    "circle-radius": ["+", 7, ["*", ["get", "hazard"], 10]], "circle-color": "#4ea8ff", "circle-opacity": 0.35,
    "circle-stroke-width": ["case", ["get", "shelter"], 2.5, 1], "circle-stroke-color": ["case", ["get", "shelter"], "#f97316", "#4ea8ff"],
    "circle-pitch-alignment": "map" } });
  add({ id: "zones-forecast", type: "circle", source: "zones", filter: ["==", ["get", "forecast"], true], paint: {
    "circle-radius": ["+", 16, ["*", ["get", "hazard"], 10]], "circle-color": "rgba(0,0,0,0)",
    "circle-stroke-width": 2.5, "circle-stroke-color": "#f5b83d", "circle-pitch-alignment": "map" } });
  add({ id: "suppliers", type: "circle", source: "suppliers", paint: {
    "circle-radius": 7, "circle-color": "#123", "circle-stroke-color": "#4ade80", "circle-stroke-width": 3 } });
  if (!mapState.offline) {
    add({ id: "zone-labels", type: "symbol", source: "zones", layout: {
      "text-field": ["get", "name"], "text-font": ["Noto Sans Bold"], "text-size": 12, "text-offset": [0, 1.5], "text-anchor": "top" },
      paint: { "text-color": "#0b1016", "text-halo-color": "#ffffff", "text-halo-width": 2 } });
  }
}

async function ensureGeometry(version) {
  if (version === geo.version) return;
  try {
    const data = await api("/api/geometry");
    geo.shapes = data.shapes; geo.version = data.version; geo.provider = data.provider;
    const label = { google: "Google Maps Routes API", osrm: "OpenStreetMap (OSRM)", straight: "straight lines (loading real roads…)" };
    $("road-source").textContent = `Road shapes and distances: ${label[geo.provider] || geo.provider}. Drag with right mouse / Ctrl to tilt and rotate.`;
  } catch { /* keep previous geometry */ }
}

// Shapes are stored as [lat, lon]; MapLibre wants [lon, lat].
const ll = ([lat, lon]) => [lon, lat];

function shapeFor(a, b) {
  const forward = geo.shapes[`${a}|${b}`];
  if (forward) return forward;
  const backward = geo.shapes[`${b}|${a}`];
  if (backward) return [...backward].reverse();
  const za = state.zones.get(a), zb = state.zones.get(b);
  return [[za.lat, za.lon], [zb.lat, zb.lon]];
}

function distKm([lat1, lon1], [lat2, lon2]) {
  const dx = (lon2 - lon1) * Math.cos((lat1 * Math.PI) / 180) * 111.32;
  const dy = (lat2 - lat1) * 110.57;
  return Math.hypot(dx, dy);
}

function bearing([lat1, lon1], [lat2, lon2]) {
  const dx = (lon2 - lon1) * Math.cos((lat1 * Math.PI) / 180);
  return (Math.atan2(dx, lat2 - lat1) * 180) / Math.PI; // 0 = north, 90 = east
}

// Point a fraction t along a polyline, plus the heading and the remaining part of the line.
function along(shape, t) {
  const legs = [];
  let total = 0;
  for (let i = 1; i < shape.length; i += 1) { const d = distKm(shape[i - 1], shape[i]); legs.push(d); total += d; }
  let goal = Math.max(0, Math.min(1, t)) * total;
  for (let i = 0; i < legs.length; i += 1) {
    if (goal <= legs[i] || i === legs.length - 1) {
      const f = legs[i] ? Math.min(1, goal / legs[i]) : 0;
      const a = shape[i], b = shape[i + 1];
      const point = [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f];
      return { point, heading: bearing(a, b), rest: [point, ...shape.slice(i + 1)] };
    }
    goal -= legs[i];
  }
  return { point: shape[0], heading: 0, rest: shape };
}

function circlePolygon([lat, lon], radiusKm, steps = 24) {
  const ring = [];
  for (let i = 0; i <= steps; i += 1) {
    const a = (i / steps) * 2 * Math.PI;
    ring.push([lon + (radiusKm / (111.32 * Math.cos((lat * Math.PI) / 180))) * Math.cos(a), lat + (radiusKm / 110.57) * Math.sin(a)]);
  }
  return { type: "Polygon", coordinates: [ring] };
}

const feature = (geometry, properties = {}) => ({ type: "Feature", geometry, properties });
const setData = (id, features) => mapState.map.getSource(id)?.setData({ type: "FeatureCollection", features });

function drawAll(s) {
  const map = mapState.map;
  if (!map || !mapState.ready || !map.getSource("zones")) return;
  setData("storm", s.storm ? [feature(circlePolygon([s.storm.lat, s.storm.lon], 9))] : []);
  setData("roads", s.roads.map((r) => feature({ type: "LineString", coordinates: shapeFor(r.a, r.b).map(ll) }, { status: r.status })));
  setData("zones", s.zones.map((z) => feature({ type: "Point", coordinates: [z.lon, z.lat] },
    { id: z.id, name: z.name, hazard: z.hazard, shelter: z.shelter, forecast: z.predicted_hazard >= 0.8 && z.hazard < 0.8 })));
  setData("zone-cols", s.zones.filter((z) => z.hazard > 0.02).map((z) => feature(circlePolygon([z.lat, z.lon], 0.35), { id: z.id, hazard: z.hazard })));
  const supplierZones = new Set(s.suppliers.map((sup) => sup.zone));
  setData("suppliers", s.zones.filter((z) => supplierZones.has(z.id)).map((z) => feature({ type: "Point", coordinates: [z.lon, z.lat] })));
  drawVehicles(s.vehicles);
  if (!mapState.fitted) fitCity(s.zones);
}

function fitCity(zones = [...state.zones.values()]) {
  if (!zones.length) return;
  const bounds = new maplibregl.LngLatBounds();
  zones.forEach((z) => bounds.extend([z.lon, z.lat]));
  mapState.map.fitBounds(bounds, { padding: 50, pitch: mapState.pitched ? 55 : 0, bearing: mapState.pitched ? -12 : 0, duration: 800 });
  mapState.fitted = true;
}

function vehiclePlacement(v) {
  if (v.gps) {
    const prev = mapState.lastGps.get(v.id);
    const heading = prev && distKm(prev.point, v.gps) > 0.01 ? bearing(prev.point, v.gps) : prev?.heading ?? 0;
    mapState.lastGps.set(v.id, { point: v.gps, heading });
    const target = v.target ? state.zones.get(v.target) : null;
    return { point: v.gps, heading, rest: target ? [v.gps, [target.lat, target.lon]] : [] };
  }
  const zone = state.zones.get(v.zone);
  if (!v.next) return { point: [zone.lat, zone.lon], heading: null, rest: [] };
  const road = state.roads.find((r) => (r.a === v.zone && r.b === v.next) || (r.b === v.zone && r.a === v.next));
  return along(shapeFor(v.zone, v.next), road ? v.progress_km / road.km : 0);
}

function rotateArrow(entry) {
  if (entry.heading === null) { entry.arrow.style.visibility = "hidden"; return; }
  entry.arrow.style.visibility = "visible";
  entry.arrow.style.transform = `rotate(${entry.heading - mapState.map.getBearing() - 90}deg)`;
}

function animateMarker(entry, to) {
  const from = entry.marker.getLngLat();
  if (REDUCED_MOTION || !from) { entry.marker.setLngLat(to); return; }
  const start = performance.now();
  const duration = 1800;
  cancelAnimationFrame(entry.frame);
  const stepFrame = (now) => {
    const t = Math.min(1, (now - start) / duration);
    entry.marker.setLngLat([from.lng + (to[0] - from.lng) * t, from.lat + (to[1] - from.lat) * t]);
    if (t < 1) entry.frame = requestAnimationFrame(stepFrame);
  };
  entry.frame = requestAnimationFrame(stepFrame);
}

function drawVehicles(vehicles) {
  const routes = [];
  const seen = new Set();
  for (const v of vehicles) {
    seen.add(v.id);
    const place = vehiclePlacement(v);
    const lngLat = ll(place.point);
    let entry = mapState.vehicles.get(v.id);
    if (!entry) {
      const arrow = el("span", { className: "arrow", text: "➤" });
      const label = el("b", { text: v.id });
      const box = el("div", { className: `veh-icon veh-${v.kind}`, role: "button", tabindex: "0" }, [arrow, label]);
      box.addEventListener("click", () => selectVehicle(v.id));
      box.addEventListener("keydown", (e) => { if (e.key === "Enter") selectVehicle(v.id); });
      const marker = new maplibregl.Marker({ element: box, anchor: "left", offset: [-12, 0] }).setLngLat(lngLat).addTo(mapState.map);
      entry = { marker, box, arrow, label, heading: null, frame: 0 };
      mapState.vehicles.set(v.id, entry);
    } else {
      animateMarker(entry, lngLat);
    }
    entry.heading = place.heading;
    v.heading = place.heading;
    rotateArrow(entry);
    const dir = place.heading === null ? "" : ` ➜ ${compassOf(place.heading)}`;
    entry.label.textContent = `${v.id}${dir}${v.eta_min !== null && v.eta_min !== undefined ? ` · ${v.eta_min}′` : ""}${v.available ? "" : " · off duty"}`;
    if (mapState.follow === v.id) mapState.map.easeTo({ center: lngLat, duration: 1500 });
    entry.box.classList.toggle("veh-idle", v.phase === "idle");
    entry.box.classList.toggle("veh-off", !v.available);
    entry.box.classList.toggle("veh-gps", Boolean(v.gps));
    const task = v.target ? `${PHASE_TEXT[v.phase]}: ${zoneName(v.target)}` : "Idle";
    entry.box.title = `${v.id} (${v.kind}) · ${task} · ${fmtItems(v.load)}${v.gps ? " · live GPS" : ""}. Click to message.`;
    if (v.phase !== "idle" && (v.next || v.path.length || v.gps)) {
      const line = [...place.rest];
      for (let i = 0; i < v.path.length - 1; i += 1) line.push(...shapeFor(v.path[i], v.path[i + 1]).slice(1));
      if (line.length > 1) routes.push(feature({ type: "LineString", coordinates: line.map(ll) }, { color: ROUTE_COLOUR[v.kind] }));
    }
  }
  setData("routes", routes);
  for (const [id, entry] of mapState.vehicles) {
    if (!seen.has(id)) { entry.marker.remove(); mapState.vehicles.delete(id); }
  }
}

function clearMap() {
  mapState.vehicles.forEach((entry) => entry.marker.remove());
  mapState.vehicles.clear();
  mapState.lastGps.clear();
  mapState.fitted = false;
  geo.version = -1; geo.shapes = {};
  state.zones.clear();
  for (const id of ["storm", "roads", "routes", "zones", "zone-cols", "suppliers"]) setData(id, []);
}

function setMapStyle(name) {
  mapState.ready = false;
  mapState.offline = false;
  mapState.map.setStyle(`${STYLE_BASE}${name}`);
}

function togglePitch() {
  mapState.pitched = !mapState.pitched;
  $("btn-3d").setAttribute("aria-pressed", String(mapState.pitched));
  $("btn-3d").textContent = mapState.pitched ? "3D" : "2D";
  mapState.map.easeTo({ pitch: mapState.pitched ? 55 : 0, bearing: mapState.pitched ? -12 : 0, duration: 700 });
}

// ------------------------------------------------------------------ tables
const renderRows = (tbodyId, rows) => $(tbodyId).replaceChildren(...rows);
const pill = (text, cls) => el("span", { className: `pill ${cls}`, text });

function whyDetails(order) {
  if (!order.legs.length) return el("span");
  const items = order.legs.map((leg) => el("li", { text: `${leg.id} · ${leg.vehicle} · ${fmtItems(leg.items)}${leg.delivered ? " ✓" : ""}: ${leg.reason}` }));
  return el("details", { className: "why" }, [el("summary", { text: `Why these choices? (${order.legs.length} trip${order.legs.length > 1 ? "s" : ""})` }), el("ol", {}, items)]);
}

function renderTables(s) {
  renderRows("zone-rows", s.zones.map((z) => el("tr", {}, [
    el("th", { scope: "row", text: z.name }),
    el("td", { lang: "te", text: z.name_te }),
    el("td", { className: "num", text: z.now ? fmt(z.now.temp_c, "°C", 1) : "–" }),
    el("td", { text: z.now ? `${sky(z.now.code, z.now.is_day).icon} ${sky(z.now.code).text}` : "–" }),
    el("td", { className: "num", text: z.hazard.toFixed(2) }),
    el("td", { text: hazardLabel(z.hazard) }),
    el("td", { text: `${hazardLabel(z.predicted_hazard)} in ${s.lookahead_minutes} min` }),
    el("td", { className: "num", text: z.live_rain_mm.toFixed(1) }),
    el("td", { className: "num", text: z.forecast_mm.toFixed(1) }),
  ])));

  const orders = s.orders.length ? s.orders.map((o) => el("tr", {}, [
    el("th", { scope: "row", text: o.id }),
    el("td", { text: zoneName(o.destination) }),
    el("td", {}, [pill(o.priority, `p-${o.priority}`)]),
    el("td", {}, [pill(o.status, `s-${o.status}`)]),
    el("td", {}, [
      el("span", { text: Object.keys(o.requested).map((k) => `${k} ${o.delivered[k] || 0}/${o.requested[k]}`).join(" · ") }),
      whyDetails(o),
    ]),
  ])) : [el("tr", {}, [el("td", { colspan: "5", className: "muted", text: "No orders yet. The DemandAgent raises them automatically when shelters are forecast to flood." })])];
  const open = new Set([...$("order-rows").querySelectorAll("details[open]")].map((d) => d.closest("tr").firstChild.textContent));
  renderRows("order-rows", orders);
  $("order-rows").querySelectorAll("tr").forEach((tr) => {
    if (open.has(tr.firstChild.textContent)) tr.querySelector("details")?.setAttribute("open", "");
  });

  renderRows("fleet-rows", s.vehicles.map((v) => el("tr", {}, [
    el("th", { scope: "row", text: `${v.id} (${v.kind}, ${v.capacity})${v.gps ? " · GPS" : ""}` }),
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
  const set = (id, value) => { $(id).textContent = value; };
  set("m-flooded", m.flooded_zones);
  set("m-orders", m.orders_total);
  set("m-delivered", m.orders_delivered);
  set("m-units", m.units_delivered.toLocaleString());
  set("m-avg", m.avg_delivery_minutes ?? "–");
  set("m-busy", m.vehicles_busy);
  set("m-people", m.people_supplied.toLocaleString());
  set("m-forecast", m.forecast_flood_zones);
  set("m-pre", m.pre_positioned);
  set("m-boat", m.boat_deliveries);
  set("m-gps", m.vehicles_gps);
  set("m-reroutes", m.reroutes);
  const ai = $("ai-status");
  ai.textContent = s.ai_online ? "online" : "fallback";
  ai.className = s.ai_online ? "state-ok" : "state-off";
  const wx = $("weather-status");
  wx.textContent = s.live_weather;
  wx.className = s.live_weather === "ok" ? "state-ok" : "state-off";
}

function renderMode(mode) {
  if (state.mode === mode) return;
  state.mode = mode;
  document.body.classList.toggle("live", mode === "live");
  document.querySelectorAll(".mode-btn").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.mode === mode)));
  $("mode-hint").textContent = MODE_HINT[mode];
}

function initSelects(s) {
  const zoneOptions = (filter) => s.zones.filter(filter).map((z) => el("option", { value: z.id, text: z.name }));
  $("o-dest").replaceChildren(...zoneOptions((z) => z.shelter), ...zoneOptions((z) => !z.shelter));
  $("h-zone").replaceChildren(...zoneOptions(() => true));
  $("r-road").replaceChildren(...s.roads.map((r) => el("option", {
    value: `${r.a}|${r.b}`, text: `${zoneName(r.a)} ↔ ${zoneName(r.b)}`,
  })));
  $("sos-zone").replaceChildren(...zoneOptions((z) => z.shelter), ...zoneOptions((z) => !z.shelter));
  const example = s.zones.find((z) => z.shelter) || s.zones[0];
  $("nl-text").placeholder = `e.g. Urgent: 300 water bottles and 60 medical kits for the ${example.name} shelter`;
  $("s-supplier").replaceChildren(...s.suppliers.map((sup) => el("option", { value: sup.id, text: sup.name })));
}

async function render(s) {
  await ensureGeometry(s.roads_version);
  s.zones.forEach((z) => state.zones.set(z.id, z));
  state.roads = s.roads;
  if (!state.initialised) initSelects(s);
  state.lookahead = s.lookahead_minutes;
  renderCity(s.city);
  renderMode(s.mode);
  renderMetrics(s);
  renderWeather(s.weather_now, s.live_weather);
  mapState.last = s;
  drawAll(s);
  renderTables(s);
  renderNeeds(s.needs, s.deliveries);
  renderComms(s);
  renderEvents(s.events);
  handleEmergencies(s.emergencies);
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

// ------------------------------------------------------------------ city picker
const OTHER_CITY = "__other";

function renderCity(city) {
  $("wx-city").textContent = city.region ? `${city.name}, ${city.region}` : city.name;
  if (state.city === city.key) return;
  const switched = state.city !== undefined;
  state.city = city.key;
  $("city-tagline").textContent = city.name;
  document.title = `ReliefSwarm · ${city.name}`;
  const select = $("city-select");
  if (![...select.options].some((o) => o.value === city.name)) {
    select.insertBefore(el("option", { value: city.name, text: city.name }), select.firstChild);
  }
  select.value = city.name;
  $("city-other").hidden = true;
  if (switched) { clearMap(); state.initialised = false; }
}

async function loadCityPicks() {
  try {
    const data = await api("/api/cities");
    const groups = Object.entries(data.groups).map(([stateName, names]) =>
      el("optgroup", { label: stateName }, names.map((name) => el("option", { value: name, text: name }))));
    $("city-select").replaceChildren(...groups, el("option", { value: OTHER_CITY, text: "Other city (type any place)…" }));
    $("city-select").value = data.current;
  } catch { /* the default option still works */ }
}

async function changeCity(name, country) {
  const overlay = $("map-loading");
  const select = $("city-select");
  overlay.hidden = false;
  select.disabled = true;
  const started = Date.now();
  const tick = setInterval(() => {
    overlay.textContent = `Loading ${name}: real areas from OpenStreetMap, ground elevation for flood risk, live weather and roads… ${Math.round((Date.now() - started) / 1000)}s (can take up to 40 s the first time)`;
  }, 1000);
  overlay.textContent = `Loading ${name}…`;
  try {
    const res = await api("/api/city", country ? { name, country } : { name });
    clearInterval(tick);
    resetView();
    clearMap();
    state.initialised = false;
    state.city = undefined;
    const where = [res.name, res.region, res.country].filter(Boolean).join(", ");
    setStatus(`Now operating in ${where}: ${res.areas} areas (${res.source === "curated" ? "curated network" : "built from OpenStreetMap"}).`, "success");
    overlay.hidden = true;
    await poll();
  } catch (err) {
    clearInterval(tick);
    // Show the reason where the operator is looking: on the map, until dismissed.
    overlay.replaceChildren(
      el("p", { text: `❌ Couldn't switch to ${name}. ${err.message}` }),
      el("p", { className: "muted", text: `Still operating in ${$("city-tagline").textContent}.` }),
    );
    const retry = el("button", { type: "button", className: "btn btn-primary", text: `Try ${name} again` });
    const close = el("button", { type: "button", className: "btn", text: "Close" });
    retry.addEventListener("click", () => changeCity(name, country));
    close.addEventListener("click", () => { overlay.hidden = true; });
    overlay.append(el("div", { className: "row" }, [retry, close]));
    setStatus(err.message, "error");
    select.value = $("city-tagline").textContent;
  } finally {
    select.disabled = false;
  }
}

// ------------------------------------------------------------------ team comms
const comms = { selected: null, filter: "all", lastId: null, unread: 0, quick: {} };

function selectVehicle(id) {
  comms.selected = comms.selected === id ? null : id;
  mapState.follow = comms.selected;
  const entry = comms.selected && mapState.vehicles.get(comms.selected);
  if (entry) mapState.map.flyTo({ center: entry.marker.getLngLat(), zoom: Math.max(mapState.map.getZoom(), 13.5), duration: 900 });
  $("msg-to").value = comms.selected || "all";
  $("filter-selected").textContent = comms.selected ? `Only ${comms.selected}` : "Selected";
  document.querySelectorAll(".veh-chip").forEach((chip) => chip.setAttribute("aria-pressed", String(chip.dataset.id === comms.selected)));
  if (comms.selected) $("msg-text").focus();
  renderFeed(state.messages || []);
}

function renderFleetBoard(s) {
  $("fleet-areas").replaceChildren(...s.fleet_board.map((row) => {
    const parts = [["truck", "🚚"], ["van", "🚐"], ["boat", "🚤"]].filter(([k]) => row[k]).map(([k, icon]) => `${icon}${row[k]}`);
    return el("li", { title: row.vehicles.join(", "), text: `${row.name}: ${parts.join(" ")}` });
  }));
  if (!$("msg-to").dataset.ready || $("msg-to").options.length !== s.vehicles.length + 1) {
    const keep = $("msg-to").value;
    $("msg-to").replaceChildren(el("option", { value: "all", text: "📢 All teams" }),
      ...s.vehicles.map((v) => el("option", { value: v.id, text: `${v.id} (${v.kind})` })));
    $("msg-to").value = keep || "all";
    $("msg-to").dataset.ready = "1";
  }
  $("fleet-chips").replaceChildren(...s.vehicles.map((v) => {
    const cut = v.target && !v.next && !v.path.length && v.zone !== v.target && !v.gps;
    const heard = v.last_heard === null || v.last_heard === undefined ? "not heard yet" : `heard ${Math.max(0, s.tick - v.last_heard)}′ ago`;
    const dirText = v.heading !== null && v.heading !== undefined ? ` · heading ${compassOf(v.heading)}` : "";
    const eta = v.eta_min !== null && v.eta_min !== undefined ? ` · ETA ${v.eta_min}′` : "";
    const task = !v.available ? "⏸️ Off duty" : v.target ? `${PHASE_TEXT[v.phase]} → ${zoneName(v.target)}${dirText}${eta}` : `Idle at ${zoneName(v.zone)}`;
    const button = el("button", { type: "button", className: "veh-chip", "data-id": v.id, "aria-pressed": String(comms.selected === v.id) }, [
      el("b", {}, [el("span", { className: `dot ${!v.available ? "off" : cut ? "cut" : v.phase}`, "aria-hidden": "true" }), document.createTextNode(`${v.id}${v.gps ? " 📍" : ""}${mapState.follow === v.id ? " · following" : ""}`)]),
      el("span", { className: "sub", text: task }),
      el("span", { className: "sub", text: `${zoneName(v.zone)} · ${heard}` }),
    ]);
    button.addEventListener("click", () => selectVehicle(v.id));
    return el("li", {}, [button]);
  }));
}

function feedVisible(m) {
  if (comms.filter === "teams") return m.from !== "Control";
  if (comms.filter === "alerts") return m.kind === "alert";
  if (comms.filter === "selected" && comms.selected) return m.from === comms.selected || m.to === comms.selected;
  return true;
}

function renderFeed(messages) {
  const feed = $("feed");
  const atBottom = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 40;
  const items = messages.filter(feedVisible).map((m) => {
    const time = new Date(m.at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    const to = m.to === "all" ? "everyone" : m.to;
    const meta = el("div", { className: "meta" }, [
      el("span", {}, [el("span", { className: "who", text: m.from === "Control" ? "🎧 Control" : `🚚 ${m.from}` }), document.createTextNode(` → ${to}`)]),
      el("span", { text: `${time} · ${m.tick}′${m.from === "Control" && m.to !== "all" ? (m.seen ? " ✓✓" : " ✓") : ""}` }),
    ]);
    const body = [meta, el("span", { text: m.text })];
    if (m.translation) body.push(el("span", { className: "tr", text: `🌐 ${m.translation}` }));
    return el("li", { className: `msg kind-${m.kind}${m.from === "Control" ? " from-control" : ""}` }, body);
  });
  feed.replaceChildren(...(items.length ? items : [el("li", { className: "muted", text: "No messages yet." })]));
  if (atBottom || !comms.lastId) feed.scrollTop = feed.scrollHeight;
}

function renderComms(s) {
  state.messages = s.messages;
  comms.quick = s.quick_replies;
  renderFleetBoard(s);
  const newest = s.messages.at(-1)?.id;
  if (comms.lastId && newest !== comms.lastId) {
    const fresh = s.messages.slice(s.messages.findIndex((m) => m.id === comms.lastId) + 1);
    const fromTeams = fresh.filter((m) => m.from !== "Control");
    if (fromTeams.length && document.hidden) comms.unread += fromTeams.length;
    if (fresh.some((m) => m.kind === "alert" && m.from !== "Control") && alarm.enabled) playSiren();
  }
  comms.lastId = newest;
  $("comms-unread").hidden = comms.unread === 0;
  $("comms-unread").textContent = `${comms.unread} new`;
  renderFeed(s.messages);
}

// ------------------------------------------------------------------ weather now (WMO weather codes)
const WMO = {
  0: ["Clear sky", "☀️", "🌙"], 1: ["Mainly clear", "🌤️", "🌙"], 2: ["Partly cloudy", "⛅", "☁️"], 3: ["Overcast", "☁️", "☁️"],
  45: ["Fog", "🌫️"], 48: ["Freezing fog", "🌫️"], 51: ["Light drizzle", "🌦️"], 53: ["Drizzle", "🌦️"], 55: ["Heavy drizzle", "🌧️"],
  56: ["Freezing drizzle", "🌧️"], 57: ["Freezing drizzle", "🌧️"], 61: ["Light rain", "🌦️"], 63: ["Rain", "🌧️"], 65: ["Heavy rain", "🌧️"],
  66: ["Freezing rain", "🌧️"], 67: ["Freezing rain", "🌧️"], 71: ["Light snow", "🌨️"], 73: ["Snow", "🌨️"], 75: ["Heavy snow", "❄️"],
  77: ["Snow grains", "🌨️"], 80: ["Rain showers", "🌦️"], 81: ["Heavy showers", "🌧️"], 82: ["Violent showers", "⛈️"],
  85: ["Snow showers", "🌨️"], 86: ["Snow showers", "❄️"], 95: ["Thunderstorm", "⛈️"], 96: ["Thunderstorm, hail", "⛈️"], 99: ["Severe thunderstorm", "⛈️"],
};
function sky(code, isDay = true) {
  const entry = WMO[code];
  if (!entry) return { text: "–", icon: "🌡️" };
  return { text: entry[0], icon: !isDay && entry[2] ? entry[2] : entry[1] };
}
const COMPASS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];
const fmt = (v, unit, digits = 0) => (v === null || v === undefined ? "–" : `${Number(v).toFixed(digits)}${unit}`);

function renderWeather(now, liveStatus) {
  if (!now) {
    $("wx-icon").textContent = liveStatus === "unavailable" ? "⚠️" : "⏳";
    $("wx-temp").textContent = "--";
    $("wx-cond").textContent = liveStatus === "unavailable" ? "Live weather unavailable (check internet)" : liveStatus === "disabled" ? "Live weather is switched off" : "Waiting for live weather…";
    return;
  }
  const s = sky(now.code, now.is_day);
  $("wx-icon").textContent = s.icon;
  $("wx-temp").textContent = fmt(now.temp_c, "");
  $("wx-cond").textContent = s.text;
  $("wx-feels").textContent = fmt(now.feels_c, "°C");
  $("wx-humidity").textContent = fmt(now.humidity, "%");
  const dir = now.wind_dir ?? 0;
  $("wx-wind").textContent = `${fmt(now.wind_kmh, " km/h")} from ${COMPASS[Math.round(dir / 45) % 8]}`;
  $("wx-wind-arrow").style.transform = `rotate(${dir}deg)`; // arrow points where the wind blows to
  $("wx-rain").textContent = `${fmt(now.rain_mm, " mm/h", 1)}${now.rain_mm > 0 ? ` · wettest: ${now.wettest}` : ""}`;
  $("wx-cloud").textContent = fmt(now.cloud, "%");
  $("wx-range").textContent = `${fmt(now.temp_min, "°", 1)} to ${fmt(now.temp_max, "°C", 1)}`;
  $("wx-outlook").replaceChildren(...now.outlook.map((h) => {
    const hs = sky(h.code);
    const hour = (h.time || "").slice(11, 16);
    return el("li", {}, [
      el("span", { className: "h", text: hour }),
      el("span", { className: "i", text: hs.icon, title: hs.text }),
      el("span", { className: "t", text: fmt(h.temp_c, "°") }),
      el("span", { className: "r", text: `💧${fmt(h.rain_chance, "%")}` }),
    ]);
  }));
  const at = now.observed_at ? now.observed_at.replace("T", " ") : "";
  $("wx-updated").textContent = `Observed ${at} (local) · Open-Meteo · refreshed every 5 min`;
}

function zonePopup(zone) {
  const n = zone.now;
  const lines = [el("strong", { text: `${zone.name}${zone.name_te ? ` · ${zone.name_te}` : ""}` })];
  if (n) {
    const s = sky(n.code, n.is_day);
    lines.push(el("p", { text: `${s.icon} ${s.text}, ${fmt(n.temp_c, "°C", 1)} (feels ${fmt(n.feels_c, "°C")})` }));
    lines.push(el("p", { text: `Humidity ${fmt(n.humidity, "%")} · wind ${fmt(n.wind_kmh, " km/h")} · rain ${fmt(n.rain_mm, " mm/h", 1)}` }));
  } else {
    lines.push(el("p", { text: "No live weather yet." }));
  }
  lines.push(el("p", { text: `Flood level: ${hazardLabel(zone.hazard)} (${zone.hazard.toFixed(2)}) · forecast ${hazardLabel(zone.predicted_hazard)} in ${state.lookahead} min` }));
  if (zone.shelter) lines.push(el("p", { text: `Relief shelter · ~${zone.population} people` }));
  return el("div", { className: "zone-popup" }, lines);
}

// ------------------------------------------------------------------ needs board & delivery log
function renderNeeds(needs, deliveries) {
  const cell = (items) => el("td", { text: fmtItems(items) });
  renderRows("needs-rows", needs.length ? needs.map((row) => el("tr", {}, [
    el("th", { scope: "row", text: `${row.name} (${row.orders})` }),
    cell(row.requested), cell(row.delivered), cell(row.in_transit), cell(row.still_needed),
  ])) : [el("tr", {}, [el("td", { colspan: "5", className: "muted", text: "No needs recorded yet." })])]);
  $("delivery-log").replaceChildren(...(deliveries.length ? deliveries.map((d) => el("li", { className: "ev-delivery" }, [
    el("span", { className: "ev-tick", text: `${d.tick}′` }),
    el("span", { className: "ev-agent", text: d.vehicle }),
    el("span", { className: "ev-msg", text: `${fmtItems(d.items)} → ${d.to} (from ${d.from}, ${d.order})${d.note ? ` · “${d.note}”` : ""}` }),
  ])) : [el("li", { className: "muted", text: "No deliveries reported yet." })]));
}

// ------------------------------------------------------------------ emergencies: siren, banner, notifications
const alarm = { ctx: null, enabled: false, seen: new Set(), timer: null, active: null };

function playSiren() {
  if (!alarm.ctx) return;
  const ctx = alarm.ctx;
  const osc = ctx.createOscillator();
  const gain = ctx.createGain();
  osc.type = "sawtooth";
  const t0 = ctx.currentTime;
  for (let i = 0; i < 3; i += 1) { // wailing siren: three up-and-down sweeps
    osc.frequency.setValueAtTime(620, t0 + i * 1.2);
    osc.frequency.linearRampToValueAtTime(1250, t0 + i * 1.2 + 0.6);
    osc.frequency.linearRampToValueAtTime(620, t0 + i * 1.2 + 1.2);
  }
  gain.gain.setValueAtTime(0.0001, t0);
  gain.gain.exponentialRampToValueAtTime(0.18, t0 + 0.05);
  gain.gain.setValueAtTime(0.18, t0 + 3.5);
  gain.gain.exponentialRampToValueAtTime(0.0001, t0 + 3.6);
  osc.connect(gain).connect(ctx.destination);
  osc.start(t0);
  osc.stop(t0 + 3.7);
}

function enableAlerts() {
  const Ctx = window.AudioContext || window.webkitAudioContext;
  if (Ctx && !alarm.ctx) alarm.ctx = new Ctx();
  alarm.ctx?.resume();
  alarm.enabled = true;
  if ("Notification" in window && Notification.permission === "default") Notification.requestPermission();
  const button = $("btn-enable-alerts");
  button.setAttribute("aria-pressed", "true");
  button.textContent = "🔔 Siren & alerts on";
  playSiren(); // short test so the operator knows the sound works
}

function handleEmergencies(emergencies) {
  const open = emergencies.filter((e) => !e.acknowledged);
  for (const e of emergencies) {
    if (alarm.seen.has(e.id)) continue;
    alarm.seen.add(e.id);
    if (!state.initialised || e.acknowledged) continue; // don't replay history on page load
    if (alarm.enabled && "Notification" in window && Notification.permission === "granted") {
      new Notification(`🚨 Emergency: ${e.zone_name}`, { body: e.message, tag: e.id, requireInteraction: true });
    }
    navigator.vibrate?.([400, 200, 400]);
  }
  const banner = $("emergency-banner");
  if (!open.length) {
    banner.hidden = true;
    clearInterval(alarm.timer); alarm.timer = null; alarm.active = null;
    return;
  }
  const top = open[0];
  alarm.active = top;
  banner.hidden = false;
  $("emg-title").textContent = `🚨 EMERGENCY · ${top.zone_name}`;
  $("emg-message").textContent = `${top.message} (minute ${top.tick}, ${top.kind})`;
  $("emg-more").textContent = open.length > 1 ? `+${open.length - 1} more open: ${open.slice(1, 5).map((e) => e.zone_name).join(", ")}` : "";
  $("btn-mobilize").textContent = top.mobilized ? "Teams mobilised ✓ (send more)" : `Mobilise all teams to ${top.zone_name}`;
  if (alarm.enabled && !alarm.timer) { playSiren(); alarm.timer = setInterval(playSiren, 6000); }
}

// ------------------------------------------------------------------ polling
let pollTimer = null;
async function poll() {
  clearTimeout(pollTimer);
  if (!document.hidden) {
    try {
      await render(await api("/api/state"));
    } catch {
      $("clock").textContent = "offline";
    }
  }
  pollTimer = setTimeout(poll, POLL_MS);
}

// ------------------------------------------------------------------ voice input (Web Speech API)
function initVoice() {
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!Recognition) return; // unsupported browser: typed input still works
  const button = $("btn-voice");
  const langSelect = $("voice-lang");
  button.hidden = false;
  langSelect.hidden = false;
  let recognition = null;
  button.addEventListener("click", () => {
    if (recognition) { recognition.stop(); return; }
    recognition = new Recognition();
    recognition.lang = langSelect.value;
    recognition.interimResults = false;
    recognition.onresult = (event) => {
      $("nl-text").value = event.results[0][0].transcript;
      setStatus("Heard you. Press “Parse with Gemini” to turn it into an order.", "success");
    };
    recognition.onerror = (event) => setStatus(`Voice input error: ${event.error}`, "error");
    recognition.onend = () => { recognition = null; button.setAttribute("aria-pressed", "false"); button.textContent = "🎤 Speak"; };
    button.setAttribute("aria-pressed", "true");
    button.textContent = "■ Stop";
    setStatus("Listening…");
    recognition.start();
  });
}

function initDictation(button, target, lang) {
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!Recognition || !button) return;
  button.hidden = false;
  let rec = null;
  button.addEventListener("click", () => {
    if (rec) { rec.stop(); return; }
    rec = new Recognition();
    rec.lang = lang();
    rec.onresult = (e) => { target.value = `${target.value} ${e.results[0][0].transcript}`.trim(); };
    rec.onend = () => { rec = null; button.textContent = "🎤"; };
    button.textContent = "■";
    rec.start();
  });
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
  nlForm.addEventListener("submit", withBusy(nlForm.querySelector("button[type=submit]"), async () => {
    const text = $("nl-text").value.trim();
    if (text.length < 3) { setStatus("Type or speak a request first.", "error"); $("nl-text").focus(); return; }
    setStatus("Asking the CommanderAgent to read the request…");
    try {
      const draft = await api("/api/orders/parse", { text });
      if (draft.destination) $("o-dest").value = draft.destination;
      $("o-priority").value = draft.priority;
      for (const item of ITEMS) $(`o-${item}`).value = draft.items?.[item] ?? 0;
      $("o-notes").value = draft.notes || "";
      const via = draft.source === "gemini" ? "Gemini" : "rule-based parser";
      const missing = !draft.destination ? " Choose a destination." : "";
      setStatus(`Parsed by ${via} (${draft.language || "English"}). Review the order below, then dispatch.${missing}`, "success");
      $("o-dest").focus();
    } catch (err) { setStatus(err.message, "error"); }
  }));

  const orderForm = $("order-form");
  orderForm.addEventListener("submit", withBusy(orderForm.querySelector("button[type=submit]"), async () => {
    const items = {};
    for (const item of ITEMS) {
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

  const stockForm = $("stock-form");
  stockForm.addEventListener("submit", withBusy(stockForm.querySelector("button"), async () => {
    const quantity = Number.parseInt($("s-qty").value, 10);
    if (!Number.isFinite(quantity) || quantity < 0) { setStatus("Enter a stock quantity of 0 or more.", "error"); return; }
    try {
      await api(`/api/suppliers/${encodeURIComponent($("s-supplier").value)}/stock`, { item: $("s-item").value, quantity });
      setStatus("Stock updated. Waiting orders will be sourced automatically.", "success");
      poll();
    } catch (err) { setStatus(err.message, "error"); }
  }));

  const sosForm = $("sos-form");
  sosForm.addEventListener("submit", withBusy(sosForm.querySelector("button"), async () => {
    try {
      const res = await api("/api/sos", {
        zone: $("sos-zone").value, people: Number.parseInt($("sos-people").value, 10) || 0, message: $("sos-msg").value.trim(),
      });
      setStatus(res.duplicate ? "An SOS for this area is already open." : `SOS ${res.id} raised: siren and phone alert sent.`, res.duplicate ? "" : "success");
      sosForm.reset();
      poll();
    } catch (err) { setStatus(err.message, "error"); }
  }));

  const bulkForm = $("bulk-form");
  bulkForm.addEventListener("submit", withBusy(bulkForm.querySelector("button"), async () => {
    const text = $("bulk-text").value.trim();
    const out = $("bulk-status");
    if (text.length < 3) { out.textContent = "Paste at least one line."; out.className = "form-status error"; return; }
    out.textContent = "Reading the list…"; out.className = "form-status";
    try {
      const res = await api("/api/orders/bulk", { text });
      const made = res.created.map((o) => `${o.id} → ${zoneName(o.destination)} (${fmtItems(o.items)})`).join("; ");
      const skipped = res.lines - res.created.length;
      out.textContent = res.created.length
        ? `Created ${res.created.length} order(s), sent to teams: ${made}.${skipped > 0 ? ` ${skipped} line(s) skipped (no area or quantity found).` : ""}`
        : "No orders found. Each line needs an area and a quantity.";
      out.className = `form-status ${res.created.length ? "success" : "error"}`;
      if (res.created.length) $("bulk-text").value = "";
      poll();
    } catch (err) { out.textContent = err.message; out.className = "form-status error"; }
  }));

  $("btn-enable-alerts").addEventListener("click", enableAlerts);

  $("city-select").addEventListener("change", () => {
    const value = $("city-select").value;
    const other = value === OTHER_CITY;
    $("city-other").hidden = !other;
    if (other) { $("city-other").focus(); return; }
    if (value.toLowerCase() === $("city-tagline").textContent.toLowerCase()) return;
    if (!window.confirm(`Move the operation to ${value}? Current orders and progress will be cleared.`)) {
      $("city-select").value = $("city-tagline").textContent;
      return;
    }
    changeCity(value, "IN"); // choosing from the list switches straight away
  });
  const cityForm = $("city-form");
  cityForm.addEventListener("submit", withBusy(cityForm.querySelector("button"), async () => {
    const other = $("city-select").value === OTHER_CITY;
    const name = (other ? $("city-other").value : $("city-select").value).trim();
    if (name.length < 2) { $("city-other").focus(); return; }
    if (name.toLowerCase() === $("city-tagline").textContent.toLowerCase()) return;
    if (!window.confirm(`Move the operation to ${name}? Current orders and progress will be cleared.`)) return;
    await changeCity(name, other ? null : "IN");
  }));

  $("btn-3d").addEventListener("click", togglePitch);
  $("btn-fit").addEventListener("click", () => { mapState.follow = null; fitCity(); });
  $("map-style").addEventListener("change", () => setMapStyle($("map-style").value));

  // Team comms
  const msgForm = $("msg-form");
  const sendMessage = withBusy(msgForm.querySelector("button[type=submit]"), async () => {
    const text = $("msg-text").value.trim();
    if (!text) { $("msg-text").focus(); return; }
    try {
      await api("/api/messages", { to: $("msg-to").value, text });
      $("msg-text").value = "";
      $("feed").scrollTop = $("feed").scrollHeight;
      poll();
    } catch (err) { setStatus(err.message, "error"); }
  });
  msgForm.addEventListener("submit", sendMessage);
  $("msg-text").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendMessage(); } });
  $("msg-to").addEventListener("change", () => selectVehicle($("msg-to").value === "all" ? null : $("msg-to").value));
  document.querySelectorAll("#control-quick .chip-btn").forEach((chip) => chip.addEventListener("click", () => {
    $("msg-text").value = chip.dataset.text;
    $("msg-text").focus();
  }));
  document.querySelectorAll(".feed-filter .chip-btn").forEach((chip) => chip.addEventListener("click", () => {
    comms.filter = chip.dataset.filter;
    document.querySelectorAll(".feed-filter .chip-btn").forEach((c) => c.setAttribute("aria-pressed", String(c === chip)));
    renderFeed(state.messages || []);
  }));
  document.addEventListener("visibilitychange", () => { if (!document.hidden) { comms.unread = 0; } });
  initDictation($("msg-voice"), $("msg-text"), () => $("voice-lang").value);

  const mobilizeBtn = $("btn-mobilize");
  mobilizeBtn.addEventListener("click", withBusy(mobilizeBtn, async () => {
    if (!alarm.active) return;
    try {
      const res = await api(`/api/emergencies/${encodeURIComponent(alarm.active.id)}/mobilize`, {});
      setStatus(`Mobilised to ${alarm.active.zone_name}: ${res.teams.join(", ") || "queued until teams are free"} (${res.order}).`, "success");
      poll();
    } catch (err) { setStatus(err.message, "error"); }
  }));

  const ackBtn = $("btn-ack");
  ackBtn.addEventListener("click", withBusy(ackBtn, async () => {
    if (!alarm.active) return;
    try { await api(`/api/emergencies/${encodeURIComponent(alarm.active.id)}/ack`, {}); poll(); } catch (err) { setStatus(err.message, "error"); }
  }));

  const sitrepBtn = $("btn-sitrep");
  sitrepBtn.addEventListener("click", withBusy(sitrepBtn, async () => {
    $("sitrep").replaceChildren(el("p", { className: "muted", text: "Commander is assessing the situation…" }));
    try { showSitrep(await api("/api/sitrep", {})); } catch (err) {
      $("sitrep").replaceChildren(el("p", { className: "muted", text: err.message }));
    }
  }));

  const alertBtn = $("btn-alert");
  alertBtn.addEventListener("click", withBusy(alertBtn, async () => {
    try {
      const alert = await api("/api/alert", {});
      $("alert-panel").hidden = false;
      $("alert-en").textContent = alert.english;
      $("alert-te").textContent = alert.telugu;
      $("alert-ur").textContent = alert.urdu;
      $("alert-source").textContent = alert.source === "gemini" ? "Gemini" : "Template";
      $("alert-panel").scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (err) { setStatus(err.message, "error"); }
  }));

  document.querySelectorAll(".mode-btn").forEach((button) => {
    button.addEventListener("click", withBusy(button, async () => {
      const mode = button.dataset.mode;
      if (mode === state.mode) return;
      const msg = mode === "live"
        ? "Switch to LIVE mode? The drill ends; the swarm runs in real time on real weather, driver GPS and reported stock."
        : "Switch to DRILL mode? A rehearsal cloudburst will start.";
      if (!window.confirm(msg)) return;
      await api("/api/mode", { mode });
      resetView();
      poll();
    }));
  });

  const resetBtn = $("btn-reset");
  resetBtn.addEventListener("click", withBusy(resetBtn, async () => {
    if (!window.confirm("Reset? All orders and progress will be cleared.")) return;
    await api("/api/reset", {});
    resetView();
    poll();
  }));
}

function resetView() {
  mapState.vehicles.forEach((entry) => entry.marker.remove());
  mapState.vehicles.clear();
  mapState.lastGps.clear();
  alarm.seen.clear();
  state.lastAlertTick = -1;
  delete $("sitrep").dataset.tick;
  $("sitrep").replaceChildren(el("p", { className: "muted", text: "Scenario reset." }));
  $("sitrep-source").hidden = true;
  $("alert-panel").hidden = true;
}

// ------------------------------------------------------------------ boot
document.addEventListener("DOMContentLoaded", () => {
  document.body.append(el("div", { id: "sr-alerts", className: "visually-hidden", role: "alert" }));
  initMap();
  loadCityPicks();
  initVoice();
  bindForms();
  document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
  poll();
});
