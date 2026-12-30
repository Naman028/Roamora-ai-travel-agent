# Model and evaluation

State: 30 December 2026. Status of the V2 model: **experimental**. No version is approved for production.

Read this first: all scores below come from synthetic development questions. They compare versions with each other. They are **not** the accuracy a real user would see.

## The model

| | |
|---|---|
| Base model | [Llama 3.2 3B Instruct](https://huggingface.co/meta-llama/Llama-3.2-3B-Instruct) by Meta, used as `unsloth/Llama-3.2-3B-Instruct-unsloth-bnb-4bit`, revision `19846d3f` |
| Fine-tuning | QLoRA: the base stays unchanged, a small LoRA adapter is trained (rank 16, alpha 32, seven projection layers, no dropout) |
| Quantisation | 4 bit with bitsandbytes, for training and use |
| Training of run-004 | 2,080 examples, 1 epoch, 260 steps, learning rate 2e-4, about 63 minutes on a laptop RTX 4060 with 8 GB |
| Loss | training 0.181, validation 0.234 |
| Languages | English, German, French, Italian, Portuguese, Spanish, Hindi, Thai |
| Licence | Llama 3.2 Community License. **Built with Llama** |

The model has two jobs. It turns a message into a **request plan** in a fixed JSON format, and it writes a **grounded answer** that refers to provider values by name.
Output is constrained while it is written: it cannot leave the format or name a hotel that no provider returned.

The rest is ordinary code: provider calls, prices, totals, budget checks, dates, places and storage. See [ARCHITECTURE.md](ARCHITECTURE.md).

The older V1 adapter, used by the public chat, is a separate model and is not covered here.

## Training data

- The texts are **synthetic and AI-generated**. Scenarios, provider data and correct results were built by code; the wording in all eight languages was written by AI systems.
  The source records carry this label too. They contain no real user messages.
- Automatic checks passed for all records: format, rules, no known test question in the training data. The dataset was approved for one experimental run as **unreviewed**.
- **No fluent speaker has reviewed the training texts.** One person has read English answers of the model and reported faults, which led to more backend checks.
- The training and development sets were written the same way and by the same source. They resemble each other more than real questions would.
- The data is not public. `backend/fine_tuning/v2/candidate_data/sample_texts.py` shows the format with new examples.

## Comparison with the untrained base model

Conditions, the same for all three: the 272 development outputs (34 per language, 160 request plans and 112 answers), same prompts, same constrained output, greedy decoding,
same computer, same scoring code, same backend checks, **neutral request IDs**.

| | Right before backend checks | Finished after backend checks | Safely refused | Wrong |
|---|---|---|---|---|
| Base model, no fine-tuning | 24 (9%) | 26 (10%) | 7 (3%) | 239 (88%) |
| Run-003, 384 training examples | 150 (55%) | 142 (52%) | 12 (4%) | 118 (43%) |
| **Run-004, 2,080 training examples** | **208 (76%)** | **241 (89%)** | **15 (6%)** | **16 (6%)** |

- **Finished** means the right request, right answer, right question back, or a right "no data available" where the provider had none.
- **Safely refused** means the backend withheld an answer it could not verify. That is safe, but the question stays unanswered, so it is not counted as finished.
- "Finished" is the result of the whole system, not of the model alone: the backend repairs some outputs and answers some cases itself, for example an unknown price.
  Of the 26 finished cases of the base model, 20 are such "no data available" replies.
- The base model got the same instructions but had never seen this private format. The numbers show what fine-tuning adds for **this** task. They do not say that Llama 3.2 is poor in general.

Run-004 per language, 34 outputs each:

| | en | de | fr | it | pt | es | hi | th |
|---|---|---|---|---|---|---|---|---|
| Right before backend checks | 30 | 30 | 31 | 29 | 22 | 26 | 22 | 18 |
| Finished after backend checks | 31 | 32 | 32 | 31 | 30 | 31 | 24 | 30 |

## What is wrong with these numbers

1. **The language leaked.** The request IDs of the development set contain the language, for example `-de-`. The model learned to read it there. With the original IDs
   run-004 scored 238 of 272 without backend checks; with neutral IDs 208 (76%). Real requests have neutral IDs, so only the second number counts. It is used above for all models.
   The leak is still in the training data of run-004, so its weakness in choosing the language remains. The backend now also reads the language from the message.
2. **The development set was used for development.** It selected the best checkpoint. The scoring rules were corrected after reading outputs, and the backend checks were improved with these examples in view.
   Such scores are usually too high.
3. **The questions are synthetic** and come from the same source as the training data.
4. **34 outputs per language are few.** Differences of a few points between languages mean little.
5. **A right plan is not a right trip.** The score does not judge whether the wording is good or the advice useful.

## Other development checks

| Check | Result | Seen before? |
|---|---|---|
| Recognising the topic of a fact question | 166 of 179 (93%) | first run on new questions, but written during development |
| Picking a planner command, 37 requests in 8 languages | 29 right at first, 32 after one change of the instructions | the set is now seen |
| Indirect calls for help, two sets | word lists alone 34 of 105 and 53 of 73; with the model 104 of 105 and 72 of 73 | first run; limit value chosen on another set |
| Harmless messages wrongly treated as emergencies, same two sets | 7 of 98 | same |

The emergency check is a safety net. No fluent speaker has checked its texts, and without the model service only the word lists work.

## Speed and memory

Measured on 30 December 2026 on one laptop (RTX 4060, 8 GB, on mains power). Other computers will differ. One request runs at a time; others wait.

| Run-004 | |
|---|---|
| Start: load packages, load the model, first answer | about 4 s + 7 s + 2 s |
| Picking a planner command | 0.4 s median |
| Recognising the topic of a question | 0.7 s median |
| Request plan, 160 outputs | 5.4 s median, 7.0 s p95, 7.8 s p99 |
| Grounded answer written by the model, 112 outputs | 6.6 s median, 36 s p95 (long answers), 40 s p99 |
| Writing speed | 9 to 10 tokens per second; first token after 0.1 to 0.3 s |
| Complete answer with live weather and events, 10 questions | 6.3 s median, 8.3 s longest; about 0.1 s of it outside the model |
| Topic requests at the same time: 1, 2, 4, 8 | 0.7, 1.4, 2.7, 4.7 s median; 1.3 to 1.4 per second in total |
| Graphics memory | 2.4 GB loaded, 2.9 GB peak |
| Main memory | 1.0 GB after loading, 3.3 GB peak while loading |
| 120 requests in a row | no growth in main or graphics memory |

The model writes a plan of 50 to 60 tokens before anything else happens, and that takes the six seconds. Weather, city search and events answered in 0.1 to 0.3 s.
The model service keeps the fixed start of each instruction in memory. That halves the short requests and changes long ones by only a few percent.
Outputs can differ slightly after such changes: 247 of 272 development outputs stayed identical, three checks became right and one wrong.

The V1 model needs 6.6 GB of graphics memory, loads in 54 s and writes about 12 to 14 tokens per second. Both models do not fit on this card together.

## The final test

A separate final test exists and is **locked**. It has not been run, its questions are not public, and nothing here is a result of it. It may be used once, after model, backend and settings are frozen.
It was written by the same source as the training data, so questions from independent people are needed as well.

## Not suitable for

Medical, legal, visa or safety advice; booking or payment; use without the backend checks; unattended use by the public.
