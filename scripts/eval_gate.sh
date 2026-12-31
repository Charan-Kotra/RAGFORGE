#!/usr/bin/env bash
# Runs the answer eval on the code before a change and with it, then compares the two.
#
#   scripts/eval_gate.sh lease              # your working copy against origin/main
#   scripts/eval_gate.sh policy HEAD~1      # against another commit
#
# Needs Qdrant and Ollama running (docker compose up -d qdrant). Exit code 1 means "worse than allowed".
# CI runs this same script (.github/workflows/eval-gate.yml).
#
# Only src/ differs between the two sides. Questions, documents and the eval scripts are this copy's for both.
set -euo pipefail

name=${1:?usage: scripts/eval_gate.sh lease|policy [base-commit]}
base=${2:-origin/main}
root=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
out=${EVAL_GATE_OUT:-$(mktemp -d)}
mkdir -p "$out"
out=$(cd "$out" && pwd)
work=$(mktemp -d)
trap 'git -C "$root" worktree remove --force "$work/base" 2>/dev/null || true; rm -rf "$work"' EXIT

git -C "$root" worktree add --quiet --detach "$work/base" "$base"
ollama=${OLLAMA_HOST:-http://localhost:11434}
qdrant=http://${QDRANT_HOST:-localhost}:${QDRANT_PORT:-6333}

case $name in
  lease) documents=(data/test.pdf) ;;
  policy) documents=(data/test.pdf data/remote_work_policy.md) ;;     # measured with both in the index
  *) echo "unknown eval set: $name" >&2; exit 2 ;;
esac

run_side() {  # run_side before|after <code directory>
  local side=$1 code=$2 collection="eval_gate_${name}_$1"
  # Run from an empty directory and without the settings a pull request can change, so that each side uses
  # the defaults in its own code and not a local .env.
  mkdir -p "$work/$side" && cd "$work/$side"
  py() {
    env -u OLLAMA_MODEL -u EMBEDDING_MODEL -u VECTOR_SIZE -u GROUNDING_VERIFIER_ENABLED -u INJECTION_POLICY \
      PYTHONPATH="$code/src" QDRANT_COLLECTION="$collection" OLLAMA_HOST="$ollama" LOG_LEVEL=WARNING \
      uv run --quiet --project "$root" python "$@"
  }
  # If Python picked up the wrong copy, the code would be compared with itself and always pass.
  local loaded
  loaded=$(py -c 'import pathlib, ragforge; print(pathlib.Path(ragforge.__file__).resolve().parents[1])')
  [ "$loaded" = "$(cd "$code/src" && pwd -P)" ] || { echo "$side: loaded $loaded, expected $code/src" >&2; exit 2; }

  local model
  model=$(py -c 'from ragforge.core.config import get_settings; print(get_settings().ollama_model)')
  echo "== $side the change: $(git -C "$code" rev-parse --short HEAD), $model"
  curl -fsS "$ollama/api/pull" -d "{\"model\": \"$model\", \"stream\": false}" > /dev/null
  curl -fsS -X DELETE "$qdrant/collections/$collection" > /dev/null
  for document in "${documents[@]}"; do
    py -m ragforge.vector.reindex "$root/$document" 2> "$work/index.log" || { cat "$work/index.log" >&2; exit 2; }
  done
  py "$root/tests/evaluation/answer_eval.py" --production --dataset "$root/data/eval/${name}_eval.json" \
    --json "$out/$name-$side.json"
  curl -fsS -X DELETE "$qdrant/collections/$collection" > /dev/null
  cd "$root"
}

run_side before "$work/base"
run_side after "$root"

limits="$work/base/data/eval/gate.json"          # the base branch's, see gate.json
[ -f "$limits" ] || limits="$root/data/eval/gate.json"
cd "$root" && uv run --quiet python tests/evaluation/eval_gate.py "$name" "$out/$name-before.json" "$out/$name-after.json" \
  --limits "$limits"
