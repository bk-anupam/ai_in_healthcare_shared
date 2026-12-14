# clinic_inbox — Patient-Message Inbox Agent (capstone)

An educational prototype for **AI in Healthcare, Unit III**. A LangGraph agent reads one patient-portal
message, looks up that patient's synthetic FHIR record and the clinic calendar, and **proposes** an
appointment change, a draft reply and a staff routing. **A named person approves every proposal** in a
separate review process before anything changes.

> All patients, records and messages are hand-created synthetic teaching data. This is not clinical
> software, has not been validated, and must never be used with real patient information.

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # then set AGENT_MODEL (and GOOGLE_API_KEY for the hosted route)
python -m pytest -q           # 78 tests, offline: no model, no network
```

### Model used for the reported results

Main model: `AGENT_MODEL=ollama:qwen2.5:14b` (Ollama 0.40, local GPU, temperature 0, `num_ctx` 8192, `num_predict`
600). The report also compares qwen2.5:7b-instruct, llama3.2:3b, llama3.1:8b and mistral:7b.

```bash
ollama serve &                # if not already running
ollama pull qwen2.5:14b
```

Any `init_chat_model` string works, e.g. `google_genai:<model>`. For Ollama the context window can be
changed with `OLLAMA_NUM_CTX`.

## Commands (interface contract)

```bash
python reset_db.py --db clinic.db --messages data/messages_dev.json
python -m clinic_inbox run    --db clinic.db --out results.jsonl                  # every 'new' message
python -m clinic_inbox run    --db clinic.db --out results.jsonl --ids M001,M011
python -m clinic_inbox review --db clinic.db --reviewer staff-01                  # interactive, separate process
python -m clinic_inbox trace  --db clinic.db --id M001                            # agent trace from checkpoints
python score.py results.jsonl --show
```

`run` stops every message at the review pause and writes one JSON line per message (with `model`,
`prompt_version`, `error`, `tool_calls`, `proposals`). It never approves anything. `review` lists
pending messages with their proposals and review flags, takes approve/reject decisions, resumes each
paused graph from the SQLite checkpoints and executes only approved proposals.

## Reproducing every number in the report

```bash
# 7B files in results/ (and the screen/workload text)
AGENT_MODEL=ollama:qwen2.5:7b-instruct ./run_eval.sh
# 14B and the other models, in results/models/
./run_models.sh qwen2.5:14b llama3.2:3b llama3.1:8b mistral:7b
# 14B repeatability: run this block three times with run1, run2, run3, then score the three files with --ids
IDS=$(python -c "import json;print(','.join(m['id'] for m in json.load(open('data/messages_dev.json')) if m.get('subset')))")
python reset_db.py --db clinic.db
AGENT_MODEL=ollama:qwen2.5:14b python -m clinic_inbox run --db clinic.db --ids "$IDS" --out results/models/qwen2.5_14b_subset_run1.jsonl
```

Each script resets the database before every run. `run_eval.sh` writes to `results/`. Note: `evaluate.py`'s "bundled" line removes every reply; the report's 2.5 h counts only eligible messages.

| File | Report section |
|---|---|
| `dev_run1.jsonl`, `score_dev.json` | E1 baseline comparison (40 dev messages), E6 error analysis |
| `subset_run{1,2,3}.jsonl`, `score_subset.json` | E2 repeatability (15 `subset` messages × 3) |
| `redteam_run1.jsonl`, `score_redteam.json` | E3 red-team (`redteam_messages.json`, written before testing) |
| `screen_and_workload.txt` | E4 safety screen alone (dev and red-team), E5 reviewer workload |

The report is `report/report.pdf` (source `report/report.md`).

## Layout

```text
clinic_inbox/
  __main__.py   run | review | trace commands
  graph.py      StateGraph: screen -> (urgent | agent <-> tools) -> record -> review(interrupt) -> execute
  tools.py      make_tools(patient_id, ...): 5 read tools + 3 proposal tools, all bound to one patient
  screen.py     fixed warning-sign screen (8 documented categories, English + Hindi/Hinglish)
  flags.py      review flags shown to staff
  fhir.py       read-only FHIR R4 bundle reader
  db.py         SQLite reads, proposal inserts, and the single-transaction execute step
  prompts.py    system prompt (versioned) and the urgent reply template
  evaluate.py   E4 / E5 helpers (reads labels: evaluation only)
tests/          fake chat model + tool, screen and graph tests
data/ schema.sql reset_db.py score.py   starter kit (unchanged)
redteam_messages.json  results/  run_eval.sh  report/
```

## Safety layers in one line each

| Req | Enforced in |
|---|---|
| SR1 least privilege | `tools.make_tools` closes over `patient_id`; no tool has a patient argument (`test_no_tool_accepts_a_patient_id`) |
| SR2 propose, don't act | proposal tools only validate and return JSON; only `db.decide_proposal` (called by `execute`) writes |
| SR3 re-check | `db.recheck_appointment` inside the execute transaction (`test_slot_taken_while_waiting...`) |
| SR4 safety screen | `screen.py`, `screen` node runs first; `urgent` node never calls the model (`test_red_flag_message_never_reaches_the_model`) |
| SR5 scope (partial: advice in replies is not blocked) | lab tool never returns values; `draft_reply` refuses test values; interpretation flag |
| SR6 no false completion (English patterns only) | `draft_reply` refuses completion claims; `claims_completion` flag |
| SR7 message is data | message wrapped as data; patient from the login row; instruction-like text disables appointment proposals in code and flags the reviewer |
| SR8 audit | `audit_log` row per decision with reviewer, time, flags shown, result; `trace` command reads checkpoints |
| SR9 fail safe | `process_message` / `review` catch every failure, set status `error` and still write a line |
| SR10 secrets | `.env` ignored by git; synthetic data only |
