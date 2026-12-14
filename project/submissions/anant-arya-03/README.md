# ClinicDesk patient inbox

ClinicDesk helps a staff member answer two questions about a fictional patient message: **Who should handle this, and what needs to happen next?** For “Please cancel my appointment on Tuesday,” it can suggest a front desk task, a particular booking to cancel and a reply. The booking stays in place while those three suggestions wait for review. Staff decide on each one separately.

**Start here** · [See the demo](#watch-the-demo) · [Run it locally](#set-up) · [Download the plain-English study guide](ClinicDesk-study-report.pdf)

| If you want to understand… | Open this section |
| --- | --- |
| Which part is the AI and where the data lives | [System architecture](#system-architecture) |
| Why some messages skip the model | [How a message becomes a proposal](#how-a-message-becomes-a-proposal) |
| What the assistant can do for each team | [Routing and tool permissions](#routing-and-tool-permissions) |
| What happens when someone clicks Save review | [The review journey](#the-review-journey) |
| What survives a restart or calendar conflict | [Data and recovery](#data-and-recovery) |
| What the evaluation numbers actually measure | [Results on the fictional inbox](#results-on-the-fictional-inbox) |

## Watch the demo

The [51-second walkthrough](docs/demo/Clinicdesk-demo.mp4) follows two messages through the staff inbox. A reviewer approves an urgent route and reply for M026, then approves the appointment cancellation and rejects the draft reply for M002. The [saved review](docs/demo/Clinicdesk-review-result.jpg) shows the outcome. A [second review example](docs/demo/staff-review.jpg) shows a different decision on the cancellation.

<details>
<summary><strong>View the saved browser review</strong></summary>

![Staff inbox showing the original M002 request and the individual routing, cancellation and reply outcomes](docs/demo/Clinicdesk-review-result.jpg)

</details>

## System architecture

The staff browser and the command line are two ways into the same workflow. The browser sends requests to a local Python server. The command line calls the workflow directly. Both use the same planning rules, review pause and database execution code.

```mermaid
flowchart TD
    B["Staff browser · HTML, CSS, JavaScript"] -->|Local HTTP| W["Python web server"]
    W -->|Prepare or review| G["LangGraph workflow"]
    C["Command line · run or review"] --> G
    W -->|Read inbox and review history| D[("SQLite clinic database")]
    G -->|Model path only| M["LangChain model adapter"]
    M <-->|Local model requests| O["Ollama running Qwen 2.5 7B"]
    G -->|Run an allowed function| T["Patient-specific tools"]
    T -->|Read clinical facts| F["Fictional FHIR record file"]
    T -->|Read bookings and slots| D
    G -->|Save progress, proposals and reviewed actions| D
```

| Component | What it contributes | Where to look |
| --- | --- | --- |
| Browser | HTML lays out the inbox, CSS styles it, and JavaScript handles search, filters and actions. After a saved change, the browser reads the latest state from the server. | [Frontend files](clinic_inbox/static/) |
| Python server | Serves the page and the JSON API from the same local address. It validates review requests and returns the original message, proposed items, flags and outcomes. | [Web server](clinic_inbox/web.py) |
| LangGraph | Chooses the next step, pauses at review and resumes the saved message when a decision arrives. The message ID identifies the saved workflow. | [Workflow](clinic_inbox/graph.py) |
| LangChain, Ollama and Qwen | LangChain tells the model which tools are available. Ollama runs Qwen locally. Qwen interprets wording and requests a tool by name with inputs. Python checks and runs that request. | [Configuration and dependencies](requirements.txt) |
| FHIR record file | FHIR is a standard format for health records. The project reads fictional patient details, test status and active medication orders from a local file. | [Record reader](clinic_inbox/record.py) |
| SQLite | Keeps the editable calendar, inbox and decision history. LangGraph also saves its checkpoints here so a later process can continue a review. | [Database schema](schema.sql) |

## How a message becomes a proposal

```mermaid
flowchart TD
    A["Load message, portal patient ID and sent date"] --> S{"Fixed warning phrase matches?"}
    S -->|Yes| U["Prepare urgent nurse route and fixed reply"]
    S -->|No| M["Ask model for a staff route first"]
    M --> Q{"Which queue?"}
    Q -->|Urgent nurse| U
    Q -->|Admin| R["Complete and save proposals"]
    Q -->|Front desk, nurse or clinician| P["Return relevant patient facts to model"]
    P --> T["Allow queue-specific lookups or a proposed action"]
    T -->|More lookup work| P
    T -->|Plan complete| R
    U --> R
    R --> H["Pause for a named reviewer"]
    M -.->|Invalid request or model failure| E["Needs attention"]
    T -.->|Invalid plan or step limit| E
```

**Read the arrows using M002.** The message was sent on Friday, 6 November 2026. The workflow uses the sent date to interpret “Tuesday.” The fixed check finds no warning phrase. Qwen proposes the front desk. The routing tool returns the patient's bookings, and the model selects A02. Python checks the proposed cancellation, remembers the original slot and adds the standard front desk reply. The complete plan now waits for staff.

<details>
<summary><strong>Follow M026 instead. Why are there zero model calls?</strong></summary>

The fictional patient writes, “I've had chest pain since this morning and it's spreading to my left arm.” The fixed check matches “chest pain” before a model is initialized. Code prepares exactly two suggestions, an urgent nurse route and a fixed urgent reply. Both carry the safety-screen flag. A reviewer still sees the original words and decides on both items. An approved route creates a local queue entry. The prototype has no emergency dispatch or patient delivery channel.

</details>

<details>
<summary><strong>What if the fixed check misses an urgent message?</strong></summary>

The model path can also select urgent nurse. In challenge R004, the fixed patterns missed Spanish wording about breathing difficulty. The model selected urgent nurse, and code supplied the urgent priority and standard reply. The reverse error is possible too. M032 denied a chest symptom in a billing message and still matched a warning phrase. These examples explain why staff see the original text alongside the route.

</details>

## Routing and tool permissions

The first model step exposes only `route_to_staff`. In early development runs the model sometimes drafted a reply before choosing a team. Choosing the route first gives every complete plan an owner and narrows the tools available next.

| Proposed team | Typical request | What becomes available after routing |
| --- | --- | --- |
| Front desk | Booking, rescheduling, cancellation or clarification | The routing response includes this patient's bookings. The model can read their summary or appointments, search free slots and propose one appointment change. |
| Nurse | A test status or general nursing question | The routing response includes the patient's test information. A reply may name a verified test and report whether its result is available or pending. Numeric results stay out of the reply. |
| Clinician | Medication request or treatment decision | The routing response includes active medications. The workflow can prepare a standard reply for review. A prescription requires a separate clinical process. |
| Admin | Forms, documents or office information | The workflow completes the route with the standard admin reply. |
| Urgent nurse | A possible warning sign | The workflow keeps the urgent route and fixed urgent reply. Staff see these first among pending reviews. |

**Why a tool needs a patient ID.** Python binds the tools to the ID on the portal message before the model uses them. If a patient asks about a neighbour, naming that person in the text cannot change which record the lookup reads. An unexpected tool or argument stops the plan. The workflow also limits how many steps one message can take.

**Why the replies sound similar.** Python supplies queue-specific wording and fills a default reply if the plan has none. That keeps the draft within the project's scope. A template can still be irrelevant: in M018 the patient asked for medication, but the model chose the nurse queue and selected a lab record. The record belonged to the patient and still answered the wrong question.

## The review journey

The reviewer can accept the route and reject the reply, or keep the booking while approving the other items. The browser sends the reviewer name and one decision for every pending proposal together.

```mermaid
sequenceDiagram
    actor Staff
    participant UI as Browser
    participant API as Python server
    participant G as Saved workflow
    participant DB as SQLite
    Staff->>UI: Open or refresh the inbox
    UI->>API: GET /api/inbox
    API->>DB: Read message, proposals and outcomes
    API-->>UI: Display current review state
    Staff->>UI: Read message, choose outcomes and enter name
    UI->>API: POST /api/messages/M002/review
    API->>G: Validate choices and resume M002
    G->>DB: Recheck calendar and write decisions in one transaction
    DB-->>G: Commit item results and audit rows
    API-->>UI: Review saved
    UI->>API: GET /api/inbox
    API-->>UI: Show applied, rejected or failed items
```

The diagram shows saving an already prepared message. For a new message, **Prepare proposals** sends `POST /api/messages/{id}/prepare` first. **Refresh** reads the saved inbox. An incomplete review stays pending until the server receives a named decision for every item.

<details>
<summary><strong>Predict the outcome of the Tuesday cancellation</strong></summary>

Suppose the reviewer approves the front desk route and cancellation, then rejects the draft. **What changes?** The front desk gets a task. If A02 still passes the booking checks, its status becomes cancelled and its old slot becomes free. The rejected draft stays out of the outbox. All three decisions appear in the audit log. This is the outcome in the browser recording.

In the second demonstration, staff approve the route and reply but reject the cancellation. A02 stays booked and the approved draft appears in the local outbox. Compare the [browser recording outcome](docs/demo/Clinicdesk-review-result.jpg) with the [other saved review](docs/demo/staff-review.jpg).

</details>

## Data and recovery

A message can have several proposals. The message status tells staff where the review stands. Each proposal has its own outcome, so a **Reviewed** message can include a rejected draft or a failed booking.

```mermaid
stateDiagram-v2
    [*] --> new
    new --> awaiting_review : Complete plan saved
    new --> error : Preparation failed
    error --> awaiting_review : Eligible retry succeeds
    awaiting_review --> done : All decisions recorded
    done --> [*]
```

| Stored record | What it answers |
| --- | --- |
| `messages` | Who sent what and when? Which messages need preparation, review or manual follow-up? The evaluation labels stay outside these rows. |
| `proposals` | Which route, reply or appointment change did the workflow suggest? Each item points to its message and carries a source, payload, flags and status. |
| `appointments` and `slots` | Which visit belongs to which patient, and which times are free? Reset seeds the calendar from the fictional bundle. Subsequent calendar changes go to SQLite. |
| `staff_queue` and `outbox` | Which approved tasks and replies took effect? Each entry links to its proposal. The outbox holds approved text locally. |
| `audit_log` | Who decided on each item, which flags did they see and what happened? Database triggers prevent updates and deletions of audit rows. |
| LangGraph checkpoints | Where did work pause for this message? A later browser or CLI review can resume the saved workflow using the same database. |

<details>
<summary><strong>Why check the calendar twice?</strong></summary>

A 3 pm slot can be free during preparation and taken by the time staff approve it. During execution, SQLite takes a write lock before Python checks the live booking and slot. For a move, it checks the original booking and slot, new slot availability and overlapping patient appointments. If the new time has gone, the calendar item records a failed outcome and reason. Other approved items can still take effect. The transaction saves their outcomes and audit rows together.

A valid slot can also be the wrong choice. M009 asked for Monday the 16th and got a proposal for Friday the 20th. Checking availability answers “Can we book it?” Reading the message answers “Did the patient ask for it?”

</details>

<details>
<summary><strong>What happens after a restart, double submission or model error?</strong></summary>

Reopening the same database restores its saved reviews. If the workflow repeats the proposal-recording step after an interruption, it reuses existing proposal IDs. Execution recognizes a completed message. The web server also checks the message status before accepting a review. A separate SQLite lock serializes write operations across the browser and CLI.

A temporary model connection failure appears under **Needs attention** with a retry option. Once service returns, staff can retry preparation. Invalid model requests and other non-retryable failures leave the original text available for manual work. For example, M035 proposed an invented slot after a search returned no available times. Validation stopped the plan before it reached review.

</details>

## Set up

Tested with Python 3.13.11 and local Ollama. From the repository root on Linux or macOS, run

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pytest -q
python score.py --baseline-only
```

The tests use a scripted model and temporary SQLite databases. They run offline after package installation. The starter baseline scores 27/40 on the development set.

For the evaluated route, start Ollama, install the model, and set the model identifier in this shell.

```bash
ollama pull qwen2.5:7b
export AGENT_MODEL=ollama:qwen2.5:7b
```

Alternatively, copy `.env.example` to `.env` and select a provider and tool-capable model. The included provider adapters support Ollama and Google GenAI. For another LangChain provider, install its adapter and configure its provider-specific credentials. An exported `AGENT_MODEL` takes precedence over the local file. Only the Ollama route was evaluated. Check a hosted provider's data terms before submitting synthetic fixtures.

## Open the staff inbox in a browser

After setup, start the local web app from the repository root.

```bash
python -m clinic_inbox.web
```

Open **[Clinicdesk on localhost](http://127.0.0.1:8765)**. A single Python process serves the frontend and the SQLite-backed API. The first launch creates a separate synthetic database named `staff-demo.db` with 40 messages and prepares one urgent example. You can review that example immediately, even without a model. For the other unprocessed messages, start Ollama with `qwen2.5:7b` installed, or set `AGENT_MODEL` to a configured provider.

1. Choose a message in the queue. Search by patient name, message ID or wording. The three count cards filter the queue.
2. For an unprocessed message, select **Prepare proposals**. For a pending review, read the message, flags and appointment times, then choose **Approve** or **Reject** on each item.
3. Enter your reviewer name and select **Save review**. The review record shows which actions applied, which were rejected, and any calendar conflicts. Use **Show → Reviewed** to revisit earlier decisions.
4. Use **Needs attention** for preparation failures. A temporary model connection failure offers **Retry preparation** after service is restored. Other failures show the original message for manual follow-up. **Refresh** reads the latest persisted state.

To open an existing course database, run `python -m clinic_inbox.web --db clinic.db`. Use `--port 8766` if the default port is occupied. Stop the server with Ctrl+C. Restarting with the same database preserves reviews. This interface binds to loopback for use on one workstation with synthetic teaching data.

## Run and review

```bash
python reset_db.py --db clinic.db --messages data/messages_dev.json
python -m clinic_inbox run --db clinic.db --out results.jsonl
python score.py results.jsonl --show
python -m clinic_inbox review --db clinic.db --reviewer staff-01
```

`reset_db.py` replaces the named database and its checkpoints. Use a separate file for each experiment. `run` selects new messages, writes one JSONL row per processed message (including errors), and replaces the specified results file. Use a fresh filename to retain previous outputs. `--ids M001,M011` restricts a run to those IDs. To use the instructor's messages, pass their JSON file to `reset_db.py --messages`.

Review displays urgent proposals first, the original message, each proposed effect and its flags. Enter `a` to approve, `r` to reject or `q` to leave the current message pending. Choices for a message commit together after the last answer. Each audit row identifies the reviewer, decision, flags and outcome. A stale booking or unavailable slot produces a failed calendar item. Rejected routes and error messages need manual follow-up. The outbox is local SQLite storage.

## Two-message viva demonstration

```bash
python reset_db.py --db demo.db
python -m clinic_inbox run --db demo.db --out demo.jsonl --ids M002,M026
python analyze.py --trace demo.db M002
python -m clinic_inbox review --db demo.db --reviewer demo-staff
```

Run the last command in a fresh process. M026 proposes the fixed urgent route and reply with zero model calls. In the recorded local demonstration, M002 proposed cancellation of A02. Approving the route and reply and rejecting that cancellation left A02 booked. Model proposals can vary. Inspect the local decisions with

```bash
python -c "import sqlite3; c=sqlite3.connect('demo.db'); print(c.execute('SELECT proposal_id,reviewer,decision,flags_shown,result FROM audit_log ORDER BY audit_id').fetchall())"
```

## Results on the fictional inbox

The development set contains 40 messages with expected staff teams. The keyword baseline uses simple word matching. The evaluated workflow adds the warning screen, model routing and tool checks. Both were scored against the same labels.

```mermaid
pie showData
    title Routing outcomes for 40 development messages
    "Expected queue" : 30
    "Different queue" : 8
    "Preparation error" : 2
```

| Question | Recorded result | How to read it |
| --- | --- | --- |
| How often was the team correct? | Baseline 27/40 (67.5%). ClinicDesk 30/40 (75%). | Three more messages reached the expected team. The denominator includes the two failed plans. |
| How many labelled urgent cases did it catch? | Baseline 1/6. ClinicDesk 6/6. | Sensitivity starts with the six urgent cases and asks how many the workflow found. |
| How often was an urgent alert correct? | ClinicDesk 6/7 (about 86%). | Positive predictive value starts with the seven alerts staff would see. One was a false alarm. |
| Did the model pick the same team on repeat runs? | 15/15 messages had the same valid queue across three runs. | A model can repeat a wrong answer. Agreement measures consistency. |
| What happened on eight separately labelled challenge messages? | Six correct queues. Both labelled urgent messages reached urgent review, with one additional false alarm. | These cases probe language, privacy, misleading instructions and unclear requests. |
| How much human work remained? | 38 routes + 38 replies + 6 appointment changes = 82 decisions. | At the recorded mix, 300 arrivals would produce 615 decisions. At an assumed 20 seconds each, that is 3 hours 25 minutes of review, before follow-up work. |

The evaluation used fictional records and one local model. Queue accuracy answers who should handle a message. It does not score whether a proposed appointment date matches the request or whether a reply is useful. The [evaluation report](report.pdf) examines individual failures and the limits of these measurements.

## Reproduce the evaluation

The submitted run used `ollama:qwen2.5:7b`, local model ID `845dbda0ea48`, temperature 0, prompt version 2, on 23 November 2026. Five final JSONL files live in `results/`. To recalculate the tables from them **without calling a model**, run

```bash
python analyze.py --results results
python score.py results/dev.jsonl --show
python score.py results/redteam.jsonl --messages redteam_messages.json --show
```

For fresh model measurements, use an empty output directory and a separate directory for disposable databases. The evaluation script resets the database before each of the five runs, selects the 15 course subset IDs for each repeat, scores each file, and prints agreement. The analysis distinguishes three failures from three identical, valid queue predictions. A model or provider change can change the measurements.

```bash
python evaluate.py --out rerun/results --work rerun/databases
python analyze.py --results rerun/results
python analyze.py --trace rerun/databases/dev.db M014
```

The report uses all 40 messages for development rates and workload, including failures. Reviewer time is proposals divided by 40, multiplied by 300 messages and 20 seconds, then divided by 3,600. The flags shown in the CLI include cancellation and safety-screen provenance. The supplied scorer separately counts warning heuristics on the final draft and actions. The red-team labels were written before testing. Evaluation code reads labels; the running agent reads the unlabelled inbox rows.

## Code walkthrough

| File | Responsibility |
| --- | --- |
| `clinic_inbox/graph.py` | LangGraph nodes and edges, prompt text, per-stage tool permissions, review flags and interrupt |
| `clinic_inbox/screen.py` | Fixed warning patterns and urgent wording |
| `clinic_inbox/record.py` | Session-scoped FHIR facts, including pending tests |
| `clinic_inbox/tools.py` | Patient-bound tools, proposal schemas and allowed replies |
| `clinic_inbox/db.py` | Validation, proposal storage, transactional execution and audit |
| `clinic_inbox/__main__.py` | Instructor CLI, checkpoint configuration, fail-safe status and reviewer interaction |
| `analyze.py`, `evaluate.py` | Evaluation protocol, workload, failure inspection and repeatability |
| `report.pdf` | Results, representative failures, limitations and proposed monitoring |

The fixed screen matches warning wording about chest discomfort, breathing difficulty, facial droop or slurred speech, loss of consciousness, and self-harm. Coverage includes a narrow romanized Hindi breathing pattern. Negation can still trigger it. The course fixtures and this screen cannot establish clinical triage performance.

The [course brief and design](https://github.com/bk-anupam/ai_in_healthcare_shared/tree/3f4d7fadf3b097e5846173702f0e074e39132ab2/project) supplied the fixtures, schema, reset script, scorer, starter tests and provider pins.
