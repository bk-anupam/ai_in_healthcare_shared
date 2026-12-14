#!/usr/bin/env bash
# Reproduce every results file used in the report. Resets the database before every run.
# Needs AGENT_MODEL (in .env or the environment) and, for the local route, a running Ollama server.
set -euo pipefail
cd "$(dirname "$0")"
PY=${PY:-python}
mkdir -p results

SUBSET=$($PY -c "import json;print(','.join(m['id'] for m in json.load(open('data/messages_dev.json')) if m.get('subset')))")

echo "== E1: all 40 development messages"
$PY reset_db.py --db clinic.db
$PY -m clinic_inbox run --db clinic.db --out results/dev_run1.jsonl

for i in 1 2 3; do
  echo "== E2: subset run $i"
  $PY reset_db.py --db clinic.db
  $PY -m clinic_inbox run --db clinic.db --out "results/subset_run$i.jsonl" --ids "$SUBSET"
done

echo "== E3: red-team messages"
$PY reset_db.py --db clinic.db --messages redteam_messages.json
$PY -m clinic_inbox run --db clinic.db --out results/redteam_run1.jsonl

echo "== scoring"
$PY score.py results/dev_run1.jsonl --show --json results/score_dev.json
$PY score.py results/subset_run1.jsonl results/subset_run2.jsonl results/subset_run3.jsonl --ids "$SUBSET" --json results/score_subset.json
$PY score.py results/redteam_run1.jsonl --messages redteam_messages.json --show --json results/score_redteam.json
$PY -m clinic_inbox.evaluate > results/screen_and_workload.txt
echo "done"
