#!/bin/sh
# cfgdemo needs ConfigScope, so point ARBOR_API_SRC at api/src of Arbor 0.8.0 or the lane-d-config-scopes branch.
# Rebuilds tests/fixtures/{clasha,clashb,cfgdemo}.jar from tests/modsrc (needs a JDK and an Arbor checkout for the API sources).
set -e
HERE=$(cd "$(dirname "$0")/.." && pwd)
API=${ARBOR_API_SRC:-/root/mc-arbor/api/src}
for d in clasha clashb cfgdemo; do
  T=$(mktemp -d)
  javac --release 21 -d "$T" -sourcepath "$API" $(find "$HERE/tests/modsrc/$d" -name '*.java')
  rm -rf "$T/dev"                      # the API stays in Arbor, not in the mod
  cp -r "$HERE/tests/modsrc/$d/META-INF" "$HERE/tests/modsrc/$d/arbor-mod.properties" "$T/"
  (cd "$T" && jar --create --file "$HERE/tests/fixtures/$d.jar" --date 2020-01-01T00:00:00Z .)
done
