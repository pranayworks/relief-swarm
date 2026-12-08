# ReliefSwarm 🌊🚚

**Autonomous Emergency Response & Supply Chain Logistics Swarm** (PromptWars × NIAT_KKH, Problem Statement 02)

ReliefSwarm is an AI-powered platform that coordinates the distribution of essential supplies during a disaster. A collaborative network of **seven specialised AI agents** monitors weather and vehicle locations, finds available stock at regional suppliers, plans safe routes around flooded or closed roads, and autonomously raises and fulfils relief orders. **Gemini** acts as the incident commander.

The demo scenario is a cyclone making landfall over **Chennai**. Rain bands move inland, low-lying zones such as Velachery and Mudichur flood, roads close, and the swarm adapts in real time: it switches to rescue boats, reroutes trucks, and holds orders until areas become reachable.

---

## How it maps to the problem statement

| Requirement | How ReliefSwarm does it |
|---|---|
| Monitor weather conditions | **WeatherAgent** fuses live readings from Open-Meteo for all 14 zones (one batched call, cached) with a moving storm-cell model, and turns rain into a per-zone flood hazard |
| Monitor vehicle locations | **FleetAgent** tracks 7 vehicles (trucks, vans, amphibious boats) minute by minute along real road segments |
| Identify available supplies | **SupplyAgent** keeps live inventory for 4 regional suppliers, ranks them by coverage and route safety, reserves stock with no double-allocation, and raises low-stock alerts |
| Determine safe delivery routes | **RouteAgent** runs a risk-weighted Dijkstra search. Trucks cannot enter flooded zones and pay a penalty on wet roads; boats can cross water; closed roads block everyone |
| Autonomously coordinate relief orders | **DemandAgent** raises orders by itself when shelters start to flood. **DispatchAgent** negotiates with Supply, Route and Fleet to split each order into vehicle legs, loading life-critical goods first |
| Collaborative network of specialised agents | Agents exchange explicit messages (`DispatchAgent → FleetAgent: …`), shown live in the **Agent activity** feed |
| AI-powered | **CommanderAgent (Gemini)** turns free-text field messages into validated orders using structured JSON output, and writes situation reports for human responders |

## Architecture

```mermaid
flowchart LR
  subgraph Google Cloud Run
    UI[Accessible dashboard] -- REST --> API[FastAPI]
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
  W -- batched HTTPS --> OM[(Open-Meteo live weather)]
  C -- Google Gen AI SDK --> G[(Gemini on Vertex AI / AI Studio)]
  API -- structured JSON logs --> CL[(Cloud Logging)]
```

**Per-tick cycle** (1 tick = 1 simulated minute): `Weather → Demand → Dispatch ⇄ Supply / Route / Fleet → Fleet movement`. The clock advances from wall time when the API is called, so there are no background threads and Cloud Run can scale to zero.

## Google services used

- **Gemini** (`gemini-2.5-flash`) through the **Google Gen AI SDK**: structured-output order parsing and situation reports
- **Vertex AI**: on Cloud Run, Gemini is reached with the service account (ADC), so **no API key is stored at all**. AI Studio keys are also supported.
- **Cloud Run**: serverless, autoscaling, HTTPS hosting
- **Cloud Build**: `gcloud run deploy --source .` builds the container
- **Cloud Logging**: the app writes structured JSON logs (`severity` and `message`) that Cloud Logging parses natively
- **Secret Manager** (optional): stores `GEMINI_API_KEY` if you use an AI Studio key instead of Vertex AI

If Gemini is unavailable (no credentials, quota, or timeout), the CommanderAgent falls back to deterministic parsing and reporting, so the swarm never stops.

## Quality, security, accessibility

- **Security:** every input is validated by Pydantic (patterns, ranges, lengths); 8 KB body cap; per-IP rate limits, with a tighter cap on the Gemini endpoints; strict CSP, `X-Frame-Options: DENY`, HSTS, nosniff; validation errors never echo input; user text is fenced and marked untrusted in Gemini prompts; secrets come only from the environment; the container runs as a non-root user.
- **Efficiency:** Dijkstra with a binary heap; one batched weather request per 10 minutes for all zones; GZip responses; polling pauses when the browser tab is hidden; no frontend framework or dependencies.
- **Testing:** 53 pytest tests covering routing, supply, dispatch, fleet rerouting, weather, demand, the Gemini integration (with a fake client) and the HTTP API, including security behaviour. CI runs ruff and pytest on every push.
- **Accessibility:** semantic landmarks, skip link, labelled form controls and fieldsets, a text table alternative for the SVG map, `aria-live` status and alert regions (flood alerts only, to avoid noise), visible focus rings, WCAG AA contrast, road status shown by line pattern as well as colour, and support for `prefers-reduced-motion`.

## Run locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
export GEMINI_API_KEY=your-ai-studio-key   # optional
uvicorn app.main:app --reload --port 8080   # open http://localhost:8080
pytest                                      # run the test suite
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

`--max-instances 1` keeps a single shared simulation for every viewer. To use an AI Studio key instead, store it in Secret Manager and replace the env vars with `--set-secrets GEMINI_API_KEY=gemini-api-key:latest`.

### Configuration

| Variable | Default | Purpose |
|---|---|---|
| `GOOGLE_GENAI_USE_VERTEXAI` | `false` | Use Vertex AI through ADC (recommended on Cloud Run) |
| `GEMINI_API_KEY` | – | AI Studio key, as an alternative to Vertex AI |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Model used by the CommanderAgent |
| `LIVE_WEATHER` | `true` | Fetch live readings from Open-Meteo |
| `SECONDS_PER_TICK` | `2` | Real seconds per simulated minute |

## API

| Method | Path | Description |
|---|---|---|
| GET | `/api/state` | Full swarm state: zones, roads, fleet, suppliers, orders, events, metrics |
| POST | `/api/orders` | Create a relief order `{destination, items, priority, notes}` |
| POST | `/api/orders/parse` | Gemini: free text to order draft `{text}` |
| POST | `/api/hazards` | Field report: set a zone's water level `{node_id, severity}` |
| POST | `/api/roads` | Close or reopen a road `{a, b, blocked}` |
| POST | `/api/sitrep` | Gemini situation report |
| POST | `/api/reset` | Restart the scenario |
| GET | `/api/health` | Health check |

Interactive docs are at `/docs`.

## Project layout

```
app/
  agents/      weather, routing, supply, fleet, dispatch, demand, commander (Gemini)
  swarm.py     orchestrator and read model
  world.py     shared world state and event log
  data.py      Chennai scenario: zones, roads, suppliers, fleet
  main.py      FastAPI app, security middleware, logging
static/        accessible dashboard (vanilla JS + SVG)
tests/         pytest suite
```
