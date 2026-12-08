# ReliefSwarm 🌊🚚

**Autonomous Emergency Response & Supply Chain Logistics Swarm for Hyderabad**
*(PromptWars × NIAT_KKH, Problem Statement 02)*

When heavy rain floods Hyderabad, as it did in October 2020 along the Musi river, in the old city and around Tolichowki, relief stalls on three questions: **where is the stock, which roads are still safe, and who goes now?**

ReliefSwarm answers them with a collaborative network of **seven specialised AI agents**. They monitor real weather and forecasts, track vehicles by live GPS, source supplies from regional suppliers, plan routes around flooded roads, and raise and fulfil relief orders on their own. **Gemini** acts as the incident commander and talks to people in **English, Telugu, Urdu and Hindi**.

---

## Highlights

| Feature | What it does |
|---|---|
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
| Determine safe delivery routes | **RouteAgent**: risk-weighted shortest-path search; trucks never enter flooded areas; boats can; closed roads block everyone |
| Autonomously coordinate relief orders | **DemandAgent** raises orders from forecasts and hazards; **DispatchAgent** works with Supply, Route and Fleet to split orders into trips, loading medical supplies and water first |
| Collaborative network of AI agents | Agents message each other (`DispatchAgent → FleetAgent: …`), shown live in the activity feed |
| AI-powered | **CommanderAgent (Gemini)**: multilingual order parsing with structured output, situation reports, trilingual public alerts |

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
- **Cloud Run**: serverless HTTPS hosting; **Cloud Build** builds the container with `gcloud run deploy --source .`
- **Cloud Logging**: structured JSON logs (`severity` and `message`)
- **Secret Manager** (optional): for an AI Studio key or access codes

If Gemini is unavailable, deterministic fallbacks keep every feature working.

## Quality, security, accessibility

- **Security:** Pydantic validation on every input (patterns, ranges, lengths) and on path IDs; 8 KB body cap; per-IP rate limits, with a tighter cap on Gemini endpoints; strict CSP, HSTS, `X-Frame-Options: DENY`, nosniff; a Permissions-Policy that allows GPS and microphone for this site only; optional **access codes** for control-room actions (`OPS_ACCESS_CODE`) and driver GPS (`DRIVER_ACCESS_CODE`), compared in constant time; validation errors never echo input; user text is fenced as untrusted in Gemini prompts; no secrets in code; non-root container.
- **Efficiency:** shortest-path search with a binary heap; one batched weather + forecast call for all areas every 10 minutes; GPS uploads throttled to every 10 s; GZip; polling pauses in hidden tabs; no frontend framework.
- **Testing:** **73 pytest tests** covering routing, supply, dispatch, fleet rerouting, forecasting and pre-positioning, live mode, driver GPS, stock reports, explanations, multilingual parsing, alerts, Gemini integration (with a fake client) and the HTTP API, including security. CI runs ruff and pytest on every push.
- **Accessibility:** semantic landmarks, skip link, labelled controls and fieldsets, a text table alternative for the map (including Telugu names and forecasts), `aria-live` regions, `lang`/`dir` attributes for Telugu and Urdu (right-to-left), voice input, visible focus, WCAG AA contrast, patterns as well as colour on the map, and `prefers-reduced-motion` support.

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
  --allow-unauthenticated --max-instances 1 --memory 512Mi \
  --set-env-vars GOOGLE_GENAI_USE_VERTEXAI=true,GOOGLE_CLOUD_PROJECT=$PROJECT_ID,GOOGLE_CLOUD_LOCATION=us-central1
```

`--max-instances 1` keeps one shared operation for every viewer. Add `MODE=live` to start in Live mode, and `OPS_ACCESS_CODE` / `DRIVER_ACCESS_CODE` (ideally via `--set-secrets`) to lock down actions for real use.

### Configuration

| Variable | Default | Purpose |
|---|---|---|
| `MODE` | `drill` | `live` = real data only; `drill` = rehearsal cloudburst |
| `GOOGLE_GENAI_USE_VERTEXAI` | `false` | Use Vertex AI with the service account (recommended on Cloud Run) |
| `GEMINI_API_KEY` | – | AI Studio key, as an alternative to Vertex AI |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Commander model |
| `LIVE_WEATHER` | `true` | Fetch Open-Meteo observations and forecasts |
| `SECONDS_PER_TICK` / `LIVE_SECONDS_PER_TICK` | `2` / `60` | Clock speed in drill / live mode |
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
| POST | `/api/vehicles/{id}/arrive` | Driver confirms pickup or drop-off |
| POST | `/api/hazards` · `/api/roads` | Field reports: flooding at an area, road closed or reopened |
| POST | `/api/reset` · GET `/api/health` | Reset · health check |

Interactive API docs are at `/docs`.

## Project layout

```
app/
  agents/      weather, demand, dispatch, supply, routing, fleet, commander (Gemini)
  swarm.py     orchestrator, modes, read models
  world.py     shared state and event log
  data.py      Hyderabad: 18 areas, 27 roads, 5 suppliers, 7 vehicles, Musi river, Hussain Sagar
  main.py      FastAPI app, security, logging
static/        control-room dashboard and driver app (vanilla JS + SVG)
tests/         73 pytest tests
```
