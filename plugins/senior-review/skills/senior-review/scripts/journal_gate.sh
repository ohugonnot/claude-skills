#!/bin/sh
# Runs on every Bash and Write call: starts Python only when a review opinion is in sight.
event=$(cat)
case $event in
*senior-review:*) printf '%s' "$event" | python3 "$(dirname "$0")/journal_gate.py" ;;
esac
