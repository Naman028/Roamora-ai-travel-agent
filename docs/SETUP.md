# Setup

Everything runs on one computer. All commands start in the repository root unless a line says otherwise. You need Python 3.13.2 and Node.js 22.

## 1. Backend and web app

Follow the first two steps of the [README](../README.md#setup). Important settings in `backend/.env`:

| Setting | Meaning |
|---|---|
| `BACKEND_ENV` | Only `development` allows a missing API key, demo answers and `/docs`. Every other value, an unset one too, is treated as production |
| `BACKEND_API_KEY` | The same value in `backend/.env` and `frontend/.env.local` |
| `BACKEND_PRELOAD_MODEL` | `none`, `base` or `fine_tuned`: the V1 chat model that is loaded at the start. Used only when V1 answers the chat |
| `ROAMORA_ALLOW_V1` | `true`: the older V1 model answers the chat while `ROAMORA_MODEL_URL` is empty. Off by default, and without effect when a model server is set |
| `BACKEND_GENERATION_TIMEOUT_SECONDS`, `BACKEND_RATE_LIMIT_PER_MINUTE`, `VISITOR_RATE_LIMIT_PER_MINUTE` | Limits of the public chat: for all visitors together, and for one visitor (20 a minute, 4 at the same time). Visitors are told apart by the last address in `X-Forwarded-For`, so a public server needs a proxy that adds it |
| `ROAMORA_OPERATOR` (in `frontend/.env.local`) | Name, address and e-mail of whoever runs the website, shown on `/privacy`. Empty: the page says that this is a test version |

`GET /health` says that the process runs. `GET /ready` returns 503 until the start is finished and the configuration is valid; outside `BACKEND_ENV=development`
that includes a model for the chat. Its field `chat` says what is set up: `v2` (model server), `v1` or `off`. Neither address calls a model or a provider, so `ready` does not prove that the model server runs.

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

## 4. V2 model for the chat and the assistant

The model runs in `llama-server` of [llama.cpp](https://github.com/ggml-org/llama.cpp) on the same computer. It needs no Python packages. You need an NVIDIA card with 4 GB of free
memory and the merged model as a GGUF file with 8 bit; how to make one is in the [V2 guide](../backend/fine_tuning/v2/README.md#the-model-file-for-the-application).

```powershell
$env:LLAMA_API_KEY = "<a long random value>"
llama-server -m run-004-q8_0.gguf --host 127.0.0.1 --port 8765 -ngl 99 -c 8192 -np 6 --kv-unified -ctk q8_0 -ctv q8_0 --cache-ram 0 --no-ui --spec-type ngram-mod --spec-ngram-mod-n-match 6 --spec-ngram-mod-n-min 4 --spec-ngram-mod-n-max 16
```

Set `ROAMORA_MODEL_URL=http://127.0.0.1:8765` and the same key as `ROAMORA_MODEL_KEY` in `backend/.env`. The backend accepts only an address on its own computer
and does not start with another one.
These settings were measured with the `llama-server` that comes with Ollama 0.40.25. Another version should first pass the checks in the V2 guide.

Without the model the planner still works; chat and assistant say that they are not available. V1 never steps in for a model server that is set but does not answer.

## 5. V1 chat model (older version, optional)

Answers the chat only with `ROAMORA_ALLOW_V1=true` and an empty `ROAMORA_MODEL_URL`. It is weaker than V2: it remembers nothing between two messages, has no answers in parts
and no model check for indirect calls for help. The log then says `chat_model=v1` at the start. `backend\start_backend_windows.ps1` or `backend/start_backend_wsl.sh` installs the graphics packages, downloads the base model and starts the backend with one worker.
Each worker would load its own copy of the model.

## Which package list is for what

| File in `backend/` | For |
|---|---|
| `requirements-api.txt` | The API without a model |
| `requirements-ci.txt` | Tests |
| `requirements.txt`, `constraints-runtime.txt` | The API with the V1 model |
| `requirements-evaluation.txt` | The V1 evaluation harness |
| `fine_tuning/v2/requirements-candidate.txt` | Training and evaluation of the V2 model, in a separate environment |
