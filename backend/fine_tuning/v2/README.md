# V2 model: dataset, training, evaluation

Results, data provenance and limits are in [docs/MODEL.md](../../../docs/MODEL.md). This page is about running the code.

## What is here

| Files | Purpose |
|---|---|
| `candidate_contracts.py`, `candidate_data/contracts.py` | Fixed JSON formats of the two model tasks: request plan and grounded answer |
| `candidate_data/` | Builds the dataset: scenarios, checks, coverage, independent audit, approval |
| `train.py`, `candidate_security.py` | QLoRA training with hash checks, a preflight and a package audit |
| `candidate_evaluation.py`, `corrected_scoring.py` | Runs a model on the development set and scores it |
| `constrained_decoding.py`, `safeguards.py` | Keeps output in the format; backend checks after the model |
| `live.py`, `direct_answers.py`, `topic_model.py`, `plan_model.py`, `danger_model.py` | Answers questions, picks planner commands, second look for emergencies |
| `engine_client.py` | Client of the model server; keeps every output in its format |
| `behaviour_eval.py`, `topic_eval.py`, `fluent_review.py` | Behaviour checks and a review page for people |

## What is not here

The full training texts, datasets, trained adapters, evaluation outputs, reviews and travel facts are not public.
`candidate_data/sample_texts.py` has a few newly written examples instead, so builder, prompts, decoder and safeguards can be read and tested.
`prepare build` refuses to make a dataset from the samples, because it would be far too small for training.
The final test is locked. Neither its questions nor the script that holds them are public.

## Environment

Windows or Linux, Python 3.13, an NVIDIA card with 8 GB. Separate from the backend environment:

```powershell
py -3.13 -m venv .venv-model
.venv-model\Scripts\python.exe -m pip install torch==2.14.0+cu126 --index-url https://download.pytorch.org/whl/cu126
.venv-model\Scripts\python.exe -m pip install -r backend/fine_tuning/v2/requirements-candidate.txt --extra-index-url https://download.pytorch.org/whl/cu126
```

Run-004 was trained and measured with transformers 5.16.1, accelerate 1.14.0 and datasets 5.0.1. The file names newer versions because of known security
gaps in the old ones. The newer set resolves and has no known gaps. A short check with transformers 5.25.1 and accelerate 1.16.0 gave 13 of 14 outputs of run-004 unchanged;
no training and no full evaluation has been repeated with it. Models are loaded with `use_kernels=False`, because newer versions would otherwise download extra code.

You also need a local copy of the base model `unsloth/Llama-3.2-3B-Instruct-unsloth-bnb-4bit` at revision `19846d3f624f3eb96f3bdd275620c6bc7e21e1f8`.

## Commands

From the repository root, with your own dataset texts and folders:

```text
python -m backend.fine_tuning.v2.candidate_data.prepare build --output-dir <new dataset> --tokenizer-dir <base model>
python -m backend.fine_tuning.v2.candidate_data.prepare approve --release <dataset> --reviewer "<name>" --run-id run-005
python -m backend.fine_tuning.v2.train --config <run>/config.json --model-snapshot <base model> --mode preflight
python -m backend.fine_tuning.v2.train --config <run>/config.json --model-snapshot <base model> --mode train
python -m backend.fine_tuning.v2.candidate_evaluation --model-snapshot <base model> --dataset <dataset> --candidate <adapter> --constrained --neutral-ids --output <new folder>
python -m backend.fine_tuning.v2.corrected_scoring --evaluation <folder> --dataset <dataset> --safeguards --output <new file>
python -m backend.fine_tuning.v2.behaviour_eval --set development --output <new file>
```

- `behaviour_eval`, `topic_eval` and `fact_eval` measure the running model server (`ROAMORA_MODEL_URL`), the same one the application uses.
- `approve` is a decision of a person after reading `review-sheet.md`. Training refuses a dataset without it.
- Use `--base-model` instead of `--candidate` to measure the model without fine-tuning.
- Always use `--neutral-ids` for a new score. Without it the request ID names the language and helps the model.
- For scores after the safeguards, run `candidate_evaluation` a second time with `--earlier-turns` and pass that folder to `corrected_scoring --earlier-turns`.

## The model file for the application

`llama-server` needs one GGUF file with the adapter merged into the base model:

1. Merge the adapter into the **16-bit** base model `unsloth/Llama-3.2-3B-Instruct` (revision `006f5dcd1393c3add266de40994ba96225e9689d`), not into the 4-bit one it was trained on (`merge_and_unload` of PEFT, then `save_pretrained`).
2. `python convert_hf_to_gguf.py <merged> --outtype bf16 --outfile run-004-bf16.gguf` (llama.cpp)
3. `llama-quantize run-004-bf16.gguf run-004-q8_0.gguf Q8_0`

Use 8 bit. On the 272 development outputs 8 bit gave 7 to 9 wrong answers after the backend checks, 4 bit gave 26 ([MODEL.md](../../../docs/MODEL.md)). The file in use was made with
own scripts that do the same steps with less memory, so steps 1 and 2 are the usual way but were not run here exactly like this.
A separate calculation from the base model and the adapter gave every weight of that file bit for bit, and its tokenizer gives the same tokens as the one used in training.
Before a new file goes into use, run the checks above and compare.
