import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from arborpack import profiles  # noqa: E402
from arborpack.packfile import PackError  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures")


def run(*args, cwd):
    return subprocess.run([sys.executable, os.path.join(ROOT, "pack")] + list(args), cwd=cwd,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)


class Profiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.launcher = os.path.join(self.tmp, "launcher_profiles.json")
        self.original = {"profiles": {"vanilla": {"name": "Vanilla", "type": "latest-release"},
                                      "arbor-26-3": {"name": "Arbor (Minecraft 26.3)", "javaArgs": "-Xmx3G"}},
                         "settings": {"locale": "en-us"}, "version": 3}
        json.dump(self.original, open(self.launcher, "w"))
        self.agent = os.path.join(self.tmp, "Arbor App", "arbor-agent.jar")
        self.root = os.path.join(self.tmp, "profiles")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_java_args_merge(self):
        a = profiles.agent_arg("/x/arbor-agent.jar", "/x/mods")
        m = profiles.merge_java_args("-Xmx3G -javaagent:/old/arbor-agent.jar=/old/mods -Dfoo=1", a)
        self.assertEqual(m, "-Xmx3G -Dfoo=1 " + a)
        self.assertEqual(profiles.agent_arg("/a b/arbor-agent.jar", "/a b/m"), '"-javaagent:/a b/arbor-agent.jar=/a b/m"')
        with self.assertRaises(PackError):
            profiles.agent_arg('/a"b/arbor-agent.jar', "/m")

    def test_create_list_remove_keeps_everything(self):
        r = run("init", "smp", cwd=self.tmp)
        run("add", "--side", "client", os.path.join(FIX, "homes-0.1.0.jar"), os.path.join(FIX, "kdr-0.1.0.jar"), cwd=self.tmp)
        run("lock", cwd=self.tmp)
        args = ["--root", self.root, "--launcher", self.launcher]
        r = run("profile", "create", "Survival", "--agent-jar", self.agent, *args, cwd=self.tmp)
        self.assertEqual(r.returncode, 1)                       # launcher not confirmed closed
        self.assertIn("close the Minecraft Launcher", r.stdout)
        self.assertEqual(json.load(open(self.launcher)), self.original)
        r = run("profile", "create", "Survival", "--agent-jar", self.agent, "--launcher-closed", *args, cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stdout)
        data = json.load(open(self.launcher))
        p = data["profiles"]["arbor-pack-survival"]
        self.assertEqual(p["gameDir"], os.path.join(self.root, "Survival"))
        self.assertIn('"-javaagent:', p["javaArgs"])  # quoted: the path has a space
        self.assertIn(os.path.join(self.root, "Survival", "mods"), p["javaArgs"])
        self.assertEqual(p["lastVersionId"], "26.3")
        # other entries untouched; backups exist
        self.assertEqual(data["profiles"]["vanilla"], self.original["profiles"]["vanilla"])
        self.assertEqual(data["profiles"]["arbor-26-3"], self.original["profiles"]["arbor-26-3"])
        self.assertEqual(json.load(open(self.launcher + ".before-pack")), self.original)
        self.assertEqual(sorted(os.listdir(os.path.join(self.root, "Survival", "mods"))),
                         ["homes-0.1.0.jar", "kdr-0.1.0.jar"])
        self.assertIn("Survival", run("profile", "list", *args, cwd=self.tmp).stdout)
        # a world in the profile survives removal
        os.makedirs(os.path.join(self.root, "Survival", "saves", "World1"))
        r = run("profile", "remove", "Survival", "--launcher-closed", *args, cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertNotIn("arbor-pack-survival", json.load(open(self.launcher))["profiles"])
        removed = os.listdir(os.path.join(self.root, "_removed"))
        self.assertEqual(len(removed), 1)
        self.assertTrue(os.path.isdir(os.path.join(self.root, "_removed", removed[0], "saves", "World1")))

    def test_duplicate_and_bad_name_and_bad_launcher(self):
        profiles.create("A", self.root, self.launcher, self.agent)
        with self.assertRaises(PackError):
            profiles.create("A", self.root, self.launcher, self.agent)
        with self.assertRaises(PackError):
            profiles.create("../evil", self.root, self.launcher, self.agent)
        open(self.launcher, "w").write("{broken")
        with self.assertRaises(PackError):
            profiles.create("B", self.root, self.launcher, self.agent)
        self.assertFalse(os.path.exists(os.path.join(self.root, "B")))

    def test_from_feed_matches_the_server(self):
        pack = os.path.join(self.tmp, "p")
        os.mkdir(pack)
        run("init", "smp", cwd=pack)
        run("add", "--side", "client", os.path.join(FIX, "mailboxes-0.1.0.jar"), cwd=pack)
        run("lock", cwd=pack)
        site = os.path.join(self.tmp, "site")
        self.assertEqual(run("publish", site, cwd=pack).returncode, 0)
        nolock = os.path.join(self.tmp, "n")
        os.mkdir(nolock)
        r = run("profile", "create", "Server", "--agent-jar", self.agent, "--launcher-closed", "--root", self.root,
                "--launcher", self.launcher, "--from-feed", os.path.join(site, "latest.json"), cwd=nolock)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(os.listdir(os.path.join(self.root, "Server", "mods")), ["mailboxes-0.1.0.jar"])
        self.assertIn("matched smp", r.stdout)


if __name__ == "__main__":
    unittest.main()
