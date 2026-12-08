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
const SVG_NS = "http://www.w3.org/2000/svg";
function icon(name, cls = "ic") {
  const node = document.createElementNS(SVG_NS, "svg");
  node.setAttribute("class", cls);
  node.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(SVG_NS, "use");
  use.setAttribute("href", `/static/icons.svg#${name}`);
  node.append(use);
  return node;
}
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
const ROUTE_COLOUR = { truck: "#f5b83d", van: "#5eead4", boat: "#7cc4ff", drone: "#c084fc" };
const REDUCED_MOTION = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
const geo = { shapes: {}, version: -1, provider: "straight" };
const mapState = { map: null, ready: false, offline: false, pitched: true, vehicles: new Map(), lastGps: new Map(), last: null, fitted: false, follow: null };
const compassOf = (deg) => (deg === null || deg === undefined ? "" : COMPASS[Math.round((((deg % 360) + 360) % 360) / 45) % 8]);
const EMPTY = { type: "FeatureCollection", features: [] };

function initMap() {
  if (!window.maplibregl) { $("map").textContent = "Map library failed to load; see the tables below."; return; }
  maplibregl.setWorkerUrl("/static/vendor/maplibre/maplibre-gl-csp-worker.js");
  const map = new maplibregl.Map({
    container: "map", style: `${STYLE_BASE}${document.documentElement.dataset.theme === "dark" ? "dark" : "liberty"}`, center: [78.46, 17.405], zoom: 11.2,
    pitch: 55, bearing: -12, attributionControl: { compact: true }, maxPitch: 75,
  });
  map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), "top-left");
  map.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-left");
  mapState.map = map;
  map.on("style.load", () => { addOverlay(); mapState.ready = true; applyRadar(); if (mapState.last) drawAll(mapState.last); });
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
  for (const id of ["storm", "roads", "routes", "zones", "zone-cols", "suppliers", "needs"]) {
    if (!map.getSource(id)) map.addSource(id, { type: "geojson", data: EMPTY });
  }
  const add = (layer) => { if (!map.getLayer(layer.id)) map.addLayer(layer); };
  add({ id: "needs-heat", type: "heatmap", source: "needs", layout: { visibility: heatOn ? "visible" : "none" }, paint: {
    "heatmap-weight": ["get", "weight"], "heatmap-intensity": 1.2, "heatmap-radius": ["interpolate", ["linear"], ["zoom"], 9, 30, 14, 90],
    "heatmap-opacity": 0.75,
    "heatmap-color": ["interpolate", ["linear"], ["heatmap-density"], 0, "rgba(0,0,0,0)", 0.2, "#fde68a", 0.5, "#f97316", 0.8, "#dc2626", 1, "#7f1d1d"] } });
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
  const unmet = new Map(s.needs.map((n) => [n.zone,
    Object.values(n.still_needed).reduce((a, b) => a + b, 0) + Object.values(n.in_transit).reduce((a, b) => a + b, 0)]));
  s.emergencies.filter((e) => !e.acknowledged).forEach((e) => unmet.set(e.zone, (unmet.get(e.zone) || 0) + 500));
  const peak = Math.max(1, ...unmet.values());
  setData("needs", s.zones.filter((z) => unmet.get(z.id)).map((z) => feature({ type: "Point", coordinates: [z.lon, z.lat] }, { weight: unmet.get(z.id) / peak })));
  if (replay.active) return; // the replay timeline is drawing the map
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

function roadKm(a, b) {
  const road = state.roads.find((r) => (r.a === a && r.b === b) || (r.a === b && r.b === a));
  return road ? road.km : distKm(...[a, b].map((id) => { const z = state.zones.get(id); return [z.lat, z.lon]; }));
}

// Dead reckoning: where the vehicle is *now*, from its last reported position, speed and the real road shape.
function predict(model, now) {
  if (model.gps) return { point: model.gps, heading: model.gpsHeading };
  const zone = state.zones.get(model.zone);
  if (!zone) return null;
  if (!model.next) return { point: [zone.lat, zone.lon], heading: null };
  const elapsedTicks = Math.min(3, Math.max(0, (now - model.received) / (model.secPerTick * 1000)));
  let travel = model.progress + model.speed * elapsedTicks;
  const chain = [model.zone, ...model.path];
  for (let i = 0; i < chain.length - 1; i += 1) {
    const km = roadKm(chain[i], chain[i + 1]) || 0.001;
    if (travel <= km || i === chain.length - 2) return along(shapeFor(chain[i], chain[i + 1]), Math.min(1, travel / km));
    travel -= km;
  }
  return { point: [zone.lat, zone.lon], heading: null };
}

function motionLoop(now) {
  if (mapState.map && mapState.vehicles.size && !document.hidden && !replay.active) {
    mapState.vehicles.forEach((entry, id) => {
      if (!entry.model) return;
      const p = REDUCED_MOTION ? entry.snapshotPlace : predict(entry.model, now);
      if (!p) return;
      entry.marker.setLngLat(ll(p.point));
      if (p.heading !== null && p.heading !== undefined) entry.heading = p.heading;
      else if (!entry.model.next && !entry.model.gps) entry.heading = null;
      rotateArrow(entry);
      if (mapState.follow === id) mapState.map.setCenter(ll(p.point));
    });
  }
  requestAnimationFrame(motionLoop);
}
requestAnimationFrame(motionLoop);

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
      entry = { marker, box, arrow, label, heading: null };
      mapState.vehicles.set(v.id, entry);
    }
    entry.snapshotPlace = place;
    entry.model = {
      zone: v.zone, next: v.next, path: v.path, progress: v.progress_km, speed: v.speed,
      gps: v.gps, gpsHeading: place.heading, received: performance.now(), secPerTick: state.secondsPerTick || 2,
    };
    entry.heading = place.heading;
    v.heading = place.heading;
    rotateArrow(entry);
    const dir = place.heading === null ? "" : ` ➜ ${compassOf(place.heading)}`;
    entry.label.textContent = `${v.id}${dir}${v.eta_min !== null && v.eta_min !== undefined ? ` · ${v.eta_min}′` : ""}${v.available ? "" : " · off duty"}`;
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

const SATELLITE_STYLE = {
  version: 8,
  glyphs: "https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf",
  sources: { sat: { type: "raster", tileSize: 256, maxzoom: 19, attribution: "Imagery © Esri, Maxar, Earthstar Geographics",
    tiles: ["https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"] } },
  layers: [{ id: "sat", type: "raster", source: "sat" }],
};

// ------------------------------------------------------------------ replay timeline
const replay = { active: false, frames: [], idx: 0, timer: null };

async function startReplay() {
  try {
    replay.frames = await api("/api/history");
  } catch (err) { setStatus(err.message, "error"); return; }
  if (!replay.frames.length) { setStatus("Nothing to replay yet.", ""); return; }
  replay.active = true;
  mapState.follow = null;
  $("btn-replay").setAttribute("aria-pressed", "true");
  $("replay-bar").hidden = false;
  const slider = $("replay-slider");
  slider.max = String(replay.frames.length - 1);
  slider.value = "0";
  renderFrame(0);
}

function stopReplay() {
  replay.active = false;
  clearInterval(replay.timer); replay.timer = null;
  $("replay-play").textContent = "▶ Play";
  $("btn-replay").setAttribute("aria-pressed", "false");
  $("replay-bar").hidden = true;
  if (mapState.last) drawAll(mapState.last);
}

function renderFrame(i) {
  replay.idx = i;
  const frame = replay.frames[i];
  const latest = replay.frames.at(-1).tick;
  $("replay-time").textContent = `Minute ${frame.tick} · ${latest - frame.tick} min before now`;
  for (const [id, lat, lon, phase] of frame.vehicles) {
    const entry = mapState.vehicles.get(id);
    if (!entry) continue;
    entry.marker.setLngLat([lon, lat]);
    entry.arrow.style.visibility = "hidden";
    entry.box.classList.toggle("veh-idle", phase === "idle");
  }
  setData("zones", [...state.zones.values()].map((z) => feature({ type: "Point", coordinates: [z.lon, z.lat] },
    { id: z.id, name: z.name, hazard: frame.hazard[z.id] ?? 0, shelter: z.shelter, forecast: false })));
  setData("zone-cols", [...state.zones.values()].filter((z) => (frame.hazard[z.id] ?? 0) > 0.02)
    .map((z) => feature(circlePolygon([z.lat, z.lon], 0.35), { id: z.id, hazard: frame.hazard[z.id] })));
  setData("routes", []);
}

function toggleReplayPlay() {
  if (replay.timer) { clearInterval(replay.timer); replay.timer = null; $("replay-play").textContent = "▶ Play"; return; }
  if (replay.idx >= replay.frames.length - 1) replay.idx = 0;
  $("replay-play").textContent = "⏸ Pause";
  replay.timer = setInterval(() => {
    if (replay.idx >= replay.frames.length - 1) { toggleReplayPlay(); return; }
    $("replay-slider").value = String(replay.idx + 1);
    renderFrame(replay.idx + 1);
  }, 120);
}

function setMapStyle(name) {
  mapState.ready = false;
  mapState.offline = false;
  mapState.map.setStyle(name === "satellite" ? SATELLITE_STYLE : `${STYLE_BASE}${name}`);
}

// Live rain radar (RainViewer, updated every 10 minutes worldwide).
const radar = { on: false, url: null, fetchedAt: 0 };
async function refreshRadar() {
  try {
    const data = await (await fetch("https://api.rainviewer.com/public/weather-maps.json")).json();
    const frame = data.radar.past.at(-1);
    radar.url = `${data.host}${frame.path}/256/{z}/{x}/{y}/2/1_1.png`;
    radar.time = new Date(frame.time * 1000);
    radar.fetchedAt = Date.now();
  } catch { radar.url = null; }
}
function applyRadar() {
  const map = mapState.map;
  if (!map || !mapState.ready) return;
  if (map.getLayer("radar")) map.removeLayer("radar");
  if (map.getSource("radar")) map.removeSource("radar");
  if (!radar.on || !radar.url) return;
  map.addSource("radar", { type: "raster", tiles: [radar.url], tileSize: 256, attribution: "Radar © RainViewer" });
  map.addLayer({ id: "radar", type: "raster", source: "radar", paint: { "raster-opacity": 0.6 } }, "roads-open");
}
async function toggleRadar() {
  radar.on = !radar.on;
  $("btn-radar").setAttribute("aria-pressed", String(radar.on));
  if (radar.on && (!radar.url || Date.now() - radar.fetchedAt > 10 * 60 * 1000)) await refreshRadar();
  if (radar.on && !radar.url) setStatus("Rain radar is unavailable right now.", "error");
  else if (radar.on) $("road-source").textContent = `Rain radar from RainViewer, ${radar.time.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}.`;
  applyRadar();
}
setInterval(async () => { if (radar.on) { await refreshRadar(); applyRadar(); } }, 10 * 60 * 1000);

let heatOn = false;
function toggleHeat() {
  heatOn = !heatOn;
  $("btn-heat").setAttribute("aria-pressed", String(heatOn));
  if (mapState.map?.getLayer("needs-heat")) mapState.map.setLayoutProperty("needs-heat", "visibility", heatOn ? "visible" : "none");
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
    el("td", { text: z.now ? sky(z.now.code).text : "–" }),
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
  set("m-boat", `${m.boat_deliveries} · ${m.drone_deliveries ?? 0}`);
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
  $("sub-zone").replaceChildren(...zoneOptions(() => true));
  $("sub-lang").replaceChildren(...["English", ...s.city.languages].map((l) => el("option", { value: l, text: l })));
  $("s-supplier").replaceChildren(...s.suppliers.map((sup) => el("option", { value: sup.id, text: sup.name })));
}

async function render(s) {
  await ensureGeometry(s.roads_version);
  s.zones.forEach((z) => state.zones.set(z.id, z));
  state.roads = s.roads;
  if (!state.initialised) initSelects(s);
  state.lookahead = s.lookahead_minutes;
  state.secondsPerTick = s.seconds_per_tick;
  renderCity(s.city);
  renderMode(s.mode);
  renderMetrics(s);
  renderWeather(s.weather_now, s.live_weather);
  mapState.last = s;
  drawAll(s);
  renderTables(s);
  renderNeeds(s.needs, s.deliveries);
  renderShelters(s.shelters);
  if (s.community) { renderCommunity(s.community); renderIncoming(s.community.incoming); renderChats(s.community.chats); }
  renderRestock(s.restock);
  renderComms(s);
  renderSubscribers(s);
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
  $("city-go").hidden = true;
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
      el("p", { text: `Couldn't switch to ${name}. ${err.message}` }),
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
    const kinds = ["truck", "van", "boat", "drone"].filter((k) => row[k]);
    return el("li", { title: row.vehicles.join(", ") }, [
      el("span", { className: "fa-name", text: row.name }),
      ...kinds.flatMap((k) => [icon(k, "ic ic-sm"), el("b", { text: String(row[k]) })]),
    ]);
  }));
  if (!$("msg-to").dataset.ready || $("msg-to").options.length !== s.vehicles.length + 1) {
    const keep = $("msg-to").value;
    $("msg-to").replaceChildren(el("option", { value: "all", text: "All teams" }),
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
      el("b", {}, [el("span", { className: `dot ${!v.available ? "off" : cut ? "cut" : v.phase}`, "aria-hidden": "true" }), document.createTextNode(`${v.id}${v.gps ? " · GPS" : ""}${mapState.follow === v.id ? " · following" : ""}`)]),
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
      el("span", { className: "who-line" }, [icon(m.from === "Control" ? "headset" : "truck", "ic ic-sm"),
        el("span", { className: "who", text: m.from === "Control" ? "Control" : m.from }), document.createTextNode(` → ${to}`)]),
      el("span", { text: `${time} · ${m.tick}′${m.from === "Control" && m.to !== "all" ? (m.seen ? " ✓✓" : " ✓") : ""}` }),
    ]);
    const body = [meta, el("span", { text: m.text })];
    if (m.translation) body.push(el("span", { className: "tr", text: `Translation: ${m.translation}` }));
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
    for (const m of fresh.filter((x) => x.kind === "alert" && x.from !== "Control")) notify(`${m.from} needs attention`, m.text);
  }
  comms.lastId = newest;
  $("comms-unread").hidden = comms.unread === 0;
  $("comms-unread").textContent = `${comms.unread} new`;
  renderFeed(s.messages);
}

// ------------------------------------------------------------------ weather now (WMO weather codes)
const WMO = {
  0: ["Clear sky", "sun", "moon"], 1: ["Mainly clear", "sun", "moon"], 2: ["Partly cloudy", "cloud-sun", "cloud"], 3: ["Overcast", "cloud"],
  45: ["Fog", "fog"], 48: ["Freezing fog", "fog"], 51: ["Light drizzle", "rain"], 53: ["Drizzle", "rain"], 55: ["Heavy drizzle", "rain"],
  56: ["Freezing drizzle", "rain"], 57: ["Freezing drizzle", "rain"], 61: ["Light rain", "rain"], 63: ["Rain", "rain"], 65: ["Heavy rain", "rain"],
  66: ["Freezing rain", "rain"], 67: ["Freezing rain", "rain"], 71: ["Light snow", "snow"], 73: ["Snow", "snow"], 75: ["Heavy snow", "snow"],
  77: ["Snow grains", "snow"], 80: ["Rain showers", "rain"], 81: ["Heavy showers", "rain"], 82: ["Violent showers", "storm"],
  85: ["Snow showers", "snow"], 86: ["Snow showers", "snow"], 95: ["Thunderstorm", "storm"], 96: ["Thunderstorm, hail", "storm"], 99: ["Severe thunderstorm", "storm"],
};
function sky(code, isDay = true) {
  const entry = WMO[code];
  if (!entry) return { text: "–", icon: "cloud" };
  return { text: entry[0], icon: !isDay && entry[2] ? entry[2] : entry[1] };
}
function setIcon(svgNode, name) { svgNode.querySelector("use").setAttribute("href", `/static/icons.svg#${name}`); }
const COMPASS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];
const fmt = (v, unit, digits = 0) => (v === null || v === undefined ? "–" : `${Number(v).toFixed(digits)}${unit}`);

function renderWeather(now, liveStatus) {
  if (!now) {
    setIcon($("wx-icon"), liveStatus === "unavailable" ? "alert" : "cloud");
    $("wx-temp").textContent = "--";
    $("wx-cond").textContent = liveStatus === "unavailable" ? "Live weather unavailable (check internet)" : liveStatus === "disabled" ? "Live weather is switched off" : "Waiting for live weather…";
    return;
  }
  const s = sky(now.code, now.is_day);
  setIcon($("wx-icon"), s.icon);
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
      el("span", { className: "i", title: hs.text }, [icon(hs.icon, "ic ic-md")]),
      el("span", { className: "t", text: fmt(h.temp_c, "°") }),
      el("span", { className: "r" }, [icon("droplet", "ic ic-xs"), document.createTextNode(fmt(h.rain_chance, "%"))]),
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
    lines.push(el("p", { text: `${s.text}, ${fmt(n.temp_c, "°C", 1)} (feels ${fmt(n.feels_c, "°C")})` }));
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
    el("span", { className: "ev-msg" }, [
      document.createTextNode(`${fmtItems(d.items)} → ${d.to} (from ${d.from}, ${d.order})${d.note ? ` · “${d.note}”` : ""} `),
      ...(d.verified === true ? [el("span", { className: "proof ok", text: "Code verified" })] : d.verified === false ? [el("span", { className: "proof bad", text: "Wrong code" })] : []),
      ...(d.photo ? [el("a", { className: "proof", href: d.photo, target: "_blank", rel: "noopener", text: "Photo" })] : []),
      ...(d.signature ? [el("a", { className: "proof", href: d.signature, target: "_blank", rel: "noopener", text: "Signature" })] : []),
    ]),
  ])) : [el("li", { className: "muted", text: "No deliveries reported yet." })]));
}

// ------------------------------------------------------------------ emergencies: banner and silent notifications
const alarm = { enabled: false, seen: new Set(), active: null };

// Quiet on-screen notification (no sound). Stays 10 s, or until closed.
function notify(title, body, kind = "alert") {
  const box = el("div", { className: `toast toast-${kind}`, role: kind === "alert" ? "alert" : "status" }, [
    icon(kind === "alert" ? "alert" : "bell", "ic"),
    el("div", { className: "toast-text" }, [el("strong", { text: title }), el("span", { text: body })]),
  ]);
  const close = el("button", { type: "button", className: "toast-close", "aria-label": "Dismiss notification", text: "×" });
  close.addEventListener("click", () => box.remove());
  box.append(close);
  $("toasts").append(box);
  while ($("toasts").children.length > 3) $("toasts").firstElementChild.remove();
  setTimeout(() => box.remove(), 10000);
  if (alarm.enabled && document.hidden && "Notification" in window && Notification.permission === "granted") {
    new Notification(title, { body, silent: true });  // system notification when the tab is in the background
  }
}

function enableAlerts() {
  alarm.enabled = !alarm.enabled;
  if (alarm.enabled && "Notification" in window && Notification.permission === "default") Notification.requestPermission();
  const button = $("btn-enable-alerts");
  button.setAttribute("aria-pressed", String(alarm.enabled));
  button.querySelector("span").textContent = alarm.enabled ? "Notifications on" : "Notifications";
  notify("Notifications", alarm.enabled ? "You'll also get desktop notifications when this tab is in the background." : "Desktop notifications off. On-screen notices still show.", "info");
}

function handleEmergencies(emergencies) {
  const open = emergencies.filter((e) => !e.acknowledged);
  for (const e of emergencies) {
    if (alarm.seen.has(e.id)) continue;
    alarm.seen.add(e.id);
    if (!state.initialised || e.acknowledged) continue; // don't replay history on page load
    notify(`Emergency · ${e.zone_name}`, e.message);
  }
  const banner = $("emergency-banner");
  if (!open.length) {
    banner.hidden = true;
    alarm.active = null;
    return;
  }
  const top = open[0];
  alarm.active = top;
  banner.hidden = false;
  $("emg-title").textContent = `EMERGENCY · ${top.zone_name}`;
  $("emg-message").textContent = `${top.message} (minute ${top.tick}, ${top.kind})`;
  const photoLink = $("emg-photo");
  photoLink.hidden = !top.photo;
  if (top.photo) photoLink.href = top.photo;
  $("emg-more").textContent = open.length > 1 ? `+${open.length - 1} more open: ${open.slice(1, 5).map((e) => e.zone_name).join(", ")}` : "";
  $("btn-mobilize").textContent = top.mobilized ? "Teams mobilised · send more" : `Mobilise all teams to ${top.zone_name}`;
}

// ------------------------------------------------------------------ shelters & restock
function renderShelters(rows) {
  const days = (d) => (d === null || d === undefined ? "–" : d >= 1 ? `${d} days` : `${Math.round(d * 24)} h`);
  renderRows("shelter-rows", rows.length ? rows.map((r) => el("tr", { className: r.sos ? "row-alert" : "" }, [
    el("th", { scope: "row", text: r.name }),
    el("td", { className: "num", text: r.people.toLocaleString() }),
    el("td", { text: hazardLabel(r.hazard) }),
    el("td", { text: fmtItems(r.received) }),
    el("td", { className: `num ${r.water_days < 1 ? "low" : ""}`, text: days(r.water_days) }),
    el("td", { className: `num ${r.food_days < 1 ? "low" : ""}`, text: days(r.food_days) }),
    el("td", { className: "num", text: String(r.safe) }),
    el("td", { text: r.sos ? "SOS open" : "–" }),
    el("td", { className: "code", text: r.code || "–" }),
  ])) : [el("tr", {}, [el("td", { colspan: "9", className: "muted", text: "No shelters in this city." })])]);
}

function renderCommunity(c) {
  $("missing-badge").textContent = `${c.missing_open} open · ${c.found} found`;
  $("missing-rows").replaceChildren(...(c.missing.length ? c.missing.map((p) => {
    const row = el("li", { className: p.status === "found" ? "is-done" : "" }, [
      el("div", {}, [
        el("strong", { text: `${p.name}${p.age !== null ? `, ${p.age}` : ""}` }),
        el("span", { className: "muted", text: ` · ${p.area}${p.description ? ` · ${p.description}` : ""}${p.contact ? ` · family ${p.contact}` : ""}` }),
      ]),
    ]);
    if (p.status === "found") {
      row.append(el("span", { className: "pill s-delivered", text: `Found${p.found_at ? ` · ${p.found_at}` : ""}` }));
    } else {
      const button = el("button", { type: "button", className: "btn btn-small", text: "Mark found" });
      button.addEventListener("click", async () => {
        const note = window.prompt(`Where was ${p.name} found? (optional note)`, "") ?? null;
        if (note === null) return;
        try { await api(`/api/missing/${encodeURIComponent(p.id)}/found`, { note }); notify("Person found", `${p.name} marked safe.`, "info"); poll(); }
        catch (err) { setStatus(err.message, "error"); }
      });
      row.append(button);
    }
    return row;
  }) : [el("li", { className: "muted", text: "No missing-person reports." })]));

  const skills = Object.entries(c.volunteers_by_skill).map(([k, n]) => `${c.skill_labels[k] || k}: ${n}`).join(" · ");
  $("vol-badge").textContent = `${c.volunteers_available} available of ${c.volunteers_total}`;
  $("vol-skills").textContent = skills || "Local people with boats, tractors and skills who signed up to help.";
  $("vol-rows").replaceChildren(...(c.volunteers.length ? [...c.volunteers].reverse().map((v) => {
    const row = el("li", { className: v.status === "called" ? "is-busy" : "" }, [
      el("div", {}, [
        el("strong", { text: v.name }),
        el("span", { className: "muted", text: ` · ${v.area} · ${v.skills.map((k) => c.skill_labels[k] || k).join(", ")} · ${v.phone}` }),
        ...(v.task ? [el("div", { className: "small", text: `On task: ${v.task}` })] : []),
      ]),
    ]);
    const button = el("button", { type: "button", className: `btn btn-small${v.status === "called" ? "" : " btn-primary"}`,
      text: v.status === "called" ? "Release" : "Call in" });
    button.addEventListener("click", async () => {
      try {
        if (v.status === "called") {
          await api(`/api/volunteers/${encodeURIComponent(v.id)}/release`, {});
        } else {
          const task = window.prompt(`Task for ${v.name}:`, v.skills.includes("boat") ? "Boat rescue" : "Help at relief shelter");
          if (!task) return;
          const res = await api(`/api/volunteers/${encodeURIComponent(v.id)}/call`, { task });
          notify("Volunteer called", `${v.name}: ${res.task} (SMS ${res.sms})`, "info");
        }
        poll();
      } catch (err) { setStatus(err.message, "error"); }
    });
    row.append(button);
    return row;
  }) : [el("li", { className: "muted", text: "No volunteers yet. Share the citizen page so people can sign up." })]));
}

// ------------------------------------------------------------------ incoming from the public + citizen chat
const INCOMING_ICON = { sos: "alert", order: "package", missing: "users", chat: "headset" };
const inbox = { seen: new Set(), primed: false };
const chat = { open: null, threads: [] };

async function sendNearestTeam(item, task) {
  try {
    const res = await api("/api/nearest-team", { zone: item.zone, task });
    notify("Team sent", `${res.team} is going to ${res.area}.`, "info");
    poll();
  } catch (err) { notify("No team sent", err.message, "info"); }
}

async function sendNearestVolunteer(item, task) {
  try {
    const list = await api(`/api/volunteers/nearest?zone=${encodeURIComponent(item.zone)}`);
    if (!list.length) { notify("No volunteer free", "No available volunteer yet. Share the citizen page so people can sign up.", "info"); return; }
    const res = await api(`/api/volunteers/${encodeURIComponent(list[0].id)}/call`, { task, zone: item.zone });
    notify("Volunteer called", `${res.name}: ${res.task}`, "info");
    poll();
  } catch (err) { setStatus(err.message, "error"); }
}

function renderIncoming(items) {
  const fresh = items.filter((i) => !i.done);
  $("incoming-badge").textContent = `${fresh.length} need action`;
  const badge = $("badge-inbox");
  if (badge) { badge.hidden = fresh.length === 0; badge.textContent = String(fresh.length); }
  for (const i of items) {
    const key = `${i.type}:${i.id}:${i.tick}`;
    if (inbox.seen.has(key)) continue;
    inbox.seen.add(key);
    if (inbox.primed && !i.done) notify(i.title, i.text, i.type === "sos" ? "alert" : "info");
  }
  inbox.primed = true;
  $("incoming-rows").replaceChildren(...(items.length ? items.map((i) => {
    const actions = el("div", { className: "row" });
    const task = i.type === "missing" ? `Search for ${i.title.replace("Missing · ", "")}` : i.type === "sos" ? "Respond to SOS" : "Check and help";
    if (i.type === "chat") {
      const open = el("button", { type: "button", className: "btn btn-small btn-primary", text: "Open chat" });
      open.addEventListener("click", () => openChat(i.id));
      actions.append(open);
    }
    if (!i.done || i.type !== "order") {
      const team = el("button", { type: "button", className: "btn btn-small", text: "Send nearest team" });
      team.addEventListener("click", () => sendNearestTeam(i, task));
      const vol = el("button", { type: "button", className: "btn btn-small", text: "Nearest volunteer" });
      vol.addEventListener("click", () => sendNearestVolunteer(i, task));
      actions.append(team, vol);
    }
    return el("li", { className: `incoming incoming-${i.type}${i.done ? " is-done" : ""}` }, [
      icon(INCOMING_ICON[i.type] || "bell", "ic"),
      el("div", { className: "incoming-body" }, [
        el("strong", { text: i.title }),
        el("span", { className: "small", text: i.text }),
        el("span", { className: "muted small", text: `minute ${i.tick}${i.done ? " · handled" : ""}` }),
        actions,
      ]),
    ]);
  }) : [el("li", { className: "muted", text: "Nothing from the public yet. SOS, missing-person reports and chats appear here." })]));
}

function renderChats(threads) {
  chat.threads = threads;
  const unread = threads.reduce((n, t) => n + t.unread, 0);
  $("chat-badge").textContent = `${unread} unread`;
  $("chat-threads").replaceChildren(...(threads.length ? threads.map((t) => {
    const button = el("button", { type: "button", className: "chat-thread", "aria-pressed": String(chat.open === t.id) }, [
      el("strong", { text: t.name }),
      el("span", { className: "muted small", text: t.area }),
      ...(t.unread ? [el("span", { className: "nav-badge", text: String(t.unread) })] : []),
    ]);
    button.addEventListener("click", () => openChat(t.id));
    return el("li", {}, [button]);
  }) : [el("li", { className: "muted small", text: "No chats yet. People start one from the Chat tab on the citizen page." })]));
  if (chat.open) drawThread(threads.find((t) => t.id === chat.open));
}

function drawThread(thread) {
  if (!thread) return;
  $("chat-with").textContent = `${thread.name} · ${thread.area}`;
  const log = $("chat-log");
  const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
  log.replaceChildren(...thread.messages.map((m) => el("li", { className: `bubble ${m.from === "control" ? "mine" : "theirs"}` }, [
    el("span", { text: m.text }),
    el("time", { className: "muted", dateTime: m.at, text: new Date(m.at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) }),
  ])));
  if (atBottom) log.scrollTop = log.scrollHeight;
}

async function openChat(id) {
  chat.open = id;
  setView("inbox");
  $("chat-input").disabled = false; $("chat-send").disabled = false;
  const thread = chat.threads.find((t) => t.id === id);
  renderChats(chat.threads);
  if (thread) { $("chat-log").scrollTop = $("chat-log").scrollHeight; }
  document.querySelector('[data-key="chat"]')?.scrollIntoView({ block: "nearest" });
  $("chat-input").focus({ preventScroll: true });
  try { await api(`/api/chats/${encodeURIComponent(id)}/read`, {}); } catch { /* best effort */ }
}

async function sendChat(text) {
  if (!chat.open || !text.trim()) return;
  try {
    const thread = await api(`/api/chats/${encodeURIComponent(chat.open)}/reply`, { text: text.trim() });
    $("chat-input").value = "";
    const i = chat.threads.findIndex((t) => t.id === thread.id);
    if (i >= 0) chat.threads[i] = thread;
    drawThread(thread);
    $("chat-log").scrollTop = $("chat-log").scrollHeight;
  } catch (err) { setStatus(err.message, "error"); }
}

function initChat() {
  $("chat-form").addEventListener("submit", (event) => { event.preventDefault(); sendChat($("chat-input").value); });
  for (const chip of document.querySelectorAll("#chat-quick [data-say]")) {
    chip.addEventListener("click", () => (chat.open ? sendChat(chip.dataset.say) : notify("Pick a conversation", "Choose a chat on the left first.", "info")));
  }
}

function renderRestock(tips) {
  $("restock-list").replaceChildren(...(tips.length ? tips.map((t) => el("li", {}, [
    el("strong", { text: `Move ${t.qty} ${t.item}` }),
    el("span", { text: ` from ${t.from} → ${t.to} (only ${t.left} left there)` }),
  ])) : [el("li", { className: "muted", text: "All depots are well stocked." })]));
}

// ------------------------------------------------------------------ public SMS
const LANG_CODES = { English: "en", Telugu: "te", Urdu: "ur", Hindi: "hi", Kannada: "kn", Tamil: "ta", Malayalam: "ml",
  Marathi: "mr", Bengali: "bn", Gujarati: "gu", Punjabi: "pa", Odia: "or", Assamese: "as" };

function renderSubscribers(s) {
  const subs = s.subscribers;
  const affected = new Set(subs.affected);
  const inAffected = Object.entries(subs.by_zone).filter(([z]) => !affected.size || affected.has(z)).reduce((n, [, c]) => n + c, 0);
  state.affectedSubscribers = inAffected;
  $("sub-count").textContent = subs.total
    ? `${subs.total} citizen(s) signed up · ${inAffected} in areas affected now. Public sign-up page: /alerts`
    : "No one signed up yet. Share the public sign-up page: /alerts";
  $("btn-send-sms").disabled = inAffected === 0;
  $("btn-send-sms").textContent = `Send SMS to ${inAffected} citizen(s) in affected areas`;
  $("sms-provider").textContent = s.sms_enabled ? "SMS provider: Twilio connected" : "SMS provider not set up: sending runs in preview mode";
}

// ------------------------------------------------------------------ collapsible panels
const PANEL_STORE = "reliefswarm.panels";
const panelState = (() => { try { return JSON.parse(window.localStorage.getItem(PANEL_STORE) || "{}"); } catch { return {}; } })();

function savePanels() { try { window.localStorage.setItem(PANEL_STORE, JSON.stringify(panelState)); } catch { /* private mode */ } }

function setPanel(section, open, { save = true } = {}) {
  const button = section.querySelector(":scope > .panel-head .collapse-btn");
  section.classList.toggle("collapsed", !open);
  button?.setAttribute("aria-expanded", String(open));
  if (save) { panelState[section.dataset.key] = open; savePanels(); }
  if (open && section.dataset.key === "map") setTimeout(() => mapState.map?.resize(), 480);
}

function openPanel(key) {
  const section = document.querySelector(`.panel[data-key="${key}"]`);
  if (!section) return;
  setView(section.dataset.view);
  setPanel(section, true);
  section.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

// ------------------------------------------------------------------ pages (sidebar) & theme
const VIEW_TITLES = { overview: "Overview", inbox: "Inbox & chat", stats: "Weather & stats", operations: "Operations", public: "Shelters & public", fleet: "Fleet & supplies", insights: "AI & activity" };

function setView(view) {
  if (!VIEW_TITLES[view]) view = "overview";
  document.querySelectorAll(".panel[data-view]").forEach((p) => { p.hidden = p.dataset.view !== view; });
  document.querySelectorAll("[data-view-btn]").forEach((b) => b.setAttribute("aria-current", b.dataset.viewBtn === view ? "page" : "false"));
  $("view-title").textContent = VIEW_TITLES[view];
  if (typeof applyLanguage === "function" && currentLang !== "en") applyLanguage(currentLang);
  try { window.localStorage.setItem("reliefswarm.view", view); } catch { /* ignore */ }
  if (view === "overview") setTimeout(() => mapState.map?.resize(), 60);
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  const button = $("btn-theme");
  button.setAttribute("aria-pressed", String(theme === "dark"));
  setIcon(button.querySelector("svg"), theme === "dark" ? "sun" : "moon");
  button.querySelector("span").textContent = typeof t === "function" ? t(theme === "dark" ? "Light mode" : "Dark mode") : (theme === "dark" ? "Light mode" : "Dark mode");
}

// ------------------------------------------------------------------ how-to-use tour
const TOUR = [
  { view: "overview", target: ".city-form", title: "1. Pick a city and a mode",
    text: "Choose any Indian city: areas, roads, depots and weather load automatically. Drill plays a simulated cloudburst (1 minute = 2 seconds). Live uses real weather and real time." },
  { view: "overview", target: '[data-key="map"]', title: "2. Watch the swarm live",
    text: "Trucks, vans, boats and purple drones move in real time; arrows show their direction. Blue areas are flooding. Seven AI agents plan every route around the water. Use 3D, rain radar, heatmap and replay above the map." },
  { view: "inbox", target: '[data-key="incoming"]', title: "3. Inbox: act on requests",
    text: "Every SOS, citizen order, missing person and chat lands here with a quiet notification and a red count in the menu. Send the nearest team or the nearest volunteer in one click." },
  { view: "inbox", target: '[data-key="chat"]', title: "4. Chat with people",
    text: "Citizens start a chat from the help page. Reply here by typing or with one-tap phrases like 'On the way' or 'Go to shelter'. Their phone shows your answer in seconds." },
  { view: "stats", target: '[data-key="weather"]', title: "5. Weather & stats",
    text: "Live temperature, rain, wind and the next six hours for the chosen city, plus orders, deliveries, people supplied and boat and drone deliveries." },
  { view: "operations", target: '[data-key="request"]', title: "6. Ask for supplies in any language",
    text: "Type or speak a need in English, Telugu, Hindi or Urdu. The agents pick the depot, the vehicle (truck, boat or drone) and the safest road, and explain why." },
  { view: "public", target: '[data-key="missing"]', title: "7. Help the public",
    text: "Shelters, SMS alerts, missing people and volunteers. Citizens use the Citizen help page (left menu): SOS even by plain SMS with no internet, in four languages." },
  { view: "overview", target: "#comms", title: "8. Talk to every team",
    text: "Team comms on the right: see what drivers report, message all teams or one vehicle, and use one-tap orders. Drivers use the Driver app from the left menu." },
  { view: "overview", target: "#btn-download", title: "9. Download the report",
    text: "One click saves the shift report for Excel or Google Sheets. Switch the language at the bottom-left, and reopen this guide any time from 'How to use'." },
];
const tour = { step: 0, target: null };

function showTourStep(index) {
  tour.step = Math.max(0, Math.min(TOUR.length - 1, index));
  const step = TOUR[tour.step];
  setView(step.view);
  tour.target?.classList.remove("tour-target");
  tour.target = document.querySelector(step.target);
  tour.target?.classList.add("tour-target");
  tour.target?.scrollIntoView({ block: "center", behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  $("tour-step").textContent = `Step ${tour.step + 1} of ${TOUR.length}`;
  $("tour-title").textContent = step.title;
  $("tour-text").textContent = step.text;
  $("tour-back").disabled = tour.step === 0;
  $("tour-next").textContent = tour.step === TOUR.length - 1 ? "Finish" : "Next";
  $("tour").hidden = false;
  $("tour-next").focus();
}

function endTour() {
  $("tour").hidden = true;
  tour.target?.classList.remove("tour-target");
  tour.target = null;
  try { localStorage.setItem("reliefswarm.toured", "1"); } catch { /* private mode */ }
  setView("overview");
}

function initTour() {
  $("btn-tour").addEventListener("click", () => showTourStep(0));
  $("tour-next").addEventListener("click", () => (tour.step === TOUR.length - 1 ? endTour() : showTourStep(tour.step + 1)));
  $("tour-back").addEventListener("click", () => showTourStep(tour.step - 1));
  $("tour-skip").addEventListener("click", endTour);
  document.addEventListener("keydown", (event) => { if (event.key === "Escape" && !$("tour").hidden) endTour(); });
  let seen = false;
  try { seen = localStorage.getItem("reliefswarm.toured") === "1"; } catch { /* private mode */ }
  if (!seen) setTimeout(() => showTourStep(0), 1200);
}

function initLanguage() {
  let lang = "en";
  try { lang = localStorage.getItem("reliefswarm.lang") || "en"; } catch { /* private mode */ }
  $("ui-lang").value = ["en", "te", "hi", "ur"].includes(lang) ? lang : "en";
  applyLanguage($("ui-lang").value);
  document.documentElement.dir = "ltr";  // keep the dashboard layout left-to-right; text is translated
  $("ui-lang").addEventListener("change", () => { applyLanguage($("ui-lang").value); document.documentElement.dir = "ltr"; });
}

function initViews() {
  document.querySelectorAll("[data-view-btn]").forEach((b) => b.addEventListener("click", () => setView(b.dataset.viewBtn)));
  let view = "overview";
  let theme = "light";
  try {
    view = window.localStorage.getItem("reliefswarm.view") || view;
    theme = window.localStorage.getItem("reliefswarm.theme") || theme;
  } catch { /* ignore */ }
  const bar = document.querySelector(".topbar");
  const syncBar = () => document.documentElement.style.setProperty("--topbar-h", `${bar.offsetHeight}px`);
  if (bar) { syncBar(); if (window.ResizeObserver) new ResizeObserver(syncBar).observe(bar); }
  applyTheme(theme);
  $("map-style").value = theme === "dark" ? "dark" : "liberty";
  setView(view);
  $("btn-theme").addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    applyTheme(next);
    try { window.localStorage.setItem("reliefswarm.theme", next); } catch { /* ignore */ }
    const select = $("map-style");
    if (["liberty", "dark", "positron"].includes(select.value)) {
      select.value = next === "dark" ? "dark" : "liberty";
      setMapStyle(select.value);
    }
  });
}

function initPanels() {
  document.querySelectorAll(".panel[data-key]").forEach((section) => {
    const head = section.querySelector(":scope > .panel-head");
    if (!head) return;
    const body = el("div", { className: "panel-body", id: `body-${section.dataset.key}` });
    const inner = el("div", { className: "panel-inner" });
    [...section.children].filter((child) => child !== head).forEach((child) => inner.append(child));
    body.append(inner);
    section.append(body);
    const title = head.querySelector("h2");
    const button = el("button", { type: "button", className: "collapse-btn", "aria-controls": body.id, "aria-expanded": "true" }, [
      el("span", { className: "chev", "aria-hidden": "true", text: "▾" }),
    ]);
    button.setAttribute("aria-label", `Show or hide ${title.textContent}`);
    head.prepend(button);
    head.classList.add("clickable");
    head.addEventListener("click", (event) => {
      if (event.target.closest("a, select, input") || (event.target.closest("button") && event.target.closest("button") !== button)) return;
      setPanel(section, section.classList.contains("collapsed"));
    });
    const saved = panelState[section.dataset.key];
    setPanel(section, saved === undefined ? !section.hasAttribute("data-collapsed") : saved, { save: false });
  });
  $("btn-toggle-all").addEventListener("click", () => {
    const panels = [...document.querySelectorAll(".panel[data-key]")];
    const anyOpen = panels.some((p) => !p.classList.contains("collapsed") && p.dataset.key !== "map");
    panels.forEach((p) => { if (p.dataset.key !== "map") setPanel(p, !anyOpen); });
    $("btn-toggle-all").textContent = anyOpen ? "Expand all" : "Collapse all";
  });
  $("btn-comms").addEventListener("click", () => {
    const hidden = document.body.classList.toggle("comms-hidden");
    $("btn-comms").setAttribute("aria-expanded", String(!hidden));
    try { window.localStorage.setItem("reliefswarm.comms", hidden ? "hidden" : "shown"); } catch { /* ignore */ }
    setTimeout(() => mapState.map?.resize(), 480);
  });
  try { if (window.localStorage.getItem("reliefswarm.comms") === "hidden") document.body.classList.add("comms-hidden"); } catch { /* ignore */ }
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
    recognition.onend = () => { recognition = null; button.setAttribute("aria-pressed", "false"); button.querySelector("span").textContent = "Speak"; };
    button.setAttribute("aria-pressed", "true");
    button.querySelector("span").textContent = "Stop";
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
    rec.onend = () => { rec = null; button.classList.remove("recording"); };
    button.classList.add("recording");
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
      setStatus(res.duplicate ? "An SOS for this area is already open." : `SOS ${res.id} raised: control room notified.`, res.duplicate ? "" : "success");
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
    $("city-go").hidden = !other;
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
  $("btn-radar").addEventListener("click", toggleRadar);
  $("btn-heat").addEventListener("click", toggleHeat);
  $("btn-replay").addEventListener("click", () => (replay.active ? stopReplay() : startReplay()));
  $("replay-live").addEventListener("click", stopReplay);
  $("replay-play").addEventListener("click", toggleReplayPlay);
  $("replay-slider").addEventListener("input", () => renderFrame(Number($("replay-slider").value)));
  document.querySelectorAll(".quick-nav [data-go]").forEach((b) => b.addEventListener("click", () => openPanel(b.dataset.go)));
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

  const draftAlert = async () => {
    const box = $("alert-texts");
    box.replaceChildren(el("p", { className: "muted", text: "Drafting the alert…" }));
    try {
      const alert = await api("/api/alert", {});
      state.alert = alert;
      $("alert-source").textContent = alert.source === "gemini" ? "Gemini" : "Template";
      box.replaceChildren(...alert.alerts.map((a) => el("p", {}, [
        el("strong", { text: a.language }),
        el("span", { lang: LANG_CODES[a.language] || "en", dir: a.language === "Urdu" ? "rtl" : "auto", text: a.text }),
      ])));
      const text = alert.alerts.map((a) => a.text).join("\n\n");
      $("btn-whatsapp").href = `https://wa.me/?text=${encodeURIComponent(text)}`;
      $("btn-whatsapp").hidden = false;
      $("btn-copy-alert").hidden = false;
      openPanel("public");
    } catch (err) { box.replaceChildren(el("p", { className: "muted", text: err.message })); }
  };
  $("btn-alert").addEventListener("click", withBusy($("btn-alert"), draftAlert));
  $("btn-draft-alert").addEventListener("click", withBusy($("btn-draft-alert"), draftAlert));
  $("btn-copy-alert").addEventListener("click", async () => {
    const text = (state.alert?.alerts || []).map((a) => a.text).join("\n\n");
    try { await navigator.clipboard.writeText(text); $("sms-status").textContent = "Copied to clipboard."; } catch {
      $("sms-status").textContent = "Copy failed: select the text and copy it manually.";
    }
  });
  const smsBtn = $("btn-send-sms");
  smsBtn.addEventListener("click", withBusy(smsBtn, async () => {
    const count = state.affectedSubscribers ?? 0;
    if (!window.confirm(`Send the flood alert by SMS to ${count} signed-up citizen(s) in affected areas?`)) return;
    const out = $("sms-status");
    try {
      const res = await api("/api/alert/sms", {});
      out.className = "form-status success";
      out.textContent = res.preview
        ? `Preview only (no SMS provider set up): ${res.recipients} citizen(s) would get it, e.g. ${res.sample.map((r) => r.to).join(", ") || "none"}.`
        : `SMS sent to ${res.sent} citizen(s)${res.failed ? `, ${res.failed} failed` : ""}.`;
    } catch (err) { out.className = "form-status error"; out.textContent = err.message; }
  }));
  const subForm = $("sub-form");
  subForm.addEventListener("submit", withBusy(subForm.querySelector("button"), async () => {
    try {
      await api("/api/subscribers", { phone: $("sub-phone").value, zone: $("sub-zone").value, language: $("sub-lang").value });
      $("sms-status").className = "form-status success";
      $("sms-status").textContent = `Signed up for alerts in ${zoneName($("sub-zone").value)}.`;
      $("sub-phone").value = "";
      poll();
    } catch (err) { $("sms-status").className = "form-status error"; $("sms-status").textContent = err.message; }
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
  $("alert-texts").replaceChildren(el("p", { className: "muted", text: "Draft an alert to see it in English and the city's languages." }));
}

// ------------------------------------------------------------------ boot
document.addEventListener("DOMContentLoaded", () => {
  document.body.append(el("div", { id: "sr-alerts", className: "visually-hidden", role: "alert" }));
  initPanels();
  initViews();
  initTour();
  initChat();
  initLanguage();
  initMap();
  loadCityPicks();
  initVoice();
  bindForms();
  document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
  poll();
});
