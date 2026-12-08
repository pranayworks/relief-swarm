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
}

async function refreshTask() {
  if (!vehicleId()) return;
  try {
    const task = await call(`/api/vehicles/${encodeURIComponent(vehicleId())}`);
    const box = $("job");
    if (!task.job) {
      box.replaceChildren(el("p", { text: `${task.id} is idle at ${task.zone}. Stand by: the swarm will assign you automatically.` }));
      return;
    }
    const step = task.phase === "to_pickup" ? `Go to ${task.job.pickup} to collect supplies` : `Deliver to ${task.job.dropoff}`;
    const items = Object.entries(task.job.items).map(([k, q]) => `${q} ${k}`).join(", ");
    box.replaceChildren(
      el("p", { className: "job-step", text: step }),
      el("dl", { className: "job-list" }, [
        el("dt", { text: "Order" }), el("dd", { text: `${task.job.order} (${task.job.priority})` }),
        el("dt", { text: "Cargo" }), el("dd", { text: items }),
        el("dt", { text: "You are at" }), el("dd", { text: `${task.zone}${task.tracked ? " (live GPS)" : ""}` }),
        el("dt", { text: "Safe route" }), el("dd", {
          text: task.cut_off
            ? "No safe road right now (flooding ahead). Hold position; you will be rerouted automatically."
            : [task.zone, ...task.directions].join(" → "),
        }),
      ]),
      el("p", { className: "muted small", text: `Why you: ${task.job.reason}` }),
    );
  } catch (err) {
    $("job").replaceChildren(el("p", { className: "muted", text: err.message }));
  }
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
    status(res.confirmed ? "Arrival confirmed. Check your next step below." : "No active job to confirm.", res.confirmed ? "success" : "");
    refreshTask();
  } catch (err) { status(err.message, "error"); }
}

document.addEventListener("DOMContentLoaded", () => {
  $("setup-form").addEventListener("submit", toggleSharing);
  $("btn-arrive").addEventListener("click", confirmArrival);
  $("vehicle").addEventListener("change", refreshTask);
  loadVehicles().catch((err) => status(err.message, "error"));
  setInterval(() => { if (!document.hidden) refreshTask(); }, TASK_POLL_MS);
});
