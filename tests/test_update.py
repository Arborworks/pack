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

    def test_unsafe_names_in_a_feed_are_refused(self):
        state, msg, feed, d = update.check(self.game, self.url)
        outside = os.path.join(self.game, "mods-staged", "escaped.jar")
        for key, value in (("version", "../../escaped"), ("sha256", "../../zz")):
            bad = json.loads(json.dumps(feed))
            for m in bad["mods"]:
                m[key] = value
            with self.assertRaises(update.PackError):
                update.stage(self.game, self.url, bad, d)
            self.assertFalse(os.path.exists(outside))
        self.assertEqual(os.listdir(os.path.join(self.game, "mods")), [])
        with self.assertRaises(update.PackError):
            update.staged_file_name({"id": "..\\x", "version": "1", "sha256": "0" * 64})

    def test_a_plan_with_a_path_in_it_is_refused(self):
        state, msg, feed, d = update.check(self.game, self.url)
        folder, plan = update.stage(self.game, self.url, feed, d)
        shutil.copyfile(os.path.join(folder, plan["add"][0]["file"]), os.path.join(folder, "..", "evil.jar"))
        plan["add"][0]["file"] = "../evil.jar"      # the hash matches, only the name is wrong
        with open(os.path.join(folder, "plan.json"), "w", encoding="utf-8") as fh:
            json.dump(plan, fh)
        with self.assertRaises(update.PackError):
            update.apply_plan(self.game, folder, log=lambda *a: None)
        self.assertEqual(os.listdir(os.path.join(self.game, "mods")), [])
        self.assertFalse(os.path.exists(os.path.join(self.game, "evil.jar")))
        self.assertFalse(os.path.exists(os.path.join(self.game, "mods-backup")))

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


class SpecAlignment(Feed):
    """docs/mod-set-sync.md section 4 (Arborworks/arbor): names, slot, retention."""

    def test_stage_for_launch_writes_the_pending_slot(self):
        shutil.copy(os.path.join(FIX, "homes-0.1.0.jar"), os.path.join(self.game, "mods"))
        r = run("update", self.url, "--game", self.game, "--for-launch", cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stdout)
        fp = json.load(open(os.path.join(self.out, "latest.json")))["fingerprint"]
        self.assertEqual(json.load(open(os.path.join(self.game, "mods-staged", "pending.json"))),
                         {"format": "arbor-pending/1", "fingerprint": fp})
        staged = sorted(os.listdir(os.path.join(self.game, "mods-staged", fp)))
        self.assertEqual(staged, ["kdr-0.1.0.jar", "mailboxes-0.1.0.jar", "plan.json"])
        self.assertEqual(os.listdir(os.path.join(self.game, "mods")), ["homes-0.1.0.jar"])  # not applied

    def test_backup_and_disabled_share_a_stamp_and_five_backups_are_kept(self):
        shutil.copy(os.path.join(FIX, "pets-0.1.0.jar"), os.path.join(self.game, "mods"))
        for n in range(1, 8):
            os.makedirs(os.path.join(self.game, "mods-backup", "2020010%d-000000" % n))
        state, msg, feed, d = update.check(self.game, self.url)
        folder, plan = update.stage(self.game, self.url, feed, d, match_exactly=True)
        update.apply_plan(self.game, folder, log=lambda m: None)
        backups = sorted(os.listdir(os.path.join(self.game, "mods-backup")))
        self.assertEqual(len(backups), 5)
        stamp = backups[-1]
        self.assertRegex(stamp, r"^\d{8}-\d{6}$")
        self.assertEqual(os.listdir(os.path.join(self.game, "mods-disabled")), [stamp])
        self.assertTrue(os.path.isfile(os.path.join(self.game, "mods-backup", stamp, "pets-0.1.0.jar")))
