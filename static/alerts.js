// Citizen sign-up for flood SMS alerts.
"use strict";

const $ = (id) => document.getElementById(id);

function option(value, text) {
  const node = document.createElement("option");
  node.value = value;
  node.textContent = text;
  return node;
}

async function post(path, body) {
  const response = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join("; ") : data.detail || "Something went wrong");
  }
  return data;
}

function say(text, kind) { $("msg").textContent = text; $("msg").className = `form-status ${kind}`; }

document.addEventListener("DOMContentLoaded", async () => {
  try {
    const state = await (await fetch("/api/state")).json();
    $("city").textContent = state.city.name;
    const zones = [...state.zones].sort((a, b) => a.name.localeCompare(b.name));
    $("zone").replaceChildren(...zones.map((z) => option(z.id, z.name)));
    $("lang").replaceChildren(...["English", ...state.city.languages].map((l) => option(l, l)));
  } catch { say("Couldn't load areas. Check your connection.", "error"); }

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
