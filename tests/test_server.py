import hashlib
import http.server
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from arborpack import modset, update  # noqa: E402
from arborpack.fingerprint import fingerprint  # noqa: E402
from arborpack.jarinfo import read_jar  # noqa: E402
from arborpack.packfile import PackError  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures")
NAMES = ["homes-0.1.0.jar", "kdr-0.1.0.jar"]


def run(*args, cwd):
    return subprocess.run([sys.executable, os.path.join(ROOT, "pack")] + list(args), cwd=cwd,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)


class FakeServer:
    """Serves exactly what docs/mod-set-sync.md section 5 describes: /modset.txt and /mods/<sha256>.jar."""

    def __init__(self, names, extra_lines="", mirror=None, fp=None, http_line=None):
        self.infos = [read_jar(os.path.join(FIX, n)) for n in names]
        self.by_hash = {i["sha256"]: os.path.join(FIX, i["file"]) for i in self.infos}
        self.fp = fp or fingerprint((i["id"], i["version"], i["sha256"]) for i in self.infos)
        self.hits = []
        lines = ["arbor-modset 1", "fp " + self.fp, "policy warn"]
        if http_line:
            lines.append("http " + http_line)
        lines.append("unknown-record future stuff")
        for i in self.infos:
            url = (" " + urllib.parse.quote(mirror, safe="")) if mirror else ""
            lines.append("mod %s %s %s %d%s" % (i["id"], i["version"], i["sha256"], i["size"], url))
        self.message = "\n".join(lines) + "\n" + extra_lines
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                outer.hits.append(self.path)
                if self.path == "/modset.txt":
                    return self._send(200, outer.message.encode())
                if self.path.startswith("/mods/") and self.path.endswith(".jar"):
                    h = self.path[6:-4]
                    if h in outer.by_hash:
                        return self._send(200, open(outer.by_hash[h], "rb").read())
                self._send(404, b"no")

            def _send(self, code, body):
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def stop(self):
        self.srv.shutdown()
        self.srv.server_close()


class FromServer(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.game = os.path.join(self.tmp, "game")
        os.makedirs(os.path.join(self.game, "mods"))
        self.servers = []

    def tearDown(self):
        for s in self.servers:
            s.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def server(self, *a, **k):
        s = FakeServer(*a, **k)
        self.servers.append(s)
        return s

    def test_match_the_server_end_to_end(self):
        s = self.server(NAMES, http_line=":0")      # patched below to the real port
        s.message = s.message.replace("http :0", "http :%d" % s.port)
        shutil.copy(os.path.join(FIX, "pets-0.1.0.jar"), os.path.join(self.game, "mods"))
        r = run("update", "--from-server", "127.0.0.1:%d" % s.port, "--game", self.game, "--apply", "--match-exactly", cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(sorted(os.listdir(os.path.join(self.game, "mods"))), NAMES)
        self.assertIn("/modset.txt", s.hits)
        r = run("update", "--from-server", "127.0.0.1:%d" % s.port, "--game", self.game, cwd=self.tmp)
        self.assertIn("Up to date: the server's set", r.stdout)

    def test_for_launch_writes_the_plan_with_empty_pack_fields(self):
        s = self.server(NAMES)
        r = run("update", "--from-server", "127.0.0.1:%d" % s.port, "--game", self.game, "--for-launch", cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stdout)
        fp = s.fp
        import json
        plan = json.load(open(os.path.join(self.game, "mods-staged", fp, "plan.json")))
        self.assertEqual((plan["pack"], plan["version"], plan["fingerprint"]), ("", "", fp))
        self.assertEqual(os.listdir(os.path.join(self.game, "mods")), [])

    def test_mirror_first_then_endpoint(self):
        s = self.server(NAMES, mirror="http://127.0.0.1:9/nowhere.jar")   # dead mirror: falls back
        r = run("update", "--from-server", "127.0.0.1:%d" % s.port, "--game", self.game, "--apply", cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(sorted(os.listdir(os.path.join(self.game, "mods"))), NAMES)

    def test_a_lying_fingerprint_is_refused(self):
        s = self.server(NAMES, fp="000000000000")
        r = run("update", "--from-server", "127.0.0.1:%d" % s.port, "--game", self.game, "--apply", cwd=self.tmp)
        self.assertEqual(r.returncode, 1)
        self.assertIn("does not match its own mod list", r.stdout)
        self.assertEqual(os.listdir(os.path.join(self.game, "mods")), [])

    def test_a_jar_that_is_not_the_listed_one_is_thrown_away(self):
        s = self.server(NAMES)
        victim = s.infos[0]["sha256"]
        s.by_hash[victim] = os.path.join(FIX, "pets-0.1.0.jar")        # server serves other bytes
        r = run("update", "--from-server", "127.0.0.1:%d" % s.port, "--game", self.game, "--apply", cwd=self.tmp)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(os.listdir(os.path.join(self.game, "mods")), [])

    def test_unreachable_server_is_a_quiet_state(self):
        r = run("update", "--from-server", "127.0.0.1:9", "--game", self.game, cwd=self.tmp)
        self.assertEqual(r.returncode, 0)
        self.assertIn("Could not reach", r.stdout)

    def test_parser_validates(self):
        good = "arbor-modset 1\nfp 90a65eb4909e\n"
        self.assertEqual(modset.parse_message(good, "http://h:1")["mods"], [])      # the empty set's vector
        for bad in ("hello\n", "arbor-modset 1\nfp zz\n", "arbor-modset 1\nfp 90a65eb4909e\nmod x\n",
                    "arbor-modset 1\nfp 90a65eb4909e\nmod ../x 1 %s 5\n" % ("a" * 64)):
            with self.assertRaises(PackError):
                modset.parse_message(bad, "http://h:1")
        with self.assertRaises(PackError):
            modset.endpoint("justahost")

    def test_http_line_forms(self):
        info = read_jar(os.path.join(FIX, "homes-0.1.0.jar"))
        fp = fingerprint([(info["id"], info["version"], info["sha256"])])
        mod = "mod homes 0.1.0 %s %d" % (info["sha256"], info["size"])
        f = modset.parse_message("arbor-modset 1\nfp %s\nhttp :8123\n%s\n" % (fp, mod), "http://play.example:25570")
        self.assertEqual(f["mods"][0]["url"], "http://play.example:8123/mods/%s.jar" % info["sha256"])
        f = modset.parse_message("arbor-modset 1\nfp %s\nhttp https://cdn.example/a\n%s\n" % (fp, mod), "http://p:1")
        self.assertEqual(f["mods"][0]["url"], "https://cdn.example/a/mods/%s.jar" % info["sha256"])


if __name__ == "__main__":
    unittest.main()
