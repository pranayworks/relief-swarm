# ReliefSwarm 🌊🚚

**Autonomous Emergency Response & Supply Chain Logistics Swarm for Hyderabad**
*(PromptWars × NIAT_KKH, Problem Statement 02)*

When heavy rain floods Hyderabad, as it did in October 2020 along the Musi river, in the old city and around Tolichowki, relief stalls on three questions: **where is the stock, which roads are still safe, and who goes now?**

ReliefSwarm answers them with a collaborative network of **seven specialised AI agents**. They monitor real weather and forecasts, track vehicles by live GPS, source supplies from regional suppliers, plan routes around flooded roads, and raise and fulfil relief orders on their own. **Gemini** acts as the incident commander and talks to people in **English, Telugu, Urdu and Hindi**.

---

**Live demo:** https://relief-swarm.onrender.com · **Citizen page:** https://relief-swarm.onrender.com/help · **Driver app:** https://relief-swarm.onrender.com/driver

## Chosen vertical

**Problem Statement 02: Autonomous Emergency Response & Supply Chain Logistics Swarm.** The persona is a **city flood control room** (district disaster management / GHMC-style emergency operations centre) that has to keep food, water and medicine flowing to shelters while roads go under water. Two more personas use it: **field drivers** (trucks, vans, boats, drones) and **citizens** who need help, possibly with no internet.

## Approach and logic

ReliefSwarm is a smart, dynamic assistant built as a **swarm of seven agents** that each own one decision and share one world model:

1. **Sense:** WeatherAgent reads live rain and a 3-hour forecast (Open-Meteo) per area and turns it into a flood level (0–1) and a predicted level.
2. **Anticipate:** DemandAgent raises orders *before* areas flood (pre-positioning) and from shelter population, SOS needs and requests typed or spoken in any language (Gemini parses them into structured orders).
3. **Decide where from:** SupplyAgent picks the depot that has the stock and is safest to reach, never double-allocating.
4. **Decide how:** RouteAgent runs a risk-weighted Dijkstra: trucks and vans never enter flooded areas and pay a penalty on wet roads; boats cross water; drones fly over floods and collapsed roads.
5. **Decide who:** FleetAgent scores every free vehicle by *time-to-deliver per unit* and prefers boats or drones when the destination is taking on water; small urgent loads (insulin, baby milk) go by drone, big loads by road. Every choice comes with a plain-language **"why"**.
6. **Adapt:** every minute the swarm re-checks routes; if water cuts a vehicle's path it reroutes, hands the job to another team, or raises an emergency.
7. **Explain and communicate:** CommanderAgent (Gemini 2.5 Flash, with rule-based fallback) writes situation reports and multilingual public alerts.

**Decisions follow the user's context:** the chosen city (any Indian city, with its areas, depots and local languages), the live weather, where each vehicle is (real GPS from the driver app), the stock in each depot, which roads are closed, how many people are in each shelter, and what each citizen ticked as their needs.

## How the solution works

- **Control room** (`/`): live 3D map of vehicles with direction arrows, flood areas, rain radar and replay; an **Incoming from the public** feed with *Send nearest team* / *Nearest volunteer*; chat with citizens and with every team; orders with explanations; shelters with days of water and food left; missing people; volunteers; one-click report download (CSV/JSON) and printable shift report.
- **Driver app** (`/driver`): direction to the next stop with hazard warnings, live GPS, one-tap replies, proof of delivery (photo, signature, shelter hand-over code), checklist, fatigue reminder, offline queue.
- **Citizen page** (`/help`): SOS with GPS, photo and ticked needs (water, insulin, baby food, elderly evacuation…), *I'm safe* check-in, nearest shelters, SMS alerts, missing-person finder, volunteer sign-up and chat, in **English, Telugu, Hindi and Urdu**. It **works offline**: the SOS is saved and retried, or sent as a plain SMS (`SOS Koti 5 water insulin`) through a Twilio webhook.
- **Backend:** FastAPI + Pydantic; the simulation advances one tick per minute (Drill: 1 minute every 2 seconds; Live: real time). All state is in memory for speed; every request is validated.

## Assumptions

- **Area graph, not street graph:** a city is modelled as 12–18 areas (from OpenStreetMap) linked by main roads; real road shapes come from OSRM / Google Routes for display and distances.
- **Flood level from rainfall:** a simple accumulation-and-drainage model turns rain (mm/h) and terrain height into a 0–1 flood level; 0.8+ is treated as impassable for road vehicles. A real deployment would plug in gauge or IMD/CWC flood data.
- **Starting fleet and stock** per city (3 trucks, 2 vans, 2 boats, 2 drones; 4–5 depots) are realistic defaults; operators update stock from the dashboard and drivers share real GPS.
- **Drill mode** compresses time (1 minute = 2 seconds) with a scripted cloudburst so the system can be judged in minutes; **Live mode** uses real weather and real time.
- **Single control room, single server:** state is in memory (no database) to keep the demo fast and free to host; restarts reset the scenario.
- **SMS and phone push** need Twilio / ntfy credentials; without them the app runs in preview mode and shows exactly what would be sent.
- **Gemini is optional:** if no key is set or the API fails, deterministic rule-based fallbacks keep every feature working.
- **Privacy first:** phone numbers are stored only for call-backs and always shown masked; chats are readable only with the citizen's secret token.

## Highlights

| Feature | What it does |
|---|---|
| 🆘 **Citizen help page (`/help`)** | Phone-friendly page for the public: **SOS** with GPS and a photo, **"I'm safe"** check-in, **nearest open shelters** with walking directions, and SMS alert sign-up. |
| 📷 **Proof of delivery** | Drivers attach a **photo**, the recipient's **signature** and the shelter's 4-digit **hand-over code** (verified by the system). Proof icons appear in the delivery log. |
| 🧭 **Safer driving** | A **loading checklist** before every pickup, a **fatigue reminder** after long shifts, and an **offline queue**: messages typed with no signal are sent automatically when it returns. |
| 🏠 **Shelter board** | Each shelter's people, supplies received, **days of water and food left**, safe check-ins, open SOS and hand-over code. |
| ⏪ **Replay, heatmap, radar, satellite** | Rewind the last hours on the map, show a **heatmap of unmet needs**, overlay **live rain radar** (RainViewer), or switch to **satellite** imagery. |
| 🏭 **Restock planner and auto status checks** | Suggests stock transfers before a depot runs out. Teams silent for 30 minutes get an automatic check message; after 60 minutes control is warned. |
| 🧾 **Shift report** | `/report` is a printable summary (Save as PDF) of orders, needs, shelters, deliveries with proof, fleet and stock. |
| 📱 **Public SMS alerts** | Citizens sign up at `/alerts` (number, area, language). One click sends the drafted alert by **SMS (Twilio)** to everyone in affected areas, each in their own language; **preview mode** when no SMS provider is set up. Also one-tap WhatsApp share. Numbers are never shown publicly. |
| 🧹 **Clean, collapsible dashboard** | Every section opens and closes with a smooth animation, remembers your choice, and "Collapse all" gives a clean view. The comms panel slides away to give the map full width. |
| 🎞️ **Smooth real-time movement** | Vehicles glide continuously along the real road curves at their actual speed (60 fps dead-reckoning), corrected every 2 seconds from the swarm. |
| 🗺️ **3D live map** | MapLibre GL with OpenFreeMap 3D buildings: tilt, rotate, switch styles. **3D water columns** rise over flooding areas, vehicles glide along real roads with a heading arrow, and each route is drawn ahead of the vehicle. Falls back to a plain map if tiles are unreachable. |
| 📻 **Team comms side panel** | One place to talk to every team: live conversation feed, message **one team or all teams**, quick messages, voice dictation, read receipts (✓ sent, ✓✓ seen), and filters (from teams / alerts / one vehicle). Trucks report **automatically**: new job, reached pickup, delivered, rerouting, or cut off by water. |
| ⚡ **One-tap field actions** | Drivers reply with one tap: *Got it, On the way, Reached, Delayed*. **Road blocked** closes the road ahead for every vehicle and the swarm reroutes. **Need help** raises an emergency (siren and phone push). Messages in Telugu, Hindi and other languages are **auto-translated** by Gemini. |
| 🧭 **Driver navigation** | The driver app shows a big arrow pointing to the next stop (**compass mode** turns it with the phone), distance, ETA by safe road, **one-tap Google Maps turn-by-turn**, flood warnings on the route, weather where the driver is, and shift stats. |
| 🔧 **Duty status, breakdowns, fuel** | Drivers go **on/off duty** with one tap; off-duty vehicles get no new jobs. **Breakdown** hands the current job (and any loaded cargo) to another team automatically. **Low fuel** gets a refuel instruction to the nearest safe depot. |
| 🎯 **Follow a vehicle** | Each vehicle shows its heading (e.g. `TRK-1 ➜ SE · 12′`). Click a truck and the 3D map flies to it and follows it. |
| 🚚 **Fleet by area** | Live count of trucks, vans and boats in each area, plus a status card per vehicle (task, location, last heard). Click a card or map marker to message that team. |
| 🌍 **Works in any city** | Type any city (Bengaluru, Chennai, Mumbai, Delhi…). Its real neighbourhoods are loaded from **OpenStreetMap**, flood risk is computed from **real ground elevation** (low-lying areas = higher risk), and roads follow real streets. Hyderabad ships as a hand-curated network. |
| 🌤️ **Live weather bar** | Temperature, feels-like, humidity, wind with direction, rain, cloud cover, city-wide range and a 6-hour outlook with rain chances, refreshed every 5 minutes. Each area's weather appears in its map popup. |
| 🗺️ **Real map with real roads** | A live street map of Hyderabad (OpenStreetMap / CARTO). Roads follow real road shapes and driving distances from the **Google Maps Routes API** (with a key) or OSRM. Every vehicle moves along the real road with an **arrow showing its direction**, and its planned route is drawn on the map. |
| 🚨 **Emergency alerts and one-click mobilisation** | When an area floods or someone raises an **SOS**, the control room shows a red banner and a quiet on-screen notification (no sound), plus an optional desktop notification. **"Mobilise all teams"** sends every available team at once, pulling vehicles off routine jobs that have no cargo on board. |
| 📲 **Real-time phone alerts** | Emergencies, mobilisations and flood forecasts are pushed to your phone through the free **ntfy** app, even with the laptop closed. A background heartbeat keeps the swarm watching the weather with nobody on the page. |
| 📋 **Needs list to ground teams** | Paste a list ("Koti – 200 tablets and 100 food", or CSV `area,item,quantity`, any language). Each line becomes an order, is assigned to a team, and appears on that team's phone. |
| ✅ **Ground-team delivery reports** | Teams submit what they actually handed over, with a note. Any shortfall is re-sent automatically. |
| 📦 **Needs & deliveries board** | For every area: requested, delivered, on the way, still to assign, plus a delivery log of who delivered what, where and when. |
| 🔮 **Predictive pre-positioning** | The WeatherAgent forecasts each area's flood level ahead of time (live mode: 3 hours from the Open-Meteo forecast). The DemandAgent sends supplies **before** roads close, not after. |
| 🟢 **Live mode, with no simulated data** | Real rain and forecasts, real time, real vehicle GPS from the driver app, real stock reported by suppliers. One click switches between Live and **Drill** (a rehearsal cloudburst for training). |
| 📱 **Driver app with real GPS** | `/driver` runs on any phone. It shares the phone's location, shows the job (pickup, drop-off, cargo), the safe route, and *why this driver was chosen*. Drivers confirm arrival with one tap. |
| 🗣️ **Multilingual and voice requests** | Type or speak "టోలిచౌకి లో 200 నీళ్ళు, 50 మందులు అత్యవసరం" or "Malakpet mein 300 paani jaldi". Gemini turns it into a validated order, and a built-in parser still works if Gemini is offline. |
| 📢 **Trilingual public alerts** | One click drafts a citizen SMS alert in **English, తెలుగు and اردو** naming the affected areas, with the 112 emergency number. |
| 🧠 **Explainable decisions** | Every trip records why that supplier and vehicle were chosen, the next-best alternative, and which flooded areas the route avoids. |
| 🚤 **Boats and trucks working together** | Trucks avoid flooded areas. Rescue boats (staged at Hussain Sagar and Malakpet) deliver into flooded zones, and the swarm favours boats when a destination is forecast to flood. |
| 🔁 **Self-healing logistics** | Vehicles reroute when a road closes or floods mid-trip. Unreachable orders wait and are dispatched automatically when water recedes or stock arrives. |
| 📊 **Impact metrics** | People supplied, average delivery time, pre-positioned orders, boat deliveries, reroutes, and vehicles on live GPS. |

## How it maps to the problem statement

| Requirement | Agent |
|---|---|
| Monitor weather conditions | **WeatherAgent**: Open-Meteo current rain and 3-hour forecast for 18 Hyderabad areas in one batched, cached request; flood levels and predictions per area |
| Monitor vehicle locations | **FleetAgent**: real GPS from the driver app; vehicles without GPS are estimated along their route |
| Identify available supplies | **SupplyAgent**: live inventory for 5 suppliers (Kukatpally, FCI Secunderabad, Koti, Gachibowli, LB Nagar), safest-source ranking, no double allocation, low-stock alerts |
| Determine safe delivery routes | **RouteAgent**: risk-weighted shortest-path search; trucks never enter flooded areas; boats can; closed roads block everything except cargo drones |
| Autonomously coordinate relief orders | **DemandAgent** raises orders from forecasts and hazards; **DispatchAgent** works with Supply, Route and Fleet to split orders into trips, loading medical supplies and water first |
| Collaborative network of AI agents | Agents message each other (`DispatchAgent → FleetAgent: …`), shown live in the activity feed |
| AI-powered | **CommanderAgent (Gemini)**: multilingual order parsing with structured output, situation reports, trilingual public alerts |

## New: drones, citizen needs, downloadable reports

- **Cargo drones (DRN-1, DRN-2):** 40-unit payload, 1.5 km/min, fly over flooded areas *and* collapsed roads. The Fleet agent picks a drone automatically for small urgent loads (insulin, baby milk, first aid) into cut-off areas; big loads still go by truck or boat.
- **Citizen needs from real floods (Chennai 2015, Kerala 2018, Hyderabad 2020):** the help page lets people tick drinking water, food, regular medicines, insulin/cold-chain medicine, baby food, sanitary/hygiene kits, blankets, elderly/disabled evacuation, pregnancy care, injuries, pets/livestock and phone charging. Ticked needs become a relief order at once (critical for insulin, injuries, pregnancy, elderly). One-tap helplines: 112, 108, 101, 1070.
- **Download report:** one button in the top bar downloads the shift report as CSV (opens in Excel / Google Sheets); JSON is in the sidebar and on the printable report page (`GET /api/report?format=csv|json`). Free text is protected against spreadsheet formula injection, and phone numbers are never included.

## Talk to the public, act in one click

- **Incoming from the public (Overview):** every SOS, citizen order, missing-person report and chat appears at the top of the Overview with a quiet notification and a count on the sidebar. Each item has **Send nearest team** (`POST /api/nearest-team`, picks the closest free vehicle and messages it) and **Nearest volunteer** (calls the closest available volunteer).
- **Chat with people:** citizens open a chat from the **Chat** tab on the help page; the control room replies from the Overview with one-tap phrases ("On the way", "Go higher", "Go to shelter", "Share location"). Each chat is protected by a secret token kept on the citizen's phone (`X-Chat-Token`), never shown in the dashboard.
- **Language switch on the dashboard too:** English, Telugu, Hindi and Urdu for the menus, buttons and panel titles (sidebar, bottom-left).

## Community: missing people, volunteers, local languages, guided tour

- **Missing-person finder:** families report a missing person (name, age, last-seen area, description) on the citizen page; every team instantly gets a look-out message; anyone can search by name; the control room marks people found. Family phone numbers are masked.
- **Volunteer sign-up:** local people with boats, tractors, medical, cooking, electrical or translation skills register; the control room sees who is available by skill and area, finds the nearest (`GET /api/volunteers/nearest`) and calls them in with one click (SMS via Twilio, preview without it).
- **Citizen page in Telugu, Hindi and Urdu:** one switch translates the whole page (Urdu right-to-left); the choice is remembered and works offline.
- **How-to-use tour:** a 6-step guided tour opens on the first visit (and from "How to use" in the sidebar), so a new operator or judge understands the system in a minute.

## When the network is down

In real floods (Chennai 2015, Kerala 2018) mobile data fails first, but SMS and calls often still get through on a weak 2G signal. ReliefSwarm falls back step by step:

1. **SOS by plain SMS:** text `SOS <area> <people> <needs>` (e.g. `SOS Koti 5 water insulin`, any order, English or words like *paani*, *dawai*) to the control-room number. A Twilio webhook (`POST /api/sms/inbound`, signature-checked with `X-Twilio-Signature`) raises the same SOS and supply order as the web page and replies by SMS. The sender's number is masked everywhere.
2. **Help page works offline:** a service worker caches the page, so it opens with no internet. If an SOS can't be sent, the "Send now by text message" button opens the phone's Messages app with the SOS already written.
3. **Saved and retried:** the SOS is kept on the phone and sent automatically the moment any signal returns (as the driver app already does).

Set up: in Twilio, point your number's "A message comes in" webhook to `https://<your-app>/api/sms/inbound`; set `TWILIO_AUTH_TOKEN` (enables signature checks), `PUBLIC_URL`, and `SMS_SOS_NUMBER` (the number shown to citizens).

**Next steps (not built):** missed-call SOS on a helpline number (each missed call logged as "call back"); and for total blackouts, telecom cell-on-wheels or drone/balloon-mounted relays, satellite phones for rescue teams, ham radio volunteers and Bluetooth mesh apps. ReliefSwarm's drones could carry a portable relay over the worst-hit area.

## Tech stack

| Layer | Used |
|---|---|
| Backend | Python 3.12, FastAPI, Uvicorn, Pydantic v2, httpx (async) |
| AI | Google Gemini 2.5 Flash via `google-genai` (AI Studio key or Vertex AI), structured JSON output, rule-based fallbacks |
| Agents | Weather, Demand, Supply, Dispatch, Route (risk-weighted Dijkstra), Fleet, Commander |
| Live data | Open-Meteo (weather, forecast, geocoding, elevation), OpenStreetMap Overpass + Photon (city areas), OSRM / Google Routes API (road shapes), RainViewer (radar), Esri (satellite) |
| Map | MapLibre GL JS with OpenFreeMap 3D vector styles (light, dark, positron, fiord) |
| Messaging | ntfy phone push, Twilio SMS (preview mode without credentials) |
| Frontend | Vanilla JS (no framework), one CSS design system with light/dark themes, SVG icon sprite |
| Quality | pytest + pytest-cov, ruff, GitHub Actions CI |
| Hosting | Docker, Render (blueprint `render.yaml`), UptimeRobot keep-alive; Cloud Run instructions included |

## Interface

A left sidebar switches between five views: **Overview** (live 3D map, weather, metrics, emergency banner), **Operations** (request supplies by text, voice or pasted list; orders with explanations), **Shelters & public** (field reports and SOS, shelter board with hand-over codes, multilingual alerts and SMS), **Fleet & supplies** (vehicles, depots, restock suggestions) and **AI & activity** (Gemini situation report, swarm event log). Team comms stay docked on the right. Light theme by default; the dark theme is one click in the sidebar and is remembered.

## Architecture

```mermaid
flowchart LR
  subgraph Cloud Run
    UI[Control room dashboard] -- REST --> API[FastAPI]
    DRV[Driver app / phone GPS] -- REST --> API
    API --> SW[Swarm orchestrator]
    SW --> W[WeatherAgent]
    SW --> D[DemandAgent]
    SW --> DP[DispatchAgent]
    DP <--> S[SupplyAgent]
    DP <--> F[FleetAgent]
    F <--> R[RouteAgent]
    DP <--> R
    API --> C[CommanderAgent]
  end
  W -- batched HTTPS --> OM[(Open-Meteo weather + forecast)]
  C -- Google Gen AI SDK --> G[(Gemini on Vertex AI)]
  API -- structured JSON logs --> CL[(Cloud Logging)]
```

Each tick is one minute: `Weather (observe + forecast) → Demand → Dispatch ⇄ Supply / Route / Fleet → Fleet movement`. The clock advances when the API is called, so there are no background threads and Cloud Run can scale to zero.

## Live mode vs Drill mode

| | **Live** (real operations) | **Drill** (rehearsal) |
|---|---|---|
| Weather | Real Open-Meteo rain + 3-hour forecast | Rehearsal cloudburst crossing the city, plus real rain |
| Time | Real time (1 minute = 1 minute) | Fast (1 minute = 2 seconds) |
| Vehicles | Real phone GPS from `/driver`; others estimated | Estimated movement |
| Stock | Reported by suppliers in the dashboard | Starting stock |
| Starting flood levels | Dry: nothing invented | Ground already soaked |

Start in Live mode with `MODE=live`, or use the **Drill / Live** switch in the header. On a dry day Live mode is quiet by design, because nothing is flooding. Use Drill to see the full swarm respond.

## Google services used

- **Gemini** (`gemini-2.5-flash`) through the **Google Gen AI SDK**: structured-output multilingual order parsing, situation reports, trilingual alerts
- **Vertex AI**: on Cloud Run, Gemini is reached with the service account, so **no API key is stored**. AI Studio keys are also supported.
- **Google Maps Routes API** (optional key): real road shapes and driving distances
- **Cloud Run**: serverless HTTPS hosting; **Cloud Build** builds the container with `gcloud run deploy --source .`
- **Cloud Logging**: structured JSON logs (`severity` and `message`)
- **Secret Manager** (optional): for an AI Studio key or access codes

If Gemini is unavailable, deterministic fallbacks keep every feature working.

## Quality, security, accessibility

- **Security:** see [SECURITY.md](SECURITY.md) for the full threat model. Pydantic validation on every input (patterns, ranges, lengths) and on path IDs; 8 KB body cap; per-IP rate limits, with a tighter cap on Gemini endpoints; strict CSP, HSTS, `X-Frame-Options: DENY`, nosniff; a Permissions-Policy that allows GPS and microphone for this site only; optional **access codes** for control-room actions (`OPS_ACCESS_CODE`) and driver GPS (`DRIVER_ACCESS_CODE`), compared in constant time; validation errors never echo input; user text is fenced as untrusted in Gemini prompts; no secrets in code; non-root container.
- **Efficiency:** shortest-path search with a binary heap; one batched weather + forecast call for all areas every 10 minutes; GPS uploads throttled to every 10 s; GZip; polling pauses in hidden tabs; no frontend framework.
- **Testing:** **262 pytest tests in 18 test files in `tests/`** covering routing, real road geometry (Google/OSRM/offline), emergencies, mobilisation, phone push, delivery reports, needs board, bulk lists, supply, dispatch, fleet rerouting, forecasting and pre-positioning, live mode, driver GPS, stock reports, explanations, multilingual parsing, alerts, Gemini integration (with a fake client) and the HTTP API, including security, plus UI smoke tests (every page served with CSP, every icon and static file reference resolves, labelled inputs, no `innerHTML`/inline handlers). CI runs ruff and pytest with a coverage gate on every push: `pytest --cov=app`.
- **Accessibility:** zero violations in an axe-core WCAG 2.1 AA audit of every screen in light and dark theme; automated tests check colour contrast of every theme colour pair, keyboard access to every scrolling list and unique landmark names; semantic landmarks, skip link, labelled controls and fieldsets, a text table alternative for the map (including Telugu names and forecasts), `aria-live` regions, `lang`/`dir` attributes for Telugu and Urdu (right-to-left), voice input, visible focus, light and dark themes with WCAG AA contrast, a single SVG icon set (no emoji in the interface), patterns as well as colour on the map, and `prefers-reduced-motion` support.

## Run locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
export GEMINI_API_KEY=your-ai-studio-key   # optional
uvicorn app.main:app --reload --port 8080   # dashboard: http://localhost:8080  driver app: /driver
pytest
```

## Deploy to Cloud Run

```bash
PROJECT_ID=your-project-id
gcloud config set project $PROJECT_ID
gcloud services enable run.googleapis.com cloudbuild.googleapis.com aiplatform.googleapis.com

# Let Cloud Run's service account call Gemini on Vertex AI (no API key needed)
PROJECT_NUMBER=$(gcloud projects describe $PROJECT_ID --format='value(projectNumber)')
gcloud projects add-iam-policy-binding $PROJECT_ID \
  --member="serviceAccount:${PROJECT_NUMBER}-compute@developer.gserviceaccount.com" \
  --role="roles/aiplatform.user"

gcloud run deploy relief-swarm --source . --region asia-south1 \
  --allow-unauthenticated --min-instances 1 --max-instances 1 --no-cpu-throttling --memory 512Mi \
  --set-env-vars GOOGLE_GENAI_USE_VERTEXAI=true,GOOGLE_CLOUD_PROJECT=$PROJECT_ID,GOOGLE_CLOUD_LOCATION=us-central1,NTFY_TOPIC=your-secret-topic
```

After the first deploy, set the dashboard link that phone notifications open:
`gcloud run services update relief-swarm --region asia-south1 --update-env-vars PUBLIC_URL=https://YOUR-SERVICE-URL`

- `--min-instances 1 --no-cpu-throttling` keeps the background heartbeat running, so weather checks, forecasts and phone alerts continue in real time with nobody on the dashboard.
- `--max-instances 1` keeps one shared operation for every viewer.
- Phone alerts: install **ntfy** (Android / iOS), tap **+**, and subscribe to the same topic name as `NTFY_TOPIC`. Treat the topic name like a password.
- Optional: add `GOOGLE_MAPS_API_KEY` (Routes API enabled) for Google road geometry and distances. Add `MODE=live` to start in Live mode, and `OPS_ACCESS_CODE` / `DRIVER_ACCESS_CODE` (ideally via `--set-secrets`) to lock down actions for real use.

## Deploy anywhere else (Render, Railway, Fly.io, Hugging Face Spaces…)

It is a standard Docker app that listens on `$PORT`. On **Render**: *New → Blueprint →* pick this repo (it reads `render.yaml`), then set:

- `GEMINI_API_KEY`: a free key from [Google AI Studio](https://aistudio.google.com/apikey), so Gemini works without Vertex AI
- `NTFY_TOPIC`: your secret phone-alert topic
- `PUBLIC_URL`: your `https://…onrender.com` link (after the first deploy)

Free plans may sleep when idle. Point a free uptime monitor at `/api/health` every 5 minutes to keep the heartbeat, weather checks and phone alerts running.

### Public SMS (optional)

Create a [Twilio](https://www.twilio.com) account and set `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN` and `TWILIO_FROM` (your Twilio number or Messaging Service SID). Without them, "Send SMS" runs in preview mode and shows who would receive what. Bulk SMS to Indian numbers needs DLT registration with your telecom operator.

### Configuration

| Variable | Default | Purpose |
|---|---|---|
| `MODE` | `drill` | `live` = real data only; `drill` = rehearsal cloudburst |
| `GOOGLE_GENAI_USE_VERTEXAI` | `false` | Use Vertex AI with the service account (recommended on Cloud Run) |
| `GEMINI_API_KEY` | – | AI Studio key, as an alternative to Vertex AI |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Commander model |
| `LIVE_WEATHER` | `true` | Fetch Open-Meteo observations and forecasts |
| `SECONDS_PER_TICK` / `LIVE_SECONDS_PER_TICK` | `2` / `60` | Clock speed in drill / live mode |
| `NTFY_TOPIC` | – | Secret ntfy topic for real-time phone alerts |
| `PUBLIC_URL` | – | Dashboard link opened when a phone alert is tapped |
| `GOOGLE_MAPS_API_KEY` | – | Google Routes API for real road shapes and distances (OSRM used otherwise) |
| `BACKGROUND_TICK_SECONDS` | `10` | Heartbeat interval that keeps the swarm running unattended (0 = off) |
| `OPS_ACCESS_CODE` | – | If set, required for control-room actions |
| `DRIVER_ACCESS_CODE` | – | If set, required for driver GPS and arrivals |

## API

| Method | Path | Description |
|---|---|---|
| GET | `/api/state` | Full state: areas, forecasts, roads, fleet, suppliers, orders with explanations, events, metrics |
| POST | `/api/orders` | Create a relief order `{destination, items, priority, notes}` |
| POST | `/api/orders/parse` | Gemini: multilingual free text to order draft `{text}` |
| POST | `/api/alert` | Gemini: public alert in English, Telugu and Urdu |
| POST | `/api/sitrep` | Gemini situation report |
| POST | `/api/mode` | Switch `{mode: "live" \| "drill"}` |
| POST | `/api/suppliers/{id}/stock` | Supplier reports stock `{item, quantity}` |
| GET | `/api/vehicles/{id}` | Driver job, cargo, safe route and explanation |
| POST | `/api/vehicles/{id}/location` | Real GPS fix `{lat, lon, accuracy_m}` |
| POST | `/api/vehicles/{id}/arrive` | Confirm pickup, or submit a delivery report `{items, note, photo, signature, code}` |
| POST | `/api/hazards` · `/api/roads` | Field reports: flooding at an area, road closed or reopened |
| POST | `/api/orders/bulk` | Paste a needs list (free text or CSV, one per line) `{text}` |
| POST | `/api/sos` | Raise an SOS `{zone, people, message, needs}`: notification + phone push |
| POST | `/api/emergencies/{id}/mobilize` · `/ack` | Send every available team · acknowledge |
| GET | `/api/geometry` | Real road shapes for the map |
| POST | `/api/subscribers` · `/api/subscribers/remove` | Citizen SMS sign-up / opt-out `{phone, zone, language}` |
| POST | `/api/alert/sms` | Send the drafted alert by SMS to subscribers in affected areas |
| POST | `/api/sos` · `/api/safe` | Citizen SOS (area or GPS, optional photo) · "I'm safe" check-in |
| GET | `/api/shelters?lat=&lon=` | Shelters with status, distance and walking directions |
| GET | `/api/history` | Replay frames (vehicle positions and water levels per minute) |
| POST | `/api/vehicles/{id}/availability` | Driver on / off duty `{available}` |
| POST | `/api/messages` | Control → one team or all `{to, text}` |
| GET · POST | `/api/vehicles/{id}/messages` | Team inbox (marks seen) · team → control `{text, quick}` |
| GET · POST | `/api/cities` · `/api/city` | Quick picks · switch the operation to any city `{name}` |
| POST | `/api/reset` · GET `/api/health` | Reset · health check |

Interactive API docs are at `/docs`.

## Project layout

```
app/
  main.py        app factory: security middleware, rate limits, logging, background heartbeat
  api/           HTTP routes, one module per audience
    core.py        control room: state, orders, hazards, cities, alerts, reports, emergencies
    fleet.py       vehicles and driver app: tasks, GPS, deliveries, team messages
    public.py      citizens: SOS (web and plain SMS), safe check-ins, shelters, SMS alerts
    community.py   missing people, volunteers, citizen chat, nearest team
    pages.py       HTML pages, offline service worker, uploaded media
    deps.py        shared services (SMS, media, push) and access-code guards
  agents/        weather, demand, dispatch, supply, routing, fleet, commander (Gemini)
  swarm.py       orchestrator, modes, read models
  world.py       shared state and event log
  community.py   missing-person register, volunteers, citizen chat (domain logic)
  data.py        Hyderabad: 18 areas, 27 roads, 5 suppliers, 9 vehicles
  cities.py      any city from open data (geocoding, OpenStreetMap areas, elevation-based flood risk)
  roads.py       real road geometry (Google Routes API / OSRM / offline)
  report.py      shift report (CSV / JSON)
  notify.py, sms.py, media.py   phone push, SMS (send + inbound SOS), validated photo uploads
static/          dashboard, driver app, citizen page (vanilla JS, i18n, offline service worker)
tests/           262 pytest tests in 18 files, including quality gates (structure, WCAG contrast, keyboard access)
SECURITY.md      threat model and how each risk is handled
.env.example     every setting, documented (no secrets)
```
