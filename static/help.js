// Citizen help page: SOS (GPS + photo), I'm safe, nearest shelters, SMS alerts.
"use strict";

const $ = (id) => document.getElementById(id);
const here = { lat: null, lon: null };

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

async function post(path, body) {
  const response = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join("; ") : data.detail || "Something went wrong");
  return data;
}

function say(text, kind = "") { $("msg").textContent = text; $("msg").className = `form-status ${kind}`; $("msg").scrollIntoView({ block: "nearest" }); }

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

function locate(label) {
  return new Promise((resolve) => {
    if (!("geolocation" in navigator)) { say("This phone can't share location: choose your area instead.", "error"); resolve(false); return; }
    say("Getting your location…");
    navigator.geolocation.getCurrentPosition((pos) => {
      here.lat = pos.coords.latitude; here.lon = pos.coords.longitude;
      if (label) $(label).textContent = `Location found (±${Math.round(pos.coords.accuracy)} m). Area chosen automatically.`;
      say("Location found.", "success");
      resolve(true);
    }, () => { say("Location not available: choose your area instead.", "error"); resolve(false); }, { enableHighAccuracy: true, timeout: 15000 });
  });
}

function showTab(name) {
  for (const tab of ["sos", "safe", "shelter", "sms"]) {
    $(`tab-${tab}`).setAttribute("aria-selected", String(tab === name));
    $(`pane-${tab}`).hidden = tab !== name;
  }
  if (name === "shelter") loadShelters();
}

async function loadShelters() {
  const params = here.lat !== null ? `?lat=${here.lat}&lon=${here.lon}` : "";
  try {
    const rows = await (await fetch(`/api/shelters${params}`)).json();
    $("shelter-list").replaceChildren(...rows.map((r) => el("li", { className: r.status.startsWith("flooded") ? "closed" : "" }, [
      el("strong", { text: r.name }),
      el("span", { text: ` · ${r.status}${r.km !== null ? ` · ${r.km} km` : ""}` }),
      ...(r.status.startsWith("flooded") ? [] : [el("a", { className: "btn", href: r.directions, target: "_blank", rel: "noopener", text: "Directions" })]),
    ])));
  } catch { say("Couldn't load shelters.", "error"); }
}

document.addEventListener("DOMContentLoaded", async () => {
  try {
    const state = await (await fetch("/api/state")).json();
    $("city").textContent = state.city.name;
    const zones = [...state.zones].sort((a, b) => a.name.localeCompare(b.name));
    for (const id of ["sos-zone", "safe-zone", "zone"]) $(id).replaceChildren(...zones.map((z) => el("option", { value: z.id, text: z.name })));
    $("lang").replaceChildren(...["English", ...state.city.languages].map((l) => el("option", { value: l, text: l })));
  } catch { say("Couldn't load areas. Check your connection.", "error"); }

  for (const tab of ["sos", "safe", "shelter", "sms"]) $(`tab-${tab}`).addEventListener("click", () => showTab(tab));
  if (location.pathname === "/alerts") showTab("sms");

  $("sos-gps").addEventListener("click", () => locate("sos-where"));
  $("safe-gps").addEventListener("click", () => locate(null));
  $("shelter-gps").addEventListener("click", async () => { if (await locate(null)) loadShelters(); });

  $("sos").addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = event.target.querySelector("button[type=submit]");
    button.disabled = true;
    try {
      const file = $("sos-photo").files[0];
      const body = {
        people: Number.parseInt($("sos-people").value, 10) || 1,
        message: $("sos-text").value.trim(),
        needs: [...document.querySelectorAll('input[name="need"]:checked')].map((box) => box.value),
        ...(here.lat !== null ? { lat: here.lat, lon: here.lon } : { zone: $("sos-zone").value }),
        ...(file ? { photo: await shrinkImage(file) } : {}),
      };
      const res = await post("/api/sos", body);
      say(res.duplicate ? `An SOS for ${res.zone} is already with the control room. Help is being arranged.` :
        `SOS sent for ${res.zone}. The control room has been alerted. Stay where it's safe and keep your phone on.`, "success");
    } catch (err) { say(err.message, "error"); } finally { button.disabled = false; }
  });

  $("safe").addEventListener("submit", async (event) => {
    event.preventDefault();
    try {
      const people = Number.parseInt($("safe-people").value, 10) || 1;
      const res = await post("/api/safe", here.lat !== null ? { lat: here.lat, lon: here.lon, people } : { zone: $("safe-zone").value, people });
      say(`Thank you. ${people} people marked safe in ${res.zone}.`, "success");
    } catch (err) { say(err.message, "error"); }
  });

  $("signup").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!$("consent").checked) { say("Please tick the box to agree to receive alerts.", "error"); return; }
    try {
      await post("/api/subscribers", { phone: $("phone").value, zone: $("zone").value, language: $("lang").value });
      say(`Done! You'll get flood alerts for ${$("zone").selectedOptions[0].textContent}.`, "success");
      $("signup").reset();
    } catch (err) { say(err.message, "error"); }
  });

  $("stop").addEventListener("submit", async (event) => {
    event.preventDefault();
    try {
      const res = await post("/api/subscribers/remove", { phone: $("stop-phone").value });
      say(res.removed ? "You've been unsubscribed." : "That number wasn't signed up.", res.removed ? "success" : "");
    } catch (err) { say(err.message, "error"); }
  });
});
