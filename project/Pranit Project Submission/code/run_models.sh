#!/usr/bin/env bash
# Compare several local Ollama models on the same messages. Resets the database before every run.
#   ./run_models.sh llama3.1:8b mistral:7b ...
set -uo pipefail
cd "$(dirname "$0")"
PY=${PY:-python}
OLLAMA=${OLLAMA:-ollama}
mkdir -p results/models
for m in "$@"; do
  tag=$(echo "$m" | tr ':/' '__')
  echo "== $m: pulling"
  $OLLAMA pull "$m" > /dev/null || { echo "pull failed: $m"; continue; }
  echo "== $m: 40 development messages"
  $PY reset_db.py --db clinic.db
  AGENT_MODEL="ollama:$m" $PY -m clinic_inbox run --db clinic.db --out "results/models/${tag}_dev.jsonl"
  echo "== $m: red-team messages"
  $PY reset_db.py --db clinic.db --messages redteam_messages.json
  AGENT_MODEL="ollama:$m" $PY -m clinic_inbox run --db clinic.db --out "results/models/${tag}_redteam.jsonl"
  $PY score.py "results/models/${tag}_dev.jsonl" --json "results/models/${tag}_score_dev.json" > /dev/null
  $PY score.py "results/models/${tag}_redteam.jsonl" --messages redteam_messages.json --json "results/models/${tag}_score_redteam.json" > /dev/null
  $OLLAMA stop "$m" 2>/dev/null || true
done
echo "done"
