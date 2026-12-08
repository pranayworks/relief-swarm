// ReliefSwarm driver app: real GPS from the phone + the current delivery job.
"use strict";

const SEND_EVERY_MS = 10000; // throttle GPS uploads to save battery and data
const TASK_POLL_MS = 5000;
const $ = (id) => document.getElementById(id);
let watchId = null;
let lastSent = 0;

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

function status(message, kind = "") {
  $("gps-status").textContent = message;
  $("gps-status").className = `form-status ${kind}`;
}

async function call(path, body) {
  const headers = { "Content-Type": "application/json" };
  const code = $("code").value.trim();
  if (code) headers["X-Access-Code"] = code;
  const response = await fetch(path, body === undefined ? { headers } : { method: "POST", headers, body: JSON.stringify(body) });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : `Request failed (${response.status})`);
  return data;
}

const vehicleId = () => $("vehicle").value;

async function loadVehicles() {
  const state = await call("/api/state");
  $("vehicle").replaceChildren(...state.vehicles.map((v) => el("option", { value: v.id, text: `${v.id} (${v.kind}, ${v.capacity} units)` })));
  const remembered = new URLSearchParams(window.location.search).get("vehicle");
  if (remembered && state.vehicles.some((v) => v.id === remembered)) $("vehicle").value = remembered;
  refreshTask();
  refreshMessages();
}

let renderedKey = "";
const COMPASS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];
const nav = { bearing: null, deviceHeading: null, compass: false };

function bearingTo([lat1, lon1], [lat2, lon2]) {
  const dx = (lon2 - lon1) * Math.cos((lat1 * Math.PI) / 180);
  return ((Math.atan2(dx, lat2 - lat1) * 180) / Math.PI + 360) % 360;
}

function kmBetween([lat1, lon1], [lat2, lon2]) {
  return Math.hypot((lon2 - lon1) * Math.cos((lat1 * Math.PI) / 180) * 111.32, (lat2 - lat1) * 110.57);
}

function pointArrow() {
  if (nav.bearing === null) return;
  const relative = nav.compass && nav.deviceHeading !== null ? nav.bearing - nav.deviceHeading : nav.bearing;
  $("nav-arrow").style.transform = `rotate(${relative - 90}deg)`;
}

function renderNav(task) {
  const card = $("nav-card");
  const target = task.next_stop || task.destination;
  if (!task.job || !target || task.phase === "idle") { card.hidden = true; return; }
  card.hidden = false;
  const here = task.position;
  nav.bearing = bearingTo(here, [target.lat, target.lon]);
  pointArrow();
  const dist = kmBetween(here, [target.lat, target.lon]);
  const dir = COMPASS[Math.round(nav.bearing / 45) % 8];
  $("nav-head").textContent = task.cut_off ? "Hold position: no safe road" : `Head ${dir} to ${target.name}`;
  const finalStop = task.destination && task.destination.name !== target.name ? ` · then on to ${task.destination.name}` : "";
  $("nav-sub").textContent = `${dist.toFixed(1)} km straight line${finalStop}`;
  $("nav-eta").textContent = task.eta_min !== null && task.eta_min !== undefined
    ? `ETA ${task.eta_min} min · ${task.km_remaining} km by safe road` : "";
  const dest = task.destination;
  $("nav-google").href = `https://www.google.com/maps/dir/?api=1&destination=${dest.lat},${dest.lon}&travelmode=driving`;
  const hazards = $("nav-hazards");
  hazards.hidden = !task.route_hazards.length;
  hazards.textContent = task.route_hazards.length
    ? `⚠️ On your route: ${task.route_hazards.map((h) => `${h.name} (${h.level})`).join(", ")}. Drive carefully.` : "";
  const w = task.weather_here;
  $("nav-weather").textContent = w ? `Weather here: ${w.temp_c ?? "–"}°C, rain ${w.rain_mm ?? 0} mm/h, wind ${w.wind_kmh ?? "–"} km/h` : "";
  $("nav-stats").textContent = `Your shift: ${task.stats.deliveries} deliveries · ${task.stats.km} km`;
}

function renderDuty(available) {
  const button = $("btn-duty");
  button.setAttribute("aria-pressed", String(available));
  button.textContent = available ? "🟢 On duty" : "⏸️ Off duty";
  button.className = `btn ${available ? "duty-on" : "duty-off"}`;
}

async function toggleDuty() {
  const goingOff = $("btn-duty").getAttribute("aria-pressed") === "true";
  if (goingOff && !window.confirm("Go off duty? Any current job will be handed to another team.")) return;
  try {
    const res = await call(`/api/vehicles/${encodeURIComponent(vehicleId())}/availability`, { available: !goingOff });
    renderDuty(res.available);
    status(res.available ? "You're on duty: new jobs will come to you." : "You're off duty. Tap again when you're back.", "success");
    renderedKey = "";
    refreshTask();
    refreshMessages();
  } catch (err) { status(err.message, "error"); }
}

function toggleCompass() {
  const button = $("btn-compass");
  nav.compass = !nav.compass;
  button.setAttribute("aria-pressed", String(nav.compass));
  if (nav.compass) {
    const start = () => window.addEventListener("deviceorientationabsolute" in window ? "deviceorientationabsolute" : "deviceorientation", (e) => {
      const heading = e.webkitCompassHeading ?? (e.alpha !== null ? 360 - e.alpha : null);
      if (heading !== null) { nav.deviceHeading = heading; pointArrow(); }
    });
    if (typeof DeviceOrientationEvent !== "undefined" && typeof DeviceOrientationEvent.requestPermission === "function") {
      DeviceOrientationEvent.requestPermission().then((r) => { if (r === "granted") start(); }).catch(() => {});
    } else { start(); }
    status("Compass mode: the arrow turns with your phone. Point the top of the phone ahead.", "success");
  } else {
    nav.deviceHeading = null;
    pointArrow();
  }
}

async function refreshTask() {
  if (!vehicleId()) return;
  try {
    const task = await call(`/api/vehicles/${encodeURIComponent(vehicleId())}`);
    renderNav(task);
    renderDuty(task.available);
    checkFatigue(task.stats);
    const key = task.job ? `${task.job.order}|${task.phase}|${JSON.stringify(task.job.items)}` : `idle|${task.id}`;
    const route = task.cut_off
      ? "No safe road right now (flooding ahead). Hold position; you will be rerouted automatically."
      : [task.zone, ...task.directions].join(" → ");
    if (key === renderedKey) { // keep what the driver is typing; refresh live fields only
      const live = $("live-route");
      if (live) live.textContent = route;
      const here = $("live-zone");
      if (here) here.textContent = `${task.zone}${task.tracked ? " (live GPS)" : ""}`;
      return;
    }
    renderedKey = key;
    const box = $("job");
    $("btn-arrive").hidden = true; // pickup is confirmed through the loading checklist
    if (!task.job) {
      box.replaceChildren(el("p", { text: `${task.id} is idle at ${task.zone}. Stand by: the swarm will assign you automatically.` }));
      return;
    }
    const pickup = task.phase === "to_pickup";
    $("btn-arrive").textContent = "Confirm pickup";
    const items = Object.entries(task.job.items).map(([k, q]) => `${q} ${k}`).join(", ");
    const parts = [
      el("p", { className: "job-step", text: pickup ? `Go to ${task.job.pickup} to collect supplies` : `Deliver to ${task.job.dropoff}` }),
      el("dl", { className: "job-list" }, [
        el("dt", { text: "Order" }), el("dd", { text: `${task.job.order} (${task.job.priority})` }),
        el("dt", { text: "Cargo" }), el("dd", { text: items }),
        el("dt", { text: "You are at" }), el("dd", { id: "live-zone", text: `${task.zone}${task.tracked ? " (live GPS)" : ""}` }),
        el("dt", { text: "Safe route" }), el("dd", { id: "live-route", text: route }),
      ]),
      el("p", { className: "muted small", text: `Why you: ${task.job.reason}` }),
    ];
    parts.push(pickup ? pickupChecklist() : deliveryForm(task.job.items));
    box.replaceChildren(...parts);
  } catch (err) {
    $("job").replaceChildren(el("p", { className: "muted", text: err.message }));
  }
}

// Shrink a camera photo in the browser so it uploads fast on weak networks.
function shrinkImage(file, maxSide = 1024) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => {
      const scale = Math.min(1, maxSide / Math.max(img.width, img.height));
      const canvas = document.createElement("canvas");
      canvas.width = Math.round(img.width * scale);
      canvas.height = Math.round(img.height * scale);
      canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
      URL.revokeObjectURL(img.src);
      resolve(canvas.toDataURL("image/jpeg", 0.7));
    };
    img.onerror = () => reject(new Error("Couldn't read that photo"));
    img.src = URL.createObjectURL(file);
  });
}

function signaturePad() {
  const canvas = el("canvas", { className: "sig-pad", width: "600", height: "200", "aria-label": "Recipient signature: draw with your finger" });
  const ctx = canvas.getContext("2d");
  ctx.lineWidth = 3; ctx.lineCap = "round"; ctx.strokeStyle = "#111";
  ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, canvas.width, canvas.height);
  let drawing = false, signed = false;
  const point = (e) => {
    const r = canvas.getBoundingClientRect();
    return [((e.clientX - r.left) / r.width) * canvas.width, ((e.clientY - r.top) / r.height) * canvas.height];
  };
  canvas.addEventListener("pointerdown", (e) => { drawing = true; signed = true; canvas.setPointerCapture(e.pointerId); ctx.beginPath(); ctx.moveTo(...point(e)); });
  canvas.addEventListener("pointermove", (e) => { if (drawing) { ctx.lineTo(...point(e)); ctx.stroke(); } });
  canvas.addEventListener("pointerup", () => { drawing = false; });
  const clear = el("button", { type: "button", className: "btn btn-small", text: "Clear" });
  clear.addEventListener("click", () => { ctx.fillRect(0, 0, canvas.width, canvas.height); signed = false; });
  return { node: el("div", { className: "sig-wrap" }, [canvas, clear]), value: () => (signed ? canvas.toDataURL("image/png") : null) };
}

function pickupChecklist() {
  const checks = ["All items counted against the job", "Load secured and covered from rain", "Fuel enough for the trip", "First-aid kit and life jackets on board"];
  const boxes = checks.map((text, i) => el("label", { className: "consent" }, [el("input", { type: "checkbox", id: `chk-${i}` }), document.createTextNode(text)]));
  const button = el("button", { type: "button", className: "btn btn-primary wide", text: "✅ Confirm pickup", disabled: "" });
  const update = () => { if (boxes.every((b) => b.querySelector("input").checked)) button.removeAttribute("disabled"); else button.setAttribute("disabled", ""); };
  boxes.forEach((b) => b.querySelector("input").addEventListener("change", update));
  button.addEventListener("click", confirmArrival);
  return el("div", { className: "deliver-form" }, [el("h3", { className: "wide", text: "3. Loading checklist" }), ...boxes.map((b) => el("div", { className: "wide" }, [b])), button]);
}

function deliveryForm(items) {
  const fields = Object.entries(items).map(([item, qty]) => el("div", { className: "field" }, [
    el("label", { for: `d-${item}`, text: `${item} handed over` }),
    el("input", { id: `d-${item}`, type: "number", min: "0", max: String(qty), value: String(qty), inputmode: "numeric", "data-item": item }),
  ]));
  const photoInput = el("input", { id: "d-photo", type: "file", accept: "image/*", capture: "environment" });
  const preview = el("img", { className: "photo-preview", alt: "Delivery photo preview", hidden: "" });
  let photoData = null;
  photoInput.addEventListener("change", async () => {
    const file = photoInput.files[0];
    if (!file) return;
    try { photoData = await shrinkImage(file); preview.src = photoData; preview.hidden = false; } catch (err) { status(err.message, "error"); }
  });
  const sig = signaturePad();
  const form = el("form", { className: "deliver-form", novalidate: "" }, [
    el("h3", { className: "wide", text: "3. Submit delivery report" }),
    ...fields,
    el("div", { className: "field" }, [
      el("label", { for: "d-code", text: "Shelter code (ask the shelter lead)" }),
      el("input", { id: "d-code", type: "text", inputmode: "numeric", maxlength: "4", pattern: "\\d{4}", placeholder: "4 digits" }),
    ]),
    el("div", { className: "field wide" }, [el("label", { for: "d-photo", text: "📷 Photo of the hand-over" }), photoInput, preview]),
    el("div", { className: "field wide" }, [el("span", { className: "label-like", text: "✍️ Recipient signature" }), sig.node]),
    el("div", { className: "field wide" }, [
      el("label", { for: "d-note", text: "Note (people served, problems, anything short)" }),
      el("input", { id: "d-note", type: "text", maxlength: "280" }),
    ]),
    el("button", { type: "submit", className: "btn btn-primary wide", text: "Submit delivery" }),
  ]);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const delivered = {};
    form.querySelectorAll("input[data-item]").forEach((input) => {
      delivered[input.dataset.item] = Math.max(0, Math.min(Number(input.max), Number.parseInt(input.value, 10) || 0));
    });
    const code = $("d-code").value.trim();
    if (code && !/^\d{4}$/.test(code)) { status("The shelter code is 4 digits.", "error"); return; }
    const button = form.querySelector("button[type=submit]");
    button.disabled = true;
    try {
      await call(`/api/vehicles/${encodeURIComponent(vehicleId())}/arrive`, {
        items: delivered, note: $("d-note").value.trim(),
        ...(code ? { code } : {}), ...(photoData ? { photo: photoData } : {}), ...(sig.value() ? { signature: sig.value() } : {}),
      });
      status("Delivery submitted with proof. Thank you! Any shortfall will be re-sent automatically.", "success");
      renderedKey = "";
      refreshTask();
    } catch (err) { status(err.message, "error"); } finally { button.disabled = false; }
  });
  return form;
}

// ------------------------------------------------------------------ wellbeing: fatigue reminder
const shiftStart = Date.now();
let fatigueDismissed = 0;
function checkFatigue(stats) {
  const hours = (Date.now() - shiftStart) / 3.6e6;
  const tired = stats.km >= 80 || stats.deliveries >= 6 || hours >= 4;
  const banner = $("fatigue");
  if (!tired || Date.now() - fatigueDismissed < 30 * 60 * 1000) { banner.hidden = true; return; }
  banner.hidden = false;
  $("fatigue-text").textContent = `You've driven ${stats.km} km and made ${stats.deliveries} deliveries${hours >= 1 ? ` in ${hours.toFixed(1)} h` : ""}. Take a 15-minute break, drink water, and tell control you're on break.`;
}

// ------------------------------------------------------------------ offline queue
const QUEUE_KEY = "reliefswarm.driver.outbox";
function queued() { try { return JSON.parse(localStorage.getItem(QUEUE_KEY) || "[]"); } catch { return []; } }
function saveQueue(items) { try { localStorage.setItem(QUEUE_KEY, JSON.stringify(items)); } catch { /* storage full or blocked */ } }
async function flushQueue() {
  const items = queued();
  if (!items.length || !navigator.onLine) return;
  const left = [];
  for (const item of items) {
    try { await call(`/api/vehicles/${encodeURIComponent(item.vehicle)}/messages`, item.body); } catch { left.push(item); }
  }
  saveQueue(left);
  if (left.length < items.length) status(`Sent ${items.length - left.length} message(s) saved while offline.`, "success");
  $("offline-count").textContent = left.length ? `${left.length} message(s) waiting for signal` : "";
}

async function sendFix(position) {
  const now = Date.now();
  if (now - lastSent < SEND_EVERY_MS) return;
  lastSent = now;
  const { latitude, longitude, accuracy } = position.coords;
  try {
    const res = await call(`/api/vehicles/${encodeURIComponent(vehicleId())}/location`, {
      lat: latitude, lon: longitude, accuracy_m: Math.min(accuracy || 0, 100000),
    });
    status(`Sharing live GPS: near ${res.zone_name} (±${Math.round(accuracy)} m).`, "success");
    refreshTask();
  } catch (err) {
    status(err.message, "error");
  }
}

function toggleSharing(event) {
  event.preventDefault();
  const button = $("btn-share");
  if (watchId !== null) {
    navigator.geolocation.clearWatch(watchId);
    watchId = null;
    button.textContent = "Start sharing GPS";
    button.setAttribute("aria-pressed", "false");
    status("Location sharing stopped.");
    return;
  }
  if (!("geolocation" in navigator)) { status("This browser cannot share location.", "error"); return; }
  status("Waiting for GPS permission…");
  lastSent = 0;
  watchId = navigator.geolocation.watchPosition(sendFix, (err) => status(`GPS error: ${err.message}`, "error"), {
    enableHighAccuracy: true, maximumAge: 5000, timeout: 20000,
  });
  button.textContent = "Stop sharing GPS";
  button.setAttribute("aria-pressed", "true");
}

async function confirmArrival() {
  try {
    const res = await call(`/api/vehicles/${encodeURIComponent(vehicleId())}/arrive`, {});
    status(res.confirmed ? "Pickup confirmed. Now deliver: see your route below." : "No active job to confirm.", res.confirmed ? "success" : "");
    renderedKey = "";
    refreshTask();
  } catch (err) { status(err.message, "error"); }
}

// ------------------------------------------------------------------ messages with control
let lastMessageId = null;

async function refreshMessages() {
  if (!vehicleId()) return;
  try {
    const messages = await call(`/api/vehicles/${encodeURIComponent(vehicleId())}/messages`);
    const newest = messages.at(-1)?.id;
    if (newest === lastMessageId) return;
    const since = messages.findIndex((m) => m.id === lastMessageId);
    const incoming = lastMessageId && messages.slice(since + 1).some((m) => m.from === "Control");
    lastMessageId = newest;
    const feed = $("driver-feed");
    feed.replaceChildren(...messages.map((m) => {
      const mine = m.from !== "Control";
      const time = new Date(m.at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
      const parts = [
        el("div", { className: "meta" }, [
          el("span", { className: "who", text: mine ? "You" : m.to === "all" ? "📢 Control → all" : "🎧 Control" }),
          el("span", { text: time }),
        ]),
        el("span", { text: m.text }),
      ];
      if (m.translation) parts.push(el("span", { className: "tr", text: `🌐 ${m.translation}` }));
      return el("li", { className: `msg kind-${m.kind}${mine ? " from-control" : ""}` }, parts);
    }));
    feed.scrollTop = feed.scrollHeight;
    if (incoming) navigator.vibrate?.([200, 100, 200]);
    refreshTask(); // keep the job card and navigation in step with the conversation
  } catch { /* retry on next poll */ }
}

async function sendDriverMessage(body) {
  if (!navigator.onLine) {
    saveQueue([...queued(), { vehicle: vehicleId(), body }]);
    $("offline-count").textContent = `${queued().length} message(s) waiting for signal`;
    status("No signal: message saved and will send automatically when you're back online.", "");
    return;
  }
  try {
    await call(`/api/vehicles/${encodeURIComponent(vehicleId())}/messages`, body);
    status(body.quick === "breakdown" ? "Breakdown reported: your job was handed over. Stay safe." :
      body.quick === "need_help" ? "Help request sent: control has been alerted." :
      body.quick === "road_blocked" ? "Road reported blocked: everyone is being rerouted." : "Message sent.", "success");
    refreshMessages();
    refreshTask();
  } catch (err) { status(err.message, "error"); }
}

function initDriverVoice() {
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!Recognition) return;
  const button = $("driver-voice");
  button.hidden = false;
  button.addEventListener("click", () => {
    const rec = new Recognition();
    rec.lang = navigator.language || "en-IN";
    rec.onresult = (e) => { $("driver-text").value = e.results[0][0].transcript; };
    rec.start();
  });
}

document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("#quick .chip-btn").forEach((chip) => chip.addEventListener("click", () => {
    const quick = chip.dataset.quick;
    if (quick === "need_help" && !window.confirm("Send a HELP alert to the control room?")) return;
    if (quick === "breakdown" && !window.confirm("Report a breakdown? Your job will be handed to another team.")) return;
    sendDriverMessage({ quick, text: $("driver-text").value.trim() });
    $("driver-text").value = "";
  }));
  $("driver-msg").addEventListener("submit", (e) => {
    e.preventDefault();
    const text = $("driver-text").value.trim();
    if (!text) return;
    sendDriverMessage({ text });
    $("driver-text").value = "";
  });
  initDriverVoice();
  window.addEventListener("online", flushQueue);
  setInterval(flushQueue, 15000);
  flushQueue();
  $("fatigue-ok").addEventListener("click", () => {
    fatigueDismissed = Date.now();
    $("fatigue").hidden = true;
    sendDriverMessage({ text: "Taking a 15-minute break ☕" });
  });
  setInterval(() => { if (!document.hidden) refreshMessages(); }, 3000);
  $("setup-form").addEventListener("submit", toggleSharing);
  $("btn-duty").addEventListener("click", toggleDuty);
  $("btn-compass").addEventListener("click", toggleCompass);
  $("btn-arrive").addEventListener("click", confirmArrival);
  $("vehicle").addEventListener("change", () => { renderedKey = ""; lastMessageId = null; refreshTask(); refreshMessages(); });
  loadVehicles().catch((err) => status(err.message, "error"));
  setInterval(() => { if (!document.hidden) refreshTask(); }, TASK_POLL_MS);
});
