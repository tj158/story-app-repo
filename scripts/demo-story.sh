#!/usr/bin/env bash
# Create a short story and generate one or two turns, optionally with Gemini.
# Point this at any running gateway, local or deployed:
#   export GATEWAY_URL=http://127.0.0.1:8080
#   ./scripts/demo-story.sh false
set -euo pipefail
USE_LLM="${1:-false}"
BASE="${GATEWAY_URL:-}"
if [[ -z "$BASE" ]]; then
  echo "Set GATEWAY_URL to the gateway base URL, for example:" >&2
  echo "  export GATEWAY_URL=http://127.0.0.1:8080" >&2
  echo "  export GATEWAY_URL=https://story.endpoints.PROJECT_ID.cloud.goog" >&2
  exit 1
fi
BASE="${BASE%/}"
echo "Using gateway $BASE  (use_llm=$USE_LLM)"

curl -sS -X POST "$BASE/api/stories" -H 'Content-Type: application/json' -d '{
  "title": "The late survey",
  "premise": "Two coastal surveyors discover that the shoreline they mapped yesterday has moved inland overnight, and a third set of footprints follows theirs.",
  "constraints": {"goals": "Keep the ending hopeful", "style": "Quiet literary realism", "tone": "Wry, unhurried", "banned": "Violence"}
}' | tee /tmp/story-created.json
echo
ID="$(python3 -c 'import json; print(json.load(open("/tmp/story-created.json"))["id"])')"
echo "Story id $ID"

echo "Asking the agents for turn 1..."
curl -sS -X POST "$BASE/api/stories/${ID}/turns" -H 'Content-Type: application/json' \
  -d "{\"turns\": 1, \"use_llm\": ${USE_LLM}}"
echo

echo "Waiting for turn 1 to land..."
for i in $(seq 1 60); do
  COUNT="$(curl -sS "$BASE/api/stories/${ID}" | python3 -c 'import json,sys; print(json.load(sys.stdin)["meta"]["turn_count"])')"
  echo "  turn_count=$COUNT"
  [[ "$COUNT" -ge 1 ]] && break
  sleep 3
done

# Mid-story constraint change after turn 1 is safely committed.
curl -sS -X PATCH "$BASE/api/stories/${ID}/constraints" -H 'Content-Type: application/json' -d '{
  "goals": "The footprints belong to a colleague trying to warn them, not a threat",
  "style": "Quiet literary realism",
  "tone": "Wry, unhurried",
  "banned": "Violence",
  "notes": "Reveal the colleague by the end of the next turn"
}' >/tmp/story-constraints.json
echo "Updated the brief after turn 1."

echo "Asking for turn 2 with the new brief..."
curl -sS -X POST "$BASE/api/stories/${ID}/turns" -H 'Content-Type: application/json' \
  -d "{\"turns\": 1, \"use_llm\": ${USE_LLM}}"
echo
for i in $(seq 1 60); do
  COUNT="$(curl -sS "$BASE/api/stories/${ID}" | python3 -c 'import json,sys; print(json.load(sys.stdin)["meta"]["turn_count"])')"
  echo "  turn_count=$COUNT"
  [[ "$COUNT" -ge 2 ]] && break
  sleep 3
done

curl -sS "$BASE/api/stories/${ID}" | python3 -m json.tool
echo
echo "Open $BASE to read the story in the browser. id=$ID"
