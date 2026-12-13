#!/bin/sh
# Re-creates the captures in docs/media from real runs against the jars in tests/fixtures.
set -e
HERE=$(cd "$(dirname "$0")/.." && pwd)
W=$(mktemp -d)
export TERMSHOT_STRIP="$W"
FIX=$HERE/tests/fixtures
shot() { out=$1; title=$2; shift 2; (cd "$W" && python3 "$HERE/tools/termshot.py" "$HERE/docs/media/$out" "$title" -- "$@"); }
P="python3 $HERE/pack"
cd "$W"
shot core-init.png "pack init smp" $HERE/pack init smp
shot core-add.png "pack add --side client homes kdr mailboxes" $HERE/pack add --side client $FIX/homes-0.1.0.jar $FIX/kdr-0.1.0.jar $FIX/mailboxes-0.1.0.jar
$HERE/pack add --side server $FIX/economy-0.2.0.jar >/dev/null
shot core-lock.png "pack lock" $HERE/pack lock
shot core-verify.png "pack verify" $HERE/pack verify
mkdir player; cp $FIX/homes-0.1.0.jar $FIX/pets-0.1.0.jar player/
shot core-diff.png "pack diff player/" $HERE/pack diff player
cp "$W/mods/kdr-0.1.0.jar" /dev/null; printf x >> "$W/mods/kdr-0.1.0.jar"
shot core-drift.png "pack verify   (a jar was rebuilt)" $HERE/pack verify || true

# --- feed and update captures ---
cp $FIX/kdr-0.1.0.jar "$W/mods/"; rm -rf "$W/site" "$W/game"; mkdir -p "$W/game/mods"
shot feed-publish.png "pack publish site/" $HERE/pack publish site
cp $FIX/homes-0.1.0.jar $FIX/pets-0.1.0.jar "$W/game/mods/"
shot feed-check.png "pack update site/latest.json --game game" $HERE/pack update site/latest.json --game game
shot feed-apply.png "pack update site/latest.json --game game --apply --match-exactly" $HERE/pack update site/latest.json --game game --apply --match-exactly
shot feed-uptodate.png "pack update site/latest.json --game game" $HERE/pack update site/latest.json --game game
(cd "$W/game" && ls mods mods-disabled/* | head -20 > "$W/ls.txt")
shot feed-tree.png "ls game/mods game/mods-disabled/*" cat "$W/ls.txt"

# --- clash captures ---
mkdir -p "$W/set-ok" "$W/set-bad"
cp $FIX/homes-0.1.0.jar $FIX/kdr-0.1.0.jar $FIX/mailboxes-0.1.0.jar $FIX/economy-0.2.0.jar $FIX/pets-0.1.0.jar $FIX/dsh-link-0.1.1.jar "$W/set-ok/"
cp "$W/set-ok"/* "$W/set-bad/"; cp $FIX/clasha.jar $FIX/clashb.jar "$W/set-bad/"
shot clash-ok.png "pack clash set-ok/    (six released Arborworks mods)" $HERE/pack clash set-ok || true
shot clash-bad.png "pack clash set-bad/  (two test mods added)" $HERE/pack clash set-bad || true

# --- profile captures (a throwaway launcher_profiles.json, never the real one) ---
mkdir -p "$W/launcher"; printf '%s' '{"profiles":{"vanilla":{"name":"Vanilla","type":"latest-release"}},"version":3}' > "$W/launcher/launcher_profiles.json"
L="--root $W/profiles --launcher $W/launcher/launcher_profiles.json"
mkdir -p "$W/pk" && (cd "$W/pk" && $HERE/pack init smp >/dev/null && $HERE/pack add --side client $FIX/homes-0.1.0.jar $FIX/kdr-0.1.0.jar >/dev/null && $HERE/pack lock >/dev/null)
(cd "$W/pk" && python3 "$HERE/tools/termshot.py" "$HERE/docs/media/profile-create.png" "pack profile create Survival --agent-jar .../arbor-agent.jar --launcher-closed" -- $HERE/pack profile create Survival --agent-jar "/opt/arbor/arbor-agent.jar" --launcher-closed $L | sed "s#$W#...#")
(cd "$W/pk" && $HERE/pack profile create Friends --agent-jar /opt/arbor/arbor-agent.jar --launcher-closed $L --from-feed "$W/site/latest.json" >/dev/null)
(cd "$W/pk" && python3 "$HERE/tools/termshot.py" "$HERE/docs/media/profile-list.png" "pack profile list" -- $HERE/pack profile list $L)
python3 - "$W" <<'P' > "$W/lj.txt"
import json,sys
d=json.load(open(sys.argv[1]+"/launcher/launcher_profiles.json"))
for k,v in d["profiles"].items():
    print(k); 
    for f in ("name","lastVersionId","gameDir"): print("   %-14s %s" % (f, str(v.get(f,"")).replace(sys.argv[1],"...")))
P
python3 "$HERE/tools/termshot.py" "$HERE/docs/media/profile-launcher.png" "launcher_profiles.json (one installation per profile)" -- cat "$W/lj.txt"

# --- doctor captures ---
mkdir -p "$W/mods-now"; cp $FIX/homes-0.1.0.jar $FIX/kdr-0.1.0.jar $FIX/mailboxes-0.1.0.jar $FIX/economy-0.2.0.jar $FIX/pets-0.1.0.jar $FIX/dsh-link-0.1.1.jar "$W/mods-now/"
shot doctor-ok.png "pack doctor mods/ --against arbor-api-0.7.0.jar" $HERE/pack doctor mods-now --against $FIX/api/arbor-api-0.7.0.jar || true
shot doctor-old.png "pack doctor mods/ --against arbor-api-0.3.0.jar" $HERE/pack doctor mods-now --against $FIX/api/arbor-api-0.3.0.jar || true
shot doctor-disable.png "pack doctor mods/ --against arbor-api-0.3.0.jar --disable-broken" $HERE/pack doctor mods-now --against $FIX/api/arbor-api-0.3.0.jar --disable-broken | tail -3 || true

# --- bundle / for-launch captures ---
rm -rf "$W/g2" "$W/g3"; mkdir -p "$W/g2/mods" "$W/g3/mods"
(cd "$W/pk" && python3 "$HERE/tools/termshot.py" "$HERE/docs/media/bundle-make.png" "pack bundle smp.zip" -- $HERE/pack bundle "$W/smp.zip")
shot bundle-update.png "pack update --from-bundle smp.zip --game g2 --apply   (no network)" $HERE/pack update --from-bundle smp.zip --game g2 --apply
shot update-for-launch.png "pack update site/latest.json --game g3 --for-launch" $HERE/pack update site/latest.json --game g3 --for-launch

# --- config pin captures ---
mkdir -p "$W/cp/server/config"; printf '# my server\nvolume=3\nunrelated=keep me\n' > "$W/cp/server/config/cfg-demo.properties"
(cd "$W/cp" && $HERE/pack init smp >/dev/null && $HERE/pack add --side client $FIX/cfgdemo.jar >/dev/null && python3 - <<'P'
import json
p=json.load(open("arbor-pack.json")); p["config"]={"cfg-demo":{"volume":11,"greeting":"bonjour","nickname":"Bob"}}
json.dump(p,open("arbor-pack.json","w"),indent=2)
P
$HERE/pack lock >/dev/null)
(cd "$W/cp" && python3 "$HERE/tools/termshot.py" "$HERE/docs/media/config-scopes.png" "pack config scopes" -- $HERE/pack config scopes)
(cd "$W/cp" && python3 "$HERE/tools/termshot.py" "$HERE/docs/media/config-check.png" "pack config check --server server" -- $HERE/pack config check --server server) || true
(cd "$W/cp" && $HERE/pack config apply --server server >/dev/null; cat server/config/cfg-demo.properties > "$W/cp/after.txt"; python3 "$HERE/tools/termshot.py" "$HERE/docs/media/config-apply.png" "pack config apply --server server; cat server/config/cfg-demo.properties" -- cat "$W/cp/after.txt")

# --- from-server captures: a stand-in server that speaks docs/mod-set-sync.md section 5 ---
rm -rf "$W/g4"; mkdir -p "$W/g4/mods"; cp $FIX/pets-0.1.0.jar "$W/g4/mods/"
python3 - "$FIX" "$HERE" <<'P' &
import sys, os, http.server
sys.path.insert(0, sys.argv[2])
from arborpack.jarinfo import read_jar
from arborpack.fingerprint import fingerprint
fix = sys.argv[1]
infos = [read_jar(os.path.join(fix, n)) for n in ("homes-0.1.0.jar", "kdr-0.1.0.jar", "mailboxes-0.1.0.jar")]
by = {i["sha256"]: os.path.join(fix, i["file"]) for i in infos}
fp = fingerprint((i["id"], i["version"], i["sha256"]) for i in infos)
msg = "arbor-modset 1\nfp %s\npolicy warn\n" % fp + "".join("mod %s %s %s %d\n" % (i["id"], i["version"], i["sha256"], i["size"]) for i in infos)
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/modset.txt": b = msg.encode()
        elif self.path.startswith("/mods/") and self.path[6:-4] in by: b = open(by[self.path[6:-4]], "rb").read()
        else:
            self.send_response(404); self.end_headers(); return
        self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def log_message(self, *a): pass
http.server.HTTPServer(("127.0.0.1", 25852), H).serve_forever()
P
SRV=$!
sleep 1
shot server-check.png "pack update --from-server play.example:25852   (match its mods)" $HERE/pack update --from-server 127.0.0.1:25852 --game g4
shot server-apply.png "pack update --from-server play.example:25852 --apply --match-exactly" $HERE/pack update --from-server 127.0.0.1:25852 --game g4 --apply --match-exactly
kill $SRV

# --- lint captures ---
mkdir -p "$W/lp"
(cd "$W/lp" && $HERE/pack init smp >/dev/null && $HERE/pack add --side client $FIX/homes-0.1.0.jar $FIX/kdr-0.1.0.jar >/dev/null)
(cd "$W/lp" && python3 "$HERE/tools/termshot.py" "$HERE/docs/media/lint-nolock.png" "pack lint   (before pack lock)" -- $HERE/pack lint) || true
(cd "$W/lp" && $HERE/pack lock >/dev/null && python3 - <<'P'
import json
p=json.load(open("arbor-pack.json"))
p["whatsnew"]="Join the test box at 192.168.1.20, mirror at http://93.184.216.34/pack"
p["client"][1]["file"]="mods/kdr-0.1.0.jar"; p["server"].append({"id":"kdr","version":"0.0.9","file":"mods/kdr-0.1.0.jar"})
json.dump(p,open("arbor-pack.json","w"),indent=2)
P
python3 "$HERE/tools/termshot.py" "$HERE/docs/media/lint-problems.png" "pack lint --strict" -- $HERE/pack lint --strict) || true
(cd "$W/pk" && python3 "$HERE/tools/termshot.py" "$HERE/docs/media/lint-clean.png" "pack lint --strict" -- $HERE/pack lint --strict) || true

# --- resource pack captures ---
mkdir -p "$W/rp/resourcepacks" "$W/rp/server"; cp $FIX/test-pack.zip "$W/rp/resourcepacks/world.zip"
printf 'motd=my server\nserver-port=25565\n' > "$W/rp/server/server.properties"
(cd "$W/rp" && $HERE/pack init smp >/dev/null && $HERE/pack add --side client $FIX/homes-0.1.0.jar >/dev/null && python3 - <<'P'
import json
p=json.load(open("arbor-pack.json")); p["resource_pack"]={"file":"resourcepacks/world.zip","required":True,"prompt":"Pack for the SMP"}
json.dump(p,open("arbor-pack.json","w"),indent=2)
P
)
(cd "$W/rp" && python3 "$HERE/tools/termshot.py" "$HERE/docs/media/rp-lock.png" "pack lock" -- $HERE/pack lock)
(cd "$W/rp" && python3 "$HERE/tools/termshot.py" "$HERE/docs/media/rp-verify.png" "pack verify" -- $HERE/pack verify)
(cd "$W/rp" && $HERE/pack publish site --base-url https://packs.example/smp >/dev/null; python3 - <<'P' > "$W/rp/feed-rp.txt"
import json; print(json.dumps(json.load(open("site/latest.json"))["resource_pack"], indent=2))
P
python3 "$HERE/tools/termshot.py" "$HERE/docs/media/rp-feed.png" "latest.json: resource_pack" -- cat "$W/rp/feed-rp.txt")
(cd "$W/rp" && python3 "$HERE/tools/termshot.py" "$HERE/docs/media/rp-apply.png" "pack resourcepack apply --server server --base-url https://packs.example/smp; cat server/server.properties" -- sh -c "$HERE/pack resourcepack apply --server server --base-url https://packs.example/smp; echo; cat server/server.properties")
