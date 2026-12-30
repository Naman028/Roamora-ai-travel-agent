# Roamora

[![CI](https://github.com/Naman028/Roamora-ai-travel-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/Naman028/Roamora-ai-travel-agent/actions/workflows/ci.yml)

Roamora is a travel planner in development: a Next.js web app, a FastAPI backend with PostgreSQL, and a small language model that runs on your own computer.
The model understands questions in eight languages. Code, not the model, decides prices, dates, totals and what is saved.

**State: tested locally, not deployed, not ready for real travellers.** See [what works](#what-works-and-with-which-data) and [limits](#known-limits).

![Start page with the map of a Vienna plan on the left, the chat in the middle and saved trips on the right](docs/images/home.webp)

| Day plan that starts at your hotel | Route of a day with travel options |
|---|---|
| ![Three days of a Vienna plan with weather, stops and travel times](docs/images/plan.webp) | ![Map of day 1 with hotel, numbered places and the way between them](docs/images/map.webp) |

<details>
<summary>On a phone</summary>

<img src="docs/images/phone.webp" alt="Saved trips and recent chats on a phone" width="300">

</details>

Screenshots from a local test account with the optional OpenStreetMap search switched on. Credits: [below](#data-licences-and-credits).

## What works, and with which data

| Function | State | Data |
|---|---|---|
| Day planner: plans by day, rest days, fixed bookings, budget per area, suggestions, preview, undo | Implemented | One city per plan, 1 to 14 days; only budgets in euros are counted. Places are **simulated** by default and marked as sample data |
| Places from OpenStreetMap | Implemented, off by default | Real; the public server allows development use only |
| Weather and finding cities | Implemented | **Live** with an OpenWeather key, about 5 days ahead |
| Events | Implemented | **Live** with a Ticketmaster key; off outside development until the permission is confirmed |
| Hotels, in chat only | Implemented, off by default | Live with a RapidAPI key and a monthly limit you set; not for booking |
| Travel options between stops: walk, bike, public transport, taxi | Implemented | **Estimate** from the straight line, marked as such; a link opens the real route in Google Maps |
| Your hotel as start and end of each day, with a shorter order of stops | Implemented; the hotel search is off by default | Real names and addresses from OpenStreetMap; no prices, no free rooms |
| Map of the trip | Implemented; the search for places of a chat trip is off by default | Real, OpenStreetMap |
| Schema-driven generative UI: interactive travel components, rendered from checked tool outputs | Implemented | Fixed rules choose the components from the data; the model writes no interface code. Weather, places, day tabs, budget, hotels, flights, events and checked facts. The budget split is a rule of thumb, not prices |
| Pictures and short texts about places | Implemented | Real, Wikimedia Commons and Wikipedia, with author and licence |
| Light and dark mode | Implemented | Follows the setting of the device |
| Facts about countries: sockets, money, tipping, emergency numbers | Implemented | **None included.** Facts appear only after a person has approved them |
| Sign-in, password reset, conversations, saved trips | Implemented | Needs your own Supabase project; tried with a local stand-in, not with a real project |
| Chat with trip drafts, changes by message and travel questions (V2 model) | **Experimental** | Needs the model server and a model file, which is not public. The answer arrives in checked parts |
| Assistant beside a plan (V2 model) | **Experimental** | Same model |
| Emergency check | **Experimental** | Word lists, plus the V2 model if it runs; texts not checked by fluent speakers |
| Chat with the V1 model | Older version | Off. Only with `ROAMORA_ALLOW_V1=true` and no V2 model; needs the V1 adapter and a graphics card |
| Flights, booking, payment | **Not available** | The app says so instead of inventing results |

Without any key the planner cannot look up cities. Without a model the planner still works, and the assistant says that it is not available.
Settings and limits of each provider: [setup](docs/SETUP.md#2-data-providers).

## How it works

```mermaid
flowchart LR
    Browser --> Next[Next.js server routes] --> API[FastAPI]
    API --> Planner[Planner engine and optimiser] --> DB[(PostgreSQL)]
    API --> Providers[Weather, events, places]
    API --> Model[Local model server, V2]
    Model -->|request plan or command| API
```

- The model turns a message into a fixed JSON format or one planner command. It cannot leave the format.
- The backend checks it, calls the providers, plans the days, writes the answer from the values and withholds what fails a check.
- A change to a plan is always a preview first. Nothing is saved without a click.

Details: [architecture](docs/ARCHITECTURE.md), [model and evaluation](docs/MODEL.md), [training code](backend/fine_tuning/v2/README.md).

## Technology

| Area | Used |
|---|---|
| Web | Next.js 16.4, React 19, TypeScript, Tailwind CSS, Zod |
| Backend | Python 3.13, FastAPI, Pydantic, SQLAlchemy, Alembic, PostgreSQL with row-level security, Supabase Auth |
| Model | Llama 3.2 3B Instruct in 4 bit, LoRA adapter, llama.cpp (8 bit); training with PyTorch, Transformers, PEFT, TRL, bitsandbytes |
| Tests | Pytest, Vitest, Testing Library, Playwright, Axe, npm audit, pip-audit, GitHub Actions |

## Setup

You need Python 3.13.2 and Node.js 22. A graphics card is needed only for the models.

**1. Backend** (from the repository root)

```powershell
py -3.13 -m venv backend\.venv
backend\.venv\Scripts\python.exe -m pip install -r backend\requirements-api.txt
Copy-Item backend\.env.example backend\.env
```

In `backend\.env` set `BACKEND_PRELOAD_MODEL=none` and the keys you have, then:

```powershell
backend\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 9000 --workers 1
```

On Linux use `python3.13` and `backend/.venv/bin/python`.

**2. Web app** (from `frontend`)

```powershell
npm ci
Copy-Item .env.example .env.local
npm run dev
```

`BACKEND_API_KEY` must be the same in both files. Open `http://localhost:3000`.

**3. Sign-in and planner.** Saved chats and the planner need a Supabase project, the migrations and a runtime role: [setup guide](docs/SETUP.md#3-sign-in-and-database).

**4. Model for the chat and the assistant.** Start `llama-server` with your own model file and set `ROAMORA_MODEL_URL` and `ROAMORA_MODEL_KEY`: [setup guide](docs/SETUP.md#4-v2-model-for-the-chat-and-the-assistant).

**5. V1 chat model, older version, optional.** `backend\start_backend_windows.ps1` or `backend/start_backend_wsl.sh` installs the graphics packages, downloads the model and starts the backend. The chat uses it only with `ROAMORA_ALLOW_V1=true`.

## Tests

No keys, no model and no private files are needed.

```bash
# backend, from the repository root, in a new environment
python -m pip install -r backend/requirements-ci.txt
python -m pip check
ruff check backend
mypy
python -m pytest backend/tests -q -W error
python -m compileall -q backend/app backend/fine_tuning/scripts

# web app, from frontend
npm ci
npm run lint
npm run typecheck
npm test
npm run build
npx playwright install chromium
npm run test:e2e
```

- `mypy` checks the application and the V2 code it uses. The old V1 files and the training and scoring code are left out by name in `pyproject.toml`, with the reason.
- Database tests run only if `ROAMORA_TEST_DATABASE_URL` points to an **empty throwaway** PostgreSQL 18 database, as in `.github/workflows/ci.yml`.
- Some tests are skipped here because they need the private training texts, the unapproved facts, the locked final test or the graphics packages.
- Browser tests use invented answers. They do not prove that a real provider, model or sign-in service works.

## Known limits

- Nothing is deployed. There has been no run with a real Supabase project, and only a small load test on one computer.
- One model server answers everybody: eight requests run or wait at a time, and the ninth is asked to try again. One visitor can have four at once.
- The chat plans one city per trip, not a route through several cities. Visa rules, plugs, currencies and similar facts are answered only from approved sources; without one it says so.
- Opening times, ticket prices and flights are not looked up. The free place search limits how many new cities can be looked up at once; the chat then asks to try again in a minute.
- The model makes mistakes. Its scores come from synthetic development questions, not from independent users: [MODEL.md](docs/MODEL.md).
- Only English answers have been read by a person. The other seven languages have not been checked by fluent speakers.
- The emergency check is a safety net, not a promise. In danger, call the local emergency number.
- Limits, caches and chat memory live in one backend process.

## Data, licences and credits

- **Built with Llama.** The base model is under the [Llama 3.2 Community License](https://www.llama.com/llama3_2/license/). No model weights are in this repository.
- The V2 training and evaluation texts are synthetic and **AI-generated**. They are not included, apart from a few samples. See [provenance](docs/MODEL.md#training-data).
- Country, language and currency names: Unicode CLDR, [Unicode License v3](backend/app/data/cldr_names.LICENSE.txt).
- Places: © OpenStreetMap contributors, ODbL. Weather data provided by OpenWeather, ODbL. Events: Ticketmaster.
- Screenshots: maps © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright). Photos, cropped: [Vienna](https://commons.wikimedia.org/wiki/File:Palais_Schwarzenberg_Wien_Sept_2020_1.jpg) by Kasa Fue, [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/); [Lisbon](https://commons.wikimedia.org/wiki/File:Lisbon_%2836831596786%29_%28cropped%29.jpg) by Deensel, [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/). They keep their own licences.
- Roamora's own code: all rights reserved. It is public to read; no licence to use, change or redistribute it is granted.
- Details and credits: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Security reports: [SECURITY.md](SECURITY.md).

## API and contributing

`GET /health` shows that the process runs, `GET /ready` that it is configured. All other routes need the header `X-API-Key`; `/account` routes also need a signed-in user.
With `BACKEND_ENV=development` the full list is at `/docs`. Coding rules: [AGENTS.md](AGENTS.md).
