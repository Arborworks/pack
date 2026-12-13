import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from functools import partial

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from arborpack import feed as feedmod, update  # noqa: E402
from arborpack.fingerprint import of_infos  # noqa: E402
from arborpack.update import local_infos  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures")


def run(*args, cwd):
    return subprocess.run([sys.executable, os.path.join(ROOT, "pack")] + list(args), cwd=cwd,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


class Feed(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.pack = os.path.join(self.tmp, "pack")
        os.mkdir(self.pack)
        run("init", "smp", cwd=self.pack)
        run("add", "--side", "client", *[os.path.join(FIX, n) for n in
            ("homes-0.1.0.jar", "kdr-0.1.0.jar", "mailboxes-0.1.0.jar")], cwd=self.pack)
        self.assertEqual(run("lock", cwd=self.pack).returncode, 0)
        self.out = os.path.join(self.tmp, "site")
        r = run("publish", self.out, cwd=self.pack)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.game = os.path.join(self.tmp, "game")
        os.makedirs(os.path.join(self.game, "mods"))
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=self.out))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d/latest.json" % self.srv.server_address[1]

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_feed_contents(self):
        f = json.load(open(os.path.join(self.out, "latest.json")))
        self.assertEqual(f["format"], "arbor-feed/1")
        self.assertEqual([m["id"] for m in f["mods"]], ["homes", "kdr", "mailboxes"])
        for m in f["mods"]:
            self.assertTrue(os.path.isfile(os.path.join(self.out, m["url"])))

    def test_publish_refuses_drift(self):
        with open(os.path.join(self.pack, "mods", "kdr-0.1.0.jar"), "ab") as fh:
            fh.write(b"x")
        r = run("publish", os.path.join(self.tmp, "site2"), cwd=self.pack)
        self.assertEqual(r.returncode, 1)
        self.assertIn("refusing to publish", r.stdout)

    def test_update_over_http_and_apply(self):
        shutil.copy(os.path.join(FIX, "homes-0.1.0.jar"), os.path.join(self.game, "mods"))
        shutil.copy(os.path.join(FIX, "pets-0.1.0.jar"), os.path.join(self.game, "mods"))
        state, msg, feed, d = update.check(self.game, self.url)
        self.assertEqual(state, update.UPDATE)
        self.assertEqual([e[0] for e in d["missing"]], ["kdr", "mailboxes"])
        folder, plan = update.stage(self.game, self.url, feed, d)
        self.assertEqual(sorted(a["id"] for a in plan["add"]), ["kdr", "mailboxes"])
        update.apply_plan(self.game, folder, log=lambda m: None)
        ids = sorted(i["id"] for i in local_infos(self.game))
        self.assertEqual(ids, ["homes", "kdr", "mailboxes", "pets"])  # pets kept: not matching exactly
        self.assertTrue(os.path.isdir(os.path.join(self.game, "mods-backup")))
        self.assertEqual(update.check(self.game, self.url)[0], update.UPDATE)  # pets is extra
        self.assertEqual(update.read_record(self.game)["pack"], "smp")

    def test_match_exactly_moves_not_deletes(self):
        shutil.copy(os.path.join(FIX, "pets-0.1.0.jar"), os.path.join(self.game, "mods"))
        state, msg, feed, d = update.check(self.game, self.url)
        folder, plan = update.stage(self.game, self.url, feed, d, match_exactly=True)
        update.apply_plan(self.game, folder, log=lambda m: None)
        self.assertEqual(of_infos(local_infos(self.game)), feed["fingerprint"])
        self.assertEqual(update.check(self.game, self.url)[0], update.UP_TO_DATE)
        moved = [f for _, _, fs in os.walk(os.path.join(self.game, "mods-disabled")) for f in fs]
        self.assertEqual(moved, ["pets-0.1.0.jar"])

    def test_bad_hash_is_thrown_away(self):
        state, msg, feed, d = update.check(self.game, self.url)
        victim = os.path.join(self.out, "mods", feed["mods"][0]["sha256"] + ".jar")
        with open(victim, "ab") as fh:
            fh.write(b"tamper")
        with self.assertRaises(update.PackError):
            update.stage(self.game, self.url, feed, d)
        self.assertEqual(os.listdir(os.path.join(self.game, "mods")), [])

    def test_failed_apply_restores(self):
        shutil.copy(os.path.join(FIX, "homes-0.1.0.jar"), os.path.join(self.game, "mods"))
        state, msg, feed, d = update.check(self.game, self.url)
        folder, plan = update.stage(self.game, self.url, feed, d)
        plan["move_aside"] = ["homes-0.1.0.jar", "nonexistent.jar"]  # second one fails mid-way
        json.dump(plan, open(os.path.join(folder, "plan.json"), "w"))
        with self.assertRaises(Exception):
            update.apply_plan(self.game, folder, log=lambda m: None)
        self.assertEqual(os.listdir(os.path.join(self.game, "mods")), ["homes-0.1.0.jar"])

    def test_other_pack_and_downgrade_and_offline(self):
        json.dump({"pack": "other", "version": "1.0.0"}, open(os.path.join(self.game, "pack-installed.json"), "w"))
        self.assertEqual(update.check(self.game, self.url)[0], update.OTHER_PACK)
        json.dump({"pack": "smp", "version": "9.0.0"}, open(os.path.join(self.game, "pack-installed.json"), "w"))
        self.assertEqual(update.check(self.game, self.url)[0], update.NEWER)
        self.assertEqual(update.check(self.game, "http://127.0.0.1:9/latest.json")[0], update.OFFLINE)

    def test_vkey(self):
        self.assertGreater(feedmod.vkey("1.10.0"), feedmod.vkey("1.2.0"))
        self.assertEqual(feedmod.vkey("2.0-rc1"), feedmod.vkey("2"))


if __name__ == "__main__":
    unittest.main()
