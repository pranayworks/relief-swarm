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
  for (const tab of ["sos", "safe", "shelter", "sms", "missing", "chat", "volunteer"]) {
    $(`tab-${tab}`).setAttribute("aria-selected", String(tab === name));
    $(`pane-${tab}`).hidden = tab !== name;
  }
  if (name === "shelter") loadShelters();
  if (name === "missing") loadMissing();
  if (name === "chat") refreshChat();
}

// ---- chat with the control room (the token stays on this phone) ----
const CHAT_KEY = "reliefswarm.chat";
let chatSeen = null;

async function chatFetch(path, body) {
  const mine = load(CHAT_KEY, null);
  const options = { headers: { "X-Chat-Token": mine?.token || "" } };
  if (body) { options.method = "POST"; options.headers["Content-Type"] = "application/json"; options.body = JSON.stringify(body); }
  const response = await fetch(path, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Couldn't reach the control room.");
  return data;
}

function drawChat(thread) {
  $("chat-start").hidden = true;
  $("chat-room").hidden = false;
  $("chat-room-title").textContent = `${thread.name} · ${thread.area}`;
  const log = $("chat-log");
  log.replaceChildren(...thread.messages.map((m) => el("li", { className: `bubble ${m.from === "citizen" ? "mine" : "theirs"}` }, [
    el("span", { text: m.from === "control" ? `${t("Control room")}: ${m.text}` : m.text }),
    el("time", { className: "muted", dateTime: m.at, text: new Date(m.at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) }),
  ])));
  log.scrollTop = log.scrollHeight;
  const replies = thread.messages.filter((m) => m.from === "control").length;
  if (chatSeen !== null && replies > chatSeen) { say(t("New reply from the control room."), "success"); navigator.vibrate?.(200); }
  chatSeen = replies;
}

async function refreshChat() {
  const mine = load(CHAT_KEY, null);
  if (!mine || !navigator.onLine) return;
  try { drawChat(await chatFetch(`/api/chats/${encodeURIComponent(mine.id)}`)); }
  catch { /* keep the last view; retry on the next tick */ }
}

async function loadMissing() {
  const q = $("missing-q").value.trim();
  try {
    const rows = await (await fetch(`/api/missing?q=${encodeURIComponent(q)}`)).json();
    $("missing-list").replaceChildren(...(rows.length ? rows.map((p) => el("li", { className: p.status === "found" ? "found" : "" }, [
      el("div", {}, [
        el("strong", { text: `${p.name}${p.age !== null ? `, ${p.age}` : ""}` }),
        el("div", { className: "hint", text: `${t("Last seen area")}: ${p.area}${p.description ? ` · ${p.description}` : ""}` }),
      ]),
      el("span", { className: `pill ${p.status === "found" ? "s-delivered" : "p-critical"}`,
        text: p.status === "found" ? `${t("Found")}${p.found_at ? ` · ${p.found_at}` : ""}` : t("Missing") }),
    ])) : [el("li", { text: t(q ? "No one found with that name." : "No missing-person reports yet.") })]));
  } catch { say(t("Couldn't load areas. Check your connection."), "error"); }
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

// ---- Offline SOS: save on the phone, retry automatically, or send as a text message ----
const QUEUE_KEY = "reliefswarm.sosQueue";
const SMS_WORDS = { drinking_water: "water", food: "food", medicine: "medicine", insulin: "insulin", baby_food: "baby",
  sanitary: "pads", blankets: "blankets", elderly: "elderly", pregnant: "pregnant", injured: "injured", pets: "pets", power: "charging" };

function store(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* storage full or blocked */ } }
function load(key, fallback) { try { return JSON.parse(localStorage.getItem(key)) ?? fallback; } catch { return fallback; } }

function smsText(body) {
  const select = $("sos-zone");
  const area = select.selectedOptions[0]?.textContent || "";
  const where = body.lat !== undefined ? `${area} GPS ${body.lat.toFixed(4)},${body.lon.toFixed(4)}` : area;
  return ["SOS", where, body.people, ...(body.needs || []).map((n) => SMS_WORDS[n] || n), body.message].filter(Boolean).join(" ").slice(0, 300);
}

function goOffline(body) {
  const { photo, ...rest } = body;  // photos are too big to keep or text
  const queue = load(QUEUE_KEY, []);
  queue.push({ ...rest, saved: Date.now() });
  store(QUEUE_KEY, queue.slice(-5));
  const info = load("reliefswarm.smsInfo", {});
  const link = $("sms-link");
  if (info.number) {
    link.href = `sms:${info.number}?body=${encodeURIComponent(smsText(body))}`;
    link.hidden = false;
  }
  $("offline-box").hidden = false;
  say(info.number ? "No internet: SOS saved. Tap 'Send now by text message' to send it by SMS."
    : "No internet: SOS saved and will send automatically. If you can, call 112.", "error");
  showNetwork();
}

async function flushQueue() {
  const queue = load(QUEUE_KEY, []);
  if (!queue.length || !navigator.onLine) return;
  const left = [];
  for (const item of queue) {
    const { saved, ...body } = item;
    try { await post("/api/sos", body); } catch (err) { if (err instanceof TypeError) left.push(item); }
  }
  store(QUEUE_KEY, left);
  if (left.length < queue.length) {
    $("offline-box").hidden = true;
    say(`Signal back: ${queue.length - left.length} saved SOS sent to the control room.`, "success");
  }
  showNetwork();
}

function showNetwork() {
  const waiting = load(QUEUE_KEY, []).length;
  $("net-status").textContent = navigator.onLine
    ? (waiting ? `Online · sending ${waiting} saved SOS…` : "Online")
    : `Offline${waiting ? ` · ${waiting} SOS saved, will send when signal returns` : " · you can still fill in an SOS"}`;
  $("net-status").className = `net-status ${navigator.onLine ? "on" : "off"}`;
}

document.addEventListener("DOMContentLoaded", async () => {
  let lang = "en";
  try { lang = localStorage.getItem("reliefswarm.lang") || (navigator.language || "en").slice(0, 2); } catch { /* private mode */ }
  $("ui-lang").value = ["en", "te", "hi", "ur"].includes(lang) ? lang : "en";
  applyLanguage($("ui-lang").value);
  $("ui-lang").addEventListener("change", () => applyLanguage($("ui-lang").value));
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
  window.addEventListener("online", flushQueue);
  window.addEventListener("offline", showNetwork);
  setInterval(flushQueue, 30000);
  showNetwork();
  fetch("/api/sms/info").then((r) => r.json()).then((info) => store("reliefswarm.smsInfo", info)).catch(() => {});
  try {
    const cached = load("reliefswarm.helpState", null);
    let state;
    try {
      state = await (await fetch("/api/state")).json();
      store("reliefswarm.helpState", { city: { name: state.city.name, languages: state.city.languages },
        zones: state.zones.map((z) => ({ id: z.id, name: z.name })) });
    } catch (err) { if (!cached) throw err; state = cached; }
    $("city").textContent = state.city.name;
    const zones = [...state.zones].sort((a, b) => a.name.localeCompare(b.name));
    for (const id of ["sos-zone", "safe-zone", "zone", "mp-zone", "vol-zone", "chat-zone"]) $(id).replaceChildren(...zones.map((z) => el("option", { value: z.id, text: z.name })));
    $("lang").replaceChildren(...["English", ...state.city.languages].map((l) => el("option", { value: l, text: l })));
    flushQueue();
  } catch { say("Couldn't load areas. Check your connection.", "error"); }

  for (const tab of ["sos", "safe", "shelter", "sms", "missing", "chat", "volunteer"]) $(`tab-${tab}`).addEventListener("click", () => showTab(tab));
  if (location.pathname === "/alerts") showTab("sms");

  $("sos-gps").addEventListener("click", () => locate("sos-where"));
  $("safe-gps").addEventListener("click", () => locate(null));
  $("shelter-gps").addEventListener("click", async () => { if (await locate(null)) loadShelters(); });

  $("chat-start").addEventListener("submit", async (event) => {
    event.preventDefault();
    const name = $("chat-name").value.trim(), text = $("chat-first").value.trim();
    if (!name || !text) { say(t("Please write your name and a message."), "error"); return; }
    try {
      const res = await chatFetch("/api/chats", { name, zone: $("chat-zone").value, text });
      store(CHAT_KEY, { id: res.id, token: res.token });
      drawChat(res);
      say(t("Chat started. The control room will reply here."), "success");
    } catch (err) { say(err.message, "error"); }
  });
  $("chat-reply").addEventListener("submit", async (event) => {
    event.preventDefault();
    const mine = load(CHAT_KEY, null), text = $("chat-text").value.trim();
    if (!mine || !text) return;
    try { drawChat(await chatFetch(`/api/chats/${encodeURIComponent(mine.id)}/messages`, { text })); $("chat-text").value = ""; }
    catch (err) { say(err.message, "error"); }
  });
  setInterval(refreshChat, 6000);
  refreshChat();

  $("missing-search").addEventListener("submit", (event) => { event.preventDefault(); loadMissing(); });
  $("missing-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const name = $("mp-name").value.trim();
    if (!name) { say(t("Please enter the person's name."), "error"); return; }
    try {
      const age = Number.parseInt($("mp-age").value, 10);
      const res = await post("/api/missing", { name, zone: $("mp-zone").value, description: $("mp-desc").value.trim(),
        contact: $("mp-contact").value.trim(), ...(Number.isNaN(age) ? {} : { age }) });
      say(`${t("Reported")}: ${res.name} (${res.id}). ${t("All rescue teams have been told to look out.")}`, "success");
      event.target.reset();
      loadMissing();
    } catch (err) { say(err.message, "error"); }
  });
  $("volunteer-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const skills = [...document.querySelectorAll('input[name="skill"]:checked')].map((box) => box.value);
    if (!skills.length) { say(t("Tick at least one way you can help."), "error"); return; }
    try {
      const res = await post("/api/volunteers", { name: $("vol-name").value.trim(), phone: $("vol-phone").value.trim(),
        zone: $("vol-zone").value, skills, note: $("vol-note").value.trim() });
      say(`${t("Thank you! You're registered as a volunteer in")} ${res.area}. ${t("The control room may call you.")}`, "success");
      event.target.reset();
    } catch (err) { say(err.message, "error"); }
  });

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
      if (!navigator.onLine) { goOffline(body); return; }
      let res;
      try { res = await post("/api/sos", body); } catch (err) {
        if (err instanceof TypeError) { goOffline(body); return; }  // network failure, not a server refusal
        throw err;
      }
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
