// Printable shift report built from the live swarm state.
"use strict";

const $ = (id) => document.getElementById(id);
const items = (o) => Object.entries(o || {}).filter(([, q]) => q).map(([k, q]) => `${q} ${k}`).join(", ") || "–";

function row(cells) {
  const tr = document.createElement("tr");
  for (const text of cells) { const td = document.createElement("td"); td.textContent = text; tr.append(td); }
  return tr;
}
function li(text) { const node = document.createElement("li"); node.textContent = text; return node; }
function fill(id, rows, empty, cols) { $(id).replaceChildren(...(rows.length ? rows : [row([empty, ...Array(cols - 1).fill("")])])); }

document.addEventListener("DOMContentLoaded", async () => {
  $("print").addEventListener("click", () => window.print());
  const s = await (await fetch("/api/state")).json();
  const m = s.metrics;
  $("r-meta").textContent = `${s.city.name}${s.city.region ? `, ${s.city.region}` : ""} · ${s.mode === "live" ? "Live operations" : "Drill"} · minute ${s.tick} · printed ${new Date().toLocaleString()}`;
  const summary = [
    ["Relief orders", m.orders_total], ["Orders completed", m.orders_delivered], ["Units delivered", m.units_delivered],
    ["People supplied (est.)", m.people_supplied], ["Average delivery", m.avg_delivery_minutes ? `${m.avg_delivery_minutes} min` : "–"],
    ["Flooded areas now", m.flooded_zones], ["Pre-positioned orders", m.pre_positioned], ["Boat deliveries", m.boat_deliveries], ["Drone deliveries", m.drone_deliveries ?? 0],
    ["People marked safe", s.safe_total], ["SMS sign-ups", s.subscribers.total],
  ];
  $("r-summary").replaceChildren(...summary.map(([k, v]) => {
    const pair = document.createElement("div");
    const dt = document.createElement("dt"); dt.textContent = k;
    const dd = document.createElement("dd"); dd.textContent = String(v);
    pair.append(dt, dd);
    return pair;
  }));
  const w = s.weather_now;
  $("r-weather").textContent = w ? `${w.temp_c}°C, feels ${w.feels_c}°C, humidity ${w.humidity}%, wind ${w.wind_kmh} km/h, rain ${w.rain_mm} mm/h (observed ${w.observed_at || "–"}).` : "Live weather not available.";
  $("r-emergencies").replaceChildren(...(s.emergencies.length ? s.emergencies.map((e) =>
    li(`Minute ${e.tick} · ${e.zone_name} · ${e.message} ${e.mobilized ? "(teams mobilised)" : e.acknowledged ? "(acknowledged)" : "(OPEN)"}`)) : [li("None.")]));
  fill("r-needs", s.needs.map((n) => row([n.name, items(n.requested), items(n.delivered), items(n.in_transit), items(n.still_needed)])), "No needs recorded.", 5);
  const days = (d) => (d === null ? "–" : `${d} days`);
  fill("r-shelters", s.shelters.map((r) => row([r.name, String(r.people), items(r.received), days(r.water_days), days(r.food_days), String(r.safe)])), "No shelters.", 6);
  fill("r-deliveries", s.deliveries.map((d) => row([String(d.tick), d.vehicle, d.to, items(d.items),
    [d.verified ? "code ✓" : d.verified === false ? "WRONG code" : "", d.photo ? "photo" : "", d.signature ? "signed" : ""].filter(Boolean).join(", ") || "–", d.note || ""])), "No deliveries yet.", 6);
  fill("r-fleet", s.vehicles.map((v) => row([`${v.id} (${v.kind})`, v.available ? v.phase.replace("_", " ") : "off duty", v.zone, String(v.km_travelled)])), "–", 4);
  fill("r-stock", s.suppliers.map((sup) => row([sup.name, ...["water", "food", "medical", "blankets"].map((k) => String(sup.stock[k] ?? 0))])), "–", 5);
  $("r-restock").replaceChildren(...s.restock.map((t) => li(`Suggested: move ${t.qty} ${t.item} from ${t.from} to ${t.to}.`)));
});
