# Setup

Everything runs on one computer. All commands start in the repository root unless a line says otherwise. You need Python 3.13.2 and Node.js 22.

## 1. Backend and web app

Follow the first two steps of the [README](../README.md#setup). Important settings in `backend/.env`:

| Setting | Meaning |
|---|---|
| `BACKEND_ENV` | Only `development` allows a missing API key, demo answers and `/docs`. Every other value, an unset one too, is treated as production |
| `BACKEND_API_KEY` | The same value in `backend/.env` and `frontend/.env.local` |
| `BACKEND_PRELOAD_MODEL` | `none`, `base` or `fine_tuned`: the V1 chat model that is loaded at the start |
| `BACKEND_GENERATION_TIMEOUT_SECONDS`, `BACKEND_RATE_LIMIT_PER_MINUTE` | Limits of the public chat |

`GET /health` says that the process runs. `GET /ready` returns 503 until the start is finished and the configuration is valid. Neither one calls a model or a provider.

## 2. Data providers

An empty key means that this data is shown as not available. It is never replaced by an invented value.

| Provider | Used for | Setting | Limits to know |
|---|---|---|---|
| OpenWeather | Finding places, weather for about 5 days | `OPENWEATHERMAP_API_KEY` | Free plan with a limit per minute and month; credit required |
| Sample data | Places in a plan (default) | `ROAMORA_PLACES_PROVIDER=simulated` | Invented and marked as sample data |
| OpenStreetMap | Real places in a plan | `ROAMORA_PLACES_PROVIDER=osm` | Uses the public Overpass server: development only, not for a public app |
| Nominatim (OpenStreetMap) | Places of a chat trip on the map, hotel search | `ROAMORA_GEOCODER_URL`, `ROAMORA_GEOCODER_USER_AGENT` | Off until set. [Rules](https://operations.osmfoundation.org/policies/nominatim/): one request per second for the whole app, only for searches a user started, no bulk or type-ahead search, a User-Agent that names your app. Another server with the same API needs only another URL |
| OpenStreetMap tiles | Map picture | none | Loaded by the visitor's browser, so OpenStreetMap sees its address: name this in the privacy notice. [Rules](https://operations.osmfoundation.org/policies/tiles/): best effort, no guarantee, may be withdrawn; no bulk download |
| Wikipedia and Wikimedia Commons | Pictures of saved trips | none | The visitor's browser asks for the destination name and loads the picture, so Wikimedia sees its address: name this in the privacy notice. Only pictures with a known author and licence are shown, with both |
| Ticketmaster | Events | `TICKETMASTER_API_KEY`; outside `BACKEND_ENV=development` also `ROAMORA_TICKETMASTER_PERMITTED=true` | Off on a public server until you confirm that your use is allowed. The terms forbid earning money from the API without an agreement |
| Booking.com data through RapidAPI | Hotels, in chat only | `RAPIDAPI_KEY` and `ROAMORA_HOTEL_MONTHLY_LIMIT` | Off until you set a limit. The counter starts again with every restart, and some plans **charge** for further calls |
| Flights, pictures | none | none | Always "not available" |

Credits and licences: [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).

## 3. Sign-in and database

Saving chats and planning day by day need a [Supabase](https://supabase.com/docs) project and PostgreSQL. Use a new, empty development project.

1. Turn on e-mail and password sign-in with "Confirm email"; keep anonymous sign-ins off. Set the site URL to `http://localhost:3000` and the link of the
   confirmation e-mail to `{{ .SiteURL }}/auth/confirm?token_hash={{ .TokenHash }}&type=email`.
   Set the link of the reset-password e-mail to `{{ .SiteURL }}/reset-password#token_hash={{ .TokenHash }}`. Keep the `#`: browsers do not send
   what follows it to a server, so the one-time token stays out of every log. Before a public launch set up your own mail server (SMTP) there; the built-in one sends only a few e-mails.
2. Put `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` into `backend/.env` and `frontend/.env.local`. The service-role key is never used.
3. Set `MIGRATION_DATABASE_URL` (owner, only for migrations) and `DATABASE_URL` (runtime role) in `backend/.env`. Both start with `postgresql+psycopg://`
   and use TLS (`sslmode=require`). Take the direct connection or the session pooler, not the transaction pooler.
4. Create the tables:

```powershell
backend\.venv\Scripts\python.exe -m alembic -c backend\alembic.ini upgrade head
```

5. As the owner, create the runtime role. It must own no table; the application refuses a superuser, a table owner and a role that bypasses row-level security.

```sql
CREATE ROLE roamora_runtime LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION;
```

   Set its password with `\password roamora_runtime` in `psql`. Then give it exactly these rights, **again after every upgrade, downgrade or restore**:

```sql
BEGIN;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC, anon, authenticated, service_role, roamora_runtime;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM PUBLIC, anon, authenticated, service_role, roamora_runtime;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC, anon, authenticated, service_role, roamora_runtime;
GRANT USAGE ON SCHEMA public TO roamora_runtime;
GRANT SELECT, INSERT, DELETE ON profiles TO roamora_runtime;
GRANT SELECT, INSERT, UPDATE, DELETE ON conversations, trips, plans TO roamora_runtime;
GRANT SELECT, INSERT ON messages, trip_versions, plan_versions TO roamora_runtime;
GRANT SELECT ON published_facts TO roamora_runtime;
COMMIT;
```

The `REVOKE` lines are for a project that only Roamora uses. Make a backup and practise the restore before you migrate a database with real data:
`downgrade` deletes the tables of that version.

**Behind a proxy:** pass on the original host as `Host` or `X-Forwarded-Host` and set `X-Forwarded-Proto: https`. Overwrite values sent by the client, or every
sign-in fails with `ORIGIN_REJECTED`. Keep the query of `/auth/confirm` out of the access log, because it holds a one-time token.

## 4. V2 assistant (optional)

The model service runs in its own Python environment on the same computer. Install it and start it as in the [V2 guide](../backend/fine_tuning/v2/README.md), then set
`ROAMORA_MODEL_URL=http://127.0.0.1:8765` in `backend/.env`. Without it the planner works and the assistant says that it is not available.

## 5. V1 chat model (optional)

`backend\start_backend_windows.ps1` or `backend/start_backend_wsl.sh` installs the graphics packages, downloads the base model and starts the backend with one worker.
Each worker would load its own copy of the model.

## Which package list is for what

| File in `backend/` | For |
|---|---|
| `requirements-api.txt` | The API without a model |
| `requirements-ci.txt` | Tests |
| `requirements.txt`, `constraints-runtime.txt` | The API with the V1 model |
| `requirements-evaluation.txt` | The V1 evaluation harness |
| `fine_tuning/v2/requirements-candidate.txt` | Training, evaluation and service of the V2 model, in a separate environment |
