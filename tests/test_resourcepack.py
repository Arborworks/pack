import hashlib
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
from functools import partial

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from arborpack import lint, resourcepack  # noqa: E402
from arborpack.packfile import PackError, new_pack, validate_pack  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures")
PACK_SHA1 = "b891b58a2caddbb2c98de1901571d79270f55df4"      # Arbor's own test resource pack


def run(*args, cwd):
    return subprocess.run([sys.executable, os.path.join(ROOT, "pack")] + list(args), cwd=cwd,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)


class Rp(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.d, "resourcepacks"))
        shutil.copy(os.path.join(FIX, "test-pack.zip"), os.path.join(self.d, "resourcepacks", "world.zip"))
        run("init", "smp", cwd=self.d)
        run("add", "--side", "client", os.path.join(FIX, "homes-0.1.0.jar"), cwd=self.d)
        pf = os.path.join(self.d, "arbor-pack.json")
        p = json.load(open(pf))
        p["resource_pack"] = {"file": "resourcepacks/world.zip", "required": True, "prompt": "Pack for the SMP"}
        json.dump(p, open(pf, "w"))

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def lock(self):
        r = run("lock", cwd=self.d)
        self.assertEqual(r.returncode, 0, r.stdout)
        return json.load(open(os.path.join(self.d, "arbor-pack.lock.json")))

    def test_lock_pins_sha1_and_a_stable_id(self):
        rp = self.lock()["resource_pack"]
        self.assertEqual(rp["sha1"], PACK_SHA1)
        self.assertEqual(rp["sha256"], hashlib.sha256(open(os.path.join(FIX, "test-pack.zip"), "rb").read()).hexdigest())
        self.assertTrue(rp["required"])
        first = rp["id"]
        self.assertEqual(self.lock()["resource_pack"]["id"], first)          # stable across locks
        self.assertRegex(first, r"^[0-9a-f-]{36}$")

    def test_verify_catches_a_changed_pack(self):
        self.lock()
        out = run("verify", cwd=self.d)
        self.assertEqual(out.returncode, 0, out.stdout)
        self.assertIn("resource", out.stdout)
        with open(os.path.join(self.d, "resourcepacks", "world.zip"), "ab") as f:
            f.write(b"x")
        out = run("verify", cwd=self.d)
        self.assertEqual(out.returncode, 1)
        self.assertIn("the game would refuse it", out.stdout)

    def test_not_a_resource_pack_is_refused_at_lock(self):
        import zipfile
        bad = os.path.join(self.d, "resourcepacks", "world.zip")
        with zipfile.ZipFile(bad, "w") as z:
            z.writestr("assets/x.txt", "hi")
        r = run("lock", cwd=self.d)
        self.assertEqual(r.returncode, 1)
        self.assertIn("no pack.mcmeta", r.stdout)

    def test_publish_serve_and_props_match_what_the_game_reads(self):
        self.lock()
        site = os.path.join(self.d, "site")
        self.assertEqual(run("publish", site, "--base-url", "https://packs.example/smp", cwd=self.d).returncode, 0)
        feed = json.load(open(os.path.join(site, "latest.json")))
        rp = feed["resource_pack"]
        self.assertEqual(rp["url"], "https://packs.example/smp/resourcepack/%s.zip" % PACK_SHA1)
        self.assertEqual((rp["sha1"], rp["required"], rp["prompt"]), (PACK_SHA1, True, "Pack for the SMP"))
        zpath = os.path.join(site, "resourcepack", PACK_SHA1 + ".zip")
        self.assertEqual(hashlib.sha1(open(zpath, "rb").read()).hexdigest(), PACK_SHA1)
        # served read-only by `pack serve`'s server
        from arborpack import bundle
        srv = bundle.serve(site, "127.0.0.1", 25853)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            body = urllib.request.urlopen("http://127.0.0.1:25853/resourcepack/%s.zip" % PACK_SHA1).read()
            self.assertEqual(hashlib.sha1(body).hexdigest(), PACK_SHA1)
        finally:
            srv.shutdown()
            srv.server_close()
        # server.properties
        props = os.path.join(self.d, "server", "server.properties")
        os.makedirs(os.path.dirname(props))
        open(props, "w").write("motd=hi\nresource-pack=http://old/\nserver-port=25565\n")
        r = run("resourcepack", "apply", "--server", os.path.join(self.d, "server"),
                "--base-url", "http://127.0.0.1:25853", cwd=self.d)
        self.assertEqual(r.returncode, 0, r.stdout)
        got = dict(l.split("=", 1) for l in open(props).read().splitlines())
        self.assertEqual(got["resource-pack"], "http://127.0.0.1:25853/resourcepack/%s.zip" % PACK_SHA1)
        self.assertEqual(got["resource-pack-sha1"], PACK_SHA1)
        self.assertEqual(got["require-resource-pack"], "true")
        self.assertEqual(got["resource-pack-prompt"], "Pack for the SMP")
        self.assertEqual((got["motd"], got["server-port"]), ("hi", "25565"))
        self.assertEqual(len([f for f in os.listdir(os.path.dirname(props)) if ".bak-" in f]), 1)
        self.assertIn("already matches", run("resourcepack", "apply", "--server", os.path.join(self.d, "server"),
                                              "--base-url", "http://127.0.0.1:25853", cwd=self.d).stdout)

    def test_props_need_an_absolute_url(self):
        self.lock()
        r = run("resourcepack", "props", cwd=self.d)
        self.assertEqual(r.returncode, 1)
        self.assertIn("absolute URL", r.stdout)

    def test_url_only_pack_is_downloaded_once_to_hash_it(self):
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), partial(http.server.SimpleHTTPRequestHandler,
                                                                        directory=os.path.join(self.d, "resourcepacks")))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            pf = os.path.join(self.d, "arbor-pack.json")
            p = json.load(open(pf))
            p["resource_pack"] = {"url": "http://127.0.0.1:%d/world.zip" % srv.server_address[1]}
            json.dump(p, open(pf, "w"))
            rp = self.lock()["resource_pack"]
            self.assertEqual(rp["sha1"], PACK_SHA1)
            self.assertNotIn("file", rp)
            self.assertEqual(run("verify", cwd=self.d).returncode, 0)          # url-only: nothing local to drift
        finally:
            srv.shutdown()
            srv.server_close()

    def test_validation_and_lint(self):
        p = new_pack("smp")
        p["resource_pack"] = {"required": "yes", "prompt": "a\nb"}
        errs = validate_pack(p)
        self.assertTrue(any("give a file" in e for e in errs))
        self.assertTrue(any("true or false" in e for e in errs))
        self.assertTrue(any("one line" in e for e in errs))
        raw = {"format": "arbor-pack/1", "pack": "smp", "version": "1.0.0", "minecraft": "26.3", "arbor": "0.7.0",
               "client": [], "server": [], "resource_pack": {"file": "r.zip"}}
        lock = {"format": "arbor-pack-lock/1", "version": "1.0.0", "client": [], "server": []}
        self.assertIn("L011", [c for _, c, _, _ in lint.lint(raw, lock)])
        lock["resource_pack"] = {"sha1": PACK_SHA1}
        self.assertNotIn("L011", [c for _, c, _, _ in lint.lint(raw, lock)])
        raw["resource_pack"] = {"url": "http://192.168.1.9/r.zip"}
        self.assertIn("L001", [c for _, c, _, _ in lint.lint(raw, lock)])


if __name__ == "__main__":
    unittest.main()
