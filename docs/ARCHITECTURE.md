# Architecture

Roamora is a travel planner with a deterministic backend and a small local language model. The model understands what a person asks.
Code decides everything that has to be right: prices, dates, totals, places, permissions and what gets saved.

## Components

```mermaid
flowchart LR
    Browser --> Next[Next.js server routes]
    Next -->|API key| Chat[FastAPI /chat]
    Next -->|API key and user token| Account[FastAPI /account]
    Next --> Auth[Supabase Auth]
    Account --> Auth
    Account --> Planner[Day planner: engine and optimiser]
    Account --> Assistant[Assistant beside a plan]
    Account --> Turn
    Account --> DB[(PostgreSQL with row-level security)]
    Assistant --> Model[llama-server: Llama 3.2 3B, run-004]
    Assistant --> Planner
    Planner --> Providers[Weather, events, places, travel time]
    Assistant --> Providers
    Chat --> Turn[Chat turn]
    Turn --> Model
    Turn --> Planner
    Turn --> Providers
    Chat -.->|only if allowed by a setting| V1[V1 model, older version]
```

| Part | Code | Job |
|---|---|---|
| Web app and server routes | `frontend/` | Pages; keeps the backend address, API key and session on the server |
| API | `backend/app/` | Validates every request, checks identity, calls providers |
| Accounts | `backend/app/features/accounts/` | Conversations and saved trips of one user |
| Day planner | `backend/app/features/planner/` | Plans by day, optimiser, budget, undo; no model involved |
| Chat | `backend/app/features/chat/` | One message: reads it with the model, then plans, looks up and changes trips with code |
| Travel facts | `backend/app/features/facts/` | Facts with source and expiry date; only facts approved by a person are shown |
| Emergency check | `backend/app/features/safety/` | Looks at every message before anything else |
| V2 model code | `backend/fine_tuning/v2/` | Dataset builder, training, evaluation, prompts, safeguards, client of the model server |

One model serves the chat and the assistant beside a saved plan. The older V1 model answers the chat only if the operator sets `ROAMORA_ALLOW_V1=true` and no model server (`ROAMORA_MODEL_URL`).
It is the way back if something is wrong with V2, and can be removed once V2 has proved itself in use.

## How a chat message is answered

1. **Emergency words** are checked without the model. A hit is answered at once.
2. **The model reads the message**, in up to three short calls at the same time: indirect calls for help, topic and city, and a command for the trip on screen ("undo", "rest 2").
3. **A command changes the draft** in the planner. The reply names what really changed, by comparing the two plans.
4. **Otherwise the model writes a request plan** of about 50 tokens in a fixed format: intent, city, dates, budget, what to look up. It never writes a trip, a price or a checked fact; its own words are used only as in step 6 below.
5. **The backend does the rest:** finds the city, asks back if it is unclear, loads places, plans the days, looks up weather, hotels, events and facts.

A draft without dates claims nothing about opening times or weather. A draft in the chat is kept in memory for half an hour and is not a saved plan.

### Answers in parts

A client that accepts `application/x-ndjson` gets one JSON object per line: `step` when real work starts, `part` with everything checked so far, and one `done` or `error`.
A part is a complete, valid answer and replaces the one before it, so nothing has to be joined or taken back. Free text of the model is never sent while it is being written.
The web server checks every line again (`chat-stream.ts`). In a saved chat `done` comes after the answer is stored. If the reader leaves, the lookup stops; a part whose rest never arrives is removed.

## How the assistant beside a plan works

1. **Emergency check.** Word lists in eight languages, then the model for indirect wording. A hit replaces the normal answer.
2. **Command or question.** The model picks one command from a fixed list, for example `lighter 2` or `replace s5`, or "none". Only commands that are possible for this plan exist.
3. **A command becomes a preview.** The engine works out the change. Nothing is saved until the user applies it.
4. **A question becomes a request plan.** The model names intent, places, dates and limits in a fixed JSON format. The decoder cannot leave this format.
5. **The backend checks the plan and calls the providers.** Missing or unclear values lead to a question, never to a guess.
6. **The backend writes the answer** from the values it looked up. The model's own words are used only for greetings, questions back and general advice without numbers.
7. **Safeguards.** Totals, budget, "cheapest" and "best rated" are worked out by code. An answer that fails a check is withheld and the user is told so.

The model therefore cannot invent a price, book something, or change a plan alone. It can still misread a question. See [MODEL.md](MODEL.md) for how often.

## Answers as components

`frontend/features/answers` turns a checked answer into components. No model takes part, so it adds no model call.

1. The answer passes its strict schema (`chat-contracts.ts` for the chat, `planner/contracts.ts` beside a plan).
2. `blocks.ts` chooses the blocks with fixed rules from the kind of question and the data that is there. Hotels, flights and events count only when a provider returned them. Prices, times and "free entry" that the model wrote into an activity are removed.
3. `answer.tsx` has one component for each kind of block. A block that breaks disappears; the text of the answer stays complete.

A new component needs a type and a rule in `blocks.ts`, an entry in `answer.tsx`, and its texts in eight languages in `labels.ts`. Blocks are plain JSON and stand alone, so they appear one after the other when an answer arrives in parts.

Components only change what is on the page, fill the question field or open the map. A saved plan still changes only through the preview and the operations of the planner.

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
| Model server off, slow or refusing the key | The planner works; chat and assistant say they are not available, V1 never steps in; the emergency check uses word lists only |
| No model set up | The same. Outside `BACKEND_ENV=development` `/ready` also answers 503 |
| More than 24 model calls wait (about eight chats) | The next one is refused at once and may try again |
| Weather, events or places not available | Shown as "not available" or "not known", never replaced by an invented value |
| Database or sign-in service off | Error 503; works again without a restart |
| Two changes at the same time | The later one is refused and the plan is loaded again |

## Limits of this design

Rate limits, caches, provider counters and chat memory live in one backend process. A second process needs a shared store first.
Nothing has been load-tested or deployed.
Technical debt: `backend/app/services/ai_model_service.py` (V1) has about 2,100 lines. It should be split into loading, prompts, repair of output and provider answers after the release.

More: [setup](SETUP.md), [model and evaluation](MODEL.md), [training code](../backend/fine_tuning/v2/README.md).
