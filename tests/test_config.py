import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from arborpack import config as cfg  # noqa: E402
from arborpack.packfile import PackError, validate_pack, new_pack  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures")


def run(*args, cwd):
    return subprocess.run([sys.executable, os.path.join(ROOT, "pack")] + list(args), cwd=cwd,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)


class Config(unittest.TestCase):
    def test_declared_scopes_from_real_bytecode(self):
        d = cfg.declared(os.path.join(FIX, "cfgdemo.jar"))
        self.assertEqual(d, {"volume": ("shared", False), "greeting": ("shared", True), "nickname": ("personal", False)})
        self.assertEqual(cfg.declared(os.path.join(FIX, "homes-0.1.0.jar")), {})

    def test_normalize(self):
        self.assertEqual(cfg.normalize({"m": {"a": 1, "b": True, "c": "x", "d": 1.5}}),
                         {"m": {"a": "1", "b": "true", "c": "x", "d": "1.5"}})
        for bad in ({"m": {"a": [1]}}, {"m": {"bad key": "x"}}, {"m": {"a": "x\ny"}}, {"m": 3}, [1]):
            with self.assertRaises(PackError):
                cfg.normalize(bad)

    def test_validate_rejects_unknown_mod(self):
        p = new_pack("smp")
        p["config"] = {"ghost": {"a": "1"}}
        self.assertTrue(any("no mod with that id" in e for e in validate_pack(p)))


class Flow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        run("init", "smp", cwd=self.tmp)
        run("add", "--side", "client", os.path.join(FIX, "cfgdemo.jar"), cwd=self.tmp)
        pf = os.path.join(self.tmp, "arbor-pack.json")
        p = json.load(open(pf))
        p["config"] = {"cfg-demo": {"volume": 11, "greeting": "bonjour", "nickname": "Bob", "extra": True}}
        json.dump(p, open(pf, "w"))
        self.server = os.path.join(self.tmp, "server")
        os.makedirs(os.path.join(self.server, "config"))
        self.props = os.path.join(self.server, "config", "cfg-demo.properties")
        open(self.props, "w").write("# my server\nvolume=3\nunrelated=keep me\n")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_lock_records_scopes_and_cli_reports_them(self):
        r = run("lock", cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stdout)
        lock = json.load(open(os.path.join(self.tmp, "arbor-pack.lock.json")))
        self.assertEqual(lock["config"]["cfg-demo"]["volume"], "11")
        self.assertEqual(lock["config_scopes"]["cfg-demo"],
                         {"volume": "shared", "greeting": "shared (needs restart)", "nickname": "personal", "extra": "undeclared"})
        out = run("config", "scopes", cwd=self.tmp).stdout
        self.assertIn("shared (needs restart)", out)
        self.assertIn("clients keep their own value", out)

    def test_check_apply_keeps_other_lines_and_backs_up(self):
        run("lock", cwd=self.tmp)
        r = run("config", "check", "--server", self.server, cwd=self.tmp)
        self.assertEqual(r.returncode, 1)
        self.assertIn("pack says 11, server file has 3", r.stdout)
        self.assertEqual(run("config", "apply", "--dry-run", "--server", self.server, cwd=self.tmp).returncode, 0)
        self.assertIn("volume=3", open(self.props).read())
        r = run("config", "apply", "--server", self.server, cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stdout)
        text = open(self.props).read()
        self.assertIn("# my server", text)
        self.assertIn("unrelated=keep me", text)
        self.assertIn("volume=11", text)
        self.assertIn("greeting=bonjour", text)
        self.assertIn("extra=true", text)
        baks = [f for f in os.listdir(os.path.join(self.server, "config")) if ".bak-" in f]
        self.assertEqual(len(baks), 1)
        self.assertIn("volume=3", open(os.path.join(self.server, "config", baks[0])).read())
        self.assertEqual(run("config", "check", "--server", self.server, cwd=self.tmp).returncode, 0)
        self.assertEqual(run("config", "apply", "--server", self.server, cwd=self.tmp).stdout.strip().splitlines()[-1],
                         "nothing to change")


if __name__ == "__main__":
    unittest.main()
