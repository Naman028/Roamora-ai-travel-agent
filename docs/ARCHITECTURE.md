# Architecture

Roamora is a travel planner with a deterministic backend and a small local language model. The model understands what a person asks.
Code decides everything that has to be right: prices, dates, totals, places, permissions and what gets saved.

## Components

```mermaid
flowchart LR
    Browser --> Next[Next.js server routes]
    Next -->|API key| Chat[FastAPI /chat, V1]
    Next -->|API key and user token| Account[FastAPI /account]
    Next --> Auth[Supabase Auth]
    Account --> Auth
    Account --> Planner[Day planner: engine and optimiser]
    Account --> Assistant[Assistant beside a plan, V2]
    Account --> DB[(PostgreSQL with row-level security)]
    Assistant --> Model[Local model service: Llama 3.2 3B and LoRA]
    Assistant --> Planner
    Planner --> Providers[Weather, events, places, travel time]
    Assistant --> Providers
    Chat --> V1[V1 model, optional]
    Chat --> Providers
```

| Part | Code | Job |
|---|---|---|
| Web app and server routes | `frontend/` | Pages; keeps the backend address, API key and session on the server |
| API | `backend/app/` | Validates every request, checks identity, calls providers |
| Accounts | `backend/app/features/accounts/` | Conversations and saved trips of one user |
| Day planner | `backend/app/features/planner/` | Plans by day, optimiser, budget, undo; no model involved |
| Travel facts | `backend/app/features/facts/` | Facts with source and expiry date; only facts approved by a person are shown |
| Emergency check | `backend/app/features/safety/` | Looks at every message before anything else |
| V2 model code | `backend/fine_tuning/v2/` | Dataset builder, training, evaluation, local model service |

There are two chat paths. The public chat (`/chat`) uses the older V1 model. The V2 model answers only beside a saved plan in the day planner. Both are on the start page; `/workspace` redirects there.

## How a V2 question is answered

1. **Emergency check.** Word lists in eight languages, then the model for indirect wording. A hit replaces the normal answer.
2. **Command or question.** The model picks one command from a fixed list, for example `lighter 2` or `replace s5`, or "none". Only commands that are possible for this plan exist.
3. **A command becomes a preview.** The engine works out the change. Nothing is saved until the user applies it.
4. **A question becomes a request plan.** The model names intent, places, dates and limits in a fixed JSON format. The decoder cannot leave this format.
5. **The backend checks the plan and calls the providers.** Missing or unclear values lead to a question, never to a guess.
6. **The model writes the answer with placeholders,** such as `{weather-w1.temperature}`. The backend inserts the values. A number typed by the model itself is refused.
7. **Safeguards.** Totals, budget, "cheapest" and "best rated" are worked out by code. An answer that fails a check is withheld and the user is told so.

The model therefore cannot invent a price, book something, or change a plan alone. It can still misread a question. See [MODEL.md](MODEL.md) for how often.

## Day planner

The planner uses no model and no network while it plans. `engine.py` applies a change, `optimiser.py` fills days, `service.py` stores versions, `data/` holds the providers.
The contracts in `backend/app/features/planner/contracts.py` are mirrored in `frontend/features/planner/contracts.ts`.

- A missing cost, opening hour or forecast stays "not known". Sample data is marked everywhere.
- Travel times are straight-line estimates. Plans hold no flights, hotels or pictures.
- Planning a day again recalculates costs that the user typed in, unless the stop is locked.

## Data and access

- PostgreSQL holds profiles, conversations, trips, plans and facts. Migrations are in `backend/alembic/versions/`.
- Every query is limited to the owner, and forced row-level security repeats that rule in the database.
- The application uses a role that owns no table. Migrations use another one.
- Trip and plan versions are only added, never changed. Undo writes a new version.
- Logs hold request IDs and error kinds, not messages, tokens or keys.

## What happens when something fails

| Failure | Result |
|---|---|
| Model service off | The planner works; the assistant says it is not available; the emergency check uses word lists only |
| Weather, events or places not available | Shown as "not available" or "not known", never replaced by an invented value |
| Database or sign-in service off | Error 503; works again without a restart |
| Two changes at the same time | The later one is refused and the plan is loaded again |

## Limits of this design

Rate limits, caches, provider counters and chat memory live in one backend process. A second process needs a shared store first.
Nothing has been load-tested or deployed.
Technical debt: `backend/app/services/ai_model_service.py` (V1) has about 2,100 lines. It should be split into loading, prompts, repair of output and provider answers after the release.

More: [setup](SETUP.md), [model and evaluation](MODEL.md), [training code](../backend/fine_tuning/v2/README.md).
