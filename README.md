# pack

Pack files, update feeds and tools for [Arbor](https://github.com/Arborworks/arbor) mod sets.
Python 3.8+, standard library only (Pillow is needed only to re-create the screenshots in `docs/media`).

A server owner describes the mods a server and its players run in one file, pins every jar by hash, and gets
the same short code (`arbor-fp1`) that Arbor shows in game. Players can compare, diff and update against it.

```
./pack init smp
./pack add --side client mods-src/homes-0.1.0.jar mods-src/kdr-0.1.0.jar
./pack lock
./pack verify
./pack diff ~/.minecraft/mods
```

![pack init and add](docs/media/core-init.png)
![pack add](docs/media/core-add.png)

`pack lock` resolves each mod to a jar, checks that the jar's `arbor-mod.properties` agrees with the pack file
and pins `sha256` and `size` into `arbor-pack.lock.json`, with the fingerprint of the client list and of the
server list:

![pack lock](docs/media/core-lock.png)

`pack verify` catches the dangerous case, a rebuilt jar that kept its version number:

![pack verify](docs/media/core-verify.png)
![pack verify finds drift](docs/media/core-drift.png)

`pack diff` compares the locked set with a mods folder (or another lock file) the way the game's join screen does:
same, other version, other file, missing, extra. The exit code is 0 when equal and 2 otherwise.

![pack diff](docs/media/core-diff.png)

## Publish and update

`pack publish site/` verifies the files against the lock and writes a static folder: `latest.json`, the lock and
every client jar named by its sha256. Any static host works (object storage, GitHub Pages, a release asset folder,
or a LAN web server). `--base-url` makes the URLs absolute; a mod's own `url` in the pack file is kept as a mirror.

![pack publish](docs/media/feed-publish.png)

`pack update <latest.json> --game <folder>` is the player side. It reports one plain state (up to date, update
available, feed unreachable, a different pack, or newer than the feed) and, only when asked, stages and applies:

![pack update check](docs/media/feed-check.png)
![pack update apply](docs/media/feed-apply.png)
![the folders afterwards](docs/media/feed-tree.png)
![pack update when current](docs/media/feed-uptodate.png)

- Downloads go to `mods-staged/<fingerprint>/`; each file is kept only if its sha256 and size match the feed.
  A staged file with the right hash is skipped, so an interrupted download resumes.
- `plan.json` (format `arbor-plan/1`) lists what to add and what to move aside. `--apply` copies `mods/` to
  `mods-backup/<time>/` first, moves replaced jars (and, with `--match-exactly`, extra jars) to
  `mods-disabled/<time>/`, installs, verifies, and restores the backup on any failure. Nothing is deleted.
- Never downgrades, never follows a feed for another pack, and an unreachable feed is a quiet state, not an error.
- Run `--apply` only while the game is closed. Mods are code: only follow feeds you trust.

## Docs

- [docs/pack-format.md](docs/pack-format.md): the pack file and lock file, versioned.
- The fingerprint and the handshake are specified in Arbor's `docs/mod-set-sync.md`; `tests/test_core.py` runs that
  document's test vectors.

## Safety rules

Nothing here deletes a mod or touches a world. Every state-changing command has `--dry-run`, files are written
atomically (temp file, then rename), and the tools only read jars.

## Tests

```
python3 -m unittest discover -s tests
```

`tests/fixtures` holds real jars from the released Arborworks mods (MIT, each from its GitHub release), so the
tests read genuine `arbor-mod.properties` files and class files.

MIT licensed.
