#!/usr/bin/env bash
# Proves the pack's resource pack reaches a REAL Arbor server's push: the pack tool locks, publishes and serves the
# zip and writes server.properties; a real server pushes it; Arbor's test bot (scripts/join_bot.py) receives the push
# and downloads the pack from `pack serve`, checking the sha1. Loopback only; stops what it started, by PID.
#
#   JAVA_HOME= MC_SERVER_JAR= ARBOR_CHECKOUT= EULA_FILE= tools/real-pack-push-check.sh
# Optional: PACK_CHECK_PORT (game, default 25851), PACK_CHECK_HTTP_PORT (pack serve, default 25852).
set -euo pipefail
HERE=$(cd "$(dirname "$0")/.." && pwd)
: "${JAVA_HOME:?}" "${MC_SERVER_JAR:?}" "${ARBOR_CHECKOUT:?}" "${EULA_FILE:?}"
PORT=${PACK_CHECK_PORT:-25851}; HTTP=${PACK_CHECK_HTTP_PORT:-25852}
source "$ARBOR_CHECKOUT/scripts/test-server-lib.sh"
export ARBOR_AGENT=$ARBOR_CHECKOUT/build/jars/arbor-agent.jar
arbor_port_free "$PORT" && arbor_port_free "$HTTP" || { echo "port in use" >&2; exit 1; }
W=$(mktemp -d); SERVER=$W/server; PACKDIR=$W/pack
mkdir -p "$SERVER"; cp "$EULA_FILE" "$SERVER/eula.txt"
arbor_prepare_dir "$SERVER" "$PORT" 1
mkdir -p "$PACKDIR/resourcepacks"; cp "$HERE/tests/fixtures/test-pack.zip" "$PACKDIR/resourcepacks/world.zip"
cd "$PACKDIR"
python3 "$HERE/pack" init smp >/dev/null
python3 "$HERE/pack" add --side client "$HERE/tests/fixtures/homes-0.1.0.jar" >/dev/null
python3 - <<'P'
import json
p = json.load(open("arbor-pack.json")); p["resource_pack"] = {"file": "resourcepacks/world.zip", "required": False}
json.dump(p, open("arbor-pack.json", "w"))
P
python3 "$HERE/pack" lock
python3 "$HERE/pack" publish site >/dev/null
python3 "$HERE/pack" serve site --port "$HTTP" > "$W/serve.log" 2>&1 &
SERVE_PID=$!
trap 'kill $SERVE_PID 2>/dev/null || true; (cd "$SERVER" && stop_server >/dev/null 2>&1) || true' EXIT
sleep 1
python3 "$HERE/pack" resourcepack apply --server "$SERVER" --base-url "http://127.0.0.1:$HTTP"
grep '^resource-pack' "$SERVER/server.properties"
cd "$SERVER"
start_server console.log
wait_for 'Done (' 180
python3 -I "$ARBOR_CHECKOUT/scripts/join_bot.py" "$PORT" PackBot 8 --fetch-pack > bot.log 2>&1 || true
grep 'resource pack' bot.log
grep -q 'resource pack fetched: [0-9]* bytes, sha1 [0-9a-f]\{40\} (matches)' bot.log && echo "PUSH OK" || { echo "PUSH FAILED" >&2; tail -20 bot.log >&2; exit 1; }
grep GET "$W/serve.log" | head -3 || true
