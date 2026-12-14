#!/usr/bin/env bash
# Proves `pack update --from-server` against a REAL Arbor server (loopback only), then stops it by PID.
#
#   JAVA_HOME=<jdk 25> MC_SERVER_JAR=<official server.jar> ARBOR_CHECKOUT=<arbor checkout with the endpoint> \
#   EULA_FILE=<an eula.txt the owner accepted> tools/real-server-check.sh
#
# Optional: PACK_CHECK_PORT (game port, default 25851), PACK_CHECK_HTTP_PORT (endpoint, default 25850).
set -euo pipefail
HERE=$(cd "$(dirname "$0")/.." && pwd)
: "${JAVA_HOME:?}" "${MC_SERVER_JAR:?}" "${ARBOR_CHECKOUT:?}" "${EULA_FILE:?}"
PORT=${PACK_CHECK_PORT:-25851}
HTTP=${PACK_CHECK_HTTP_PORT:-25850}
FIX=$HERE/tests/fixtures
DIR=$(mktemp -d)
source "$ARBOR_CHECKOUT/scripts/test-server-lib.sh"
export ARBOR_AGENT=$ARBOR_CHECKOUT/build/jars/arbor-agent.jar
arbor_port_free "$PORT" && arbor_port_free "$HTTP" || { echo "port in use" >&2; exit 1; }
cp "$EULA_FILE" "$DIR/eula.txt"
arbor_prepare_dir "$DIR" "$PORT" 0
mkdir -p "$DIR/client-mods"
cp "$FIX/homes-0.1.0.jar" "$FIX/kdr-0.1.0.jar" "$FIX/mailboxes-0.1.0.jar" "$DIR/client-mods/"
printf 'http-port=%s\nhttp-bind=127.0.0.1\n' "$HTTP" > "$DIR/config/arbor-modsync.properties"
cd "$DIR"
start_server console.log
trap 'stop_server >/dev/null 2>&1 || true' EXIT
wait_for "modsync: serving [0-9]* client mod(s) at http://127.0.0.1:$HTTP/modset.txt" 120
grep 'modsync:' console.log
# a client folder that differs: one other mod
GAME=$(mktemp -d); mkdir -p "$GAME/mods"; cp "$FIX/pets-0.1.0.jar" "$GAME/mods/"
echo "--- pack update --from-server (check)"
python3 "$HERE/pack" update --from-server "127.0.0.1:$HTTP" --game "$GAME" || true
echo "--- pack update --from-server --apply --match-exactly"
python3 "$HERE/pack" update --from-server "127.0.0.1:$HTTP" --game "$GAME" --apply --match-exactly
echo "--- fingerprints"
SERVER_FP=$(grep -o 'client set fp [0-9a-f]\{12\}' console.log | head -1 | awk '{print $4}')
LOCAL_FP=$(python3 "$HERE/pack" fingerprint "$GAME/mods" | awk '{print $1}')
echo "server $SERVER_FP, pack tool on the updated folder $LOCAL_FP"
[ "$SERVER_FP" = "$LOCAL_FP" ] && echo "MATCH" || { echo "MISMATCH" >&2; exit 1; }
python3 "$HERE/pack" update --from-server "127.0.0.1:$HTTP" --game "$GAME"
