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

## Clash checker

`pack clash <folder>` (or no folder: the locked pack) reads mod bytecode, without running anything, and reports two
mods that claim the same thing: a command, a key id or default key, a network channel a mod listens on, an item
or block id, a mod id, or a class name (all jars share one class loader, so the first wins). Exit code 1 when
there is an error; a shared default key is only a warning because players can rebind it.

![six released mods: no clash](docs/media/clash-ok.png)
![two test mods added](docs/media/clash-bad.png)

Limit: a claim is an Arbor API call with a literal argument (`commands().command("home")`); names built at run
time are not seen. The test mods are in `tests/modsrc` (`tools/build_test_mods.sh` rebuilds them).

## Offline and LAN sharing, and apply at launch

`pack bundle smp.zip` packs the feed (`latest.json`, the lock, every client jar by hash) and a `SHA256SUMS` into one
file for a USB stick or a chat. `pack update --from-bundle smp.zip --game <dir>` works with no network: the bundle
is extracted to a temporary folder (only the five expected kinds of name are accepted, so no path comes from the
archive), every file is checked against `SHA256SUMS`, and then the normal update flow runs.

![making a bundle](docs/media/bundle-make.png)
![updating from a bundle](docs/media/bundle-update.png)

`pack serve site/ --bind <LAN address>` shares a published folder read-only (GET only, no directory listing; the
default bind is this machine only).

`pack update ... --for-launch` stages the jars and writes `mods-staged/pending.json`, so Arbor applies the set at
its next launch, before any mod loads, following the same rules as section 4 of Arbor's `docs/mod-set-sync.md`
(re-hash, full backup in `mods-backup/<stamp>/` with the newest five kept, replaced jars to `mods-disabled/<stamp>/`,
rollback on failure).

![stage for the next launch](docs/media/update-for-launch.png)

## Pinned config values

The pack file's `config` object pins values per mod (`{"cfg-demo": {"volume": 11}}`; numbers and booleans are stored
as text). It follows Arbor's shared and personal settings model (`docs/config-scopes.md` in Arborworks/arbor): a mod
declares keys `SHARED` (the server's value applies, in memory only, while a player is joined) or leaves them
personal. So the tool never writes a player's files. `pack config apply --server <dir>` writes the pinned values
into the **server's** `config/<mod id>.properties`; shared keys then reach joined players through Arbor.

`pack lock` reads each mod's `config.declare(key, ConfigScope.SHARED[, needsRestart])` calls from its bytecode and
records, per pinned key, shared, shared (needs restart), personal or undeclared (personal in Arbor):

![pack config scopes](docs/media/config-scopes.png)

- `pack config check --server <dir>` lists values that differ (exit 1), `apply` writes them (`--dry-run` first).
- Other lines and comments in the file stay; the old file is kept as `<mod>.properties.bak-<time>`; writes are atomic.
- A pinned personal or undeclared key only sets the server's own file: clients keep their own value, and `scopes` says so.

![server file after apply](docs/media/config-apply.png)

Needs a mod built for an Arbor that has `ModConfig.declare` (0.8.0); older mods show their keys as undeclared.

## Match a server directly

`pack update --from-server host:port --game <dir>` reads an Arbor server's own download endpoint
(`modsync.http-port`; `docs/mod-set-sync.md` sections 3 and 5 in Arborworks/arbor): `GET /modset.txt` for the
server's client set and `GET /mods/<sha256>.jar` for each jar. It needs no pack file and no feed. The result goes
through the same stage, `--for-launch` and `--apply` steps, with `plan.json` fields `pack` and `version` empty as the spec says.

![what differs from the server](docs/media/server-check.png)
![matching the server](docs/media/server-apply.png)

The message is not trusted: records are validated, the fingerprint is recomputed from the mod lines and a server
whose `fp` does not match its own list is refused, a jar is kept only if its sha256 and size match, and a per-mod
mirror URL is tried first with the server's own endpoint as the fallback (the hash decides either way).
Unknown record kinds are ignored, as the spec requires. Mods are code: only match servers you trust.

The tests (and the screenshots) use a stand-in server that serves the spec's exact format, because the endpoint
in Arbor itself is being written in parallel; they should be re-run against the real one when it lands.

## Client profiles

A player who joins servers with different mod sets keeps one profile per set. A profile is one Minecraft Launcher
installation with its own game folder, so mods, worlds and settings stay apart. It launches with the Arbor agent
pointed at the profile's own `mods` folder, using the same `-javaagent:<jar>=<mods>` shape as `dist/arbor-app.ps1`.

```
pack profile create Survival --agent-jar <arbor-agent.jar> --launcher-closed      # from the locked client set
pack profile create Friends  --agent-jar <arbor-agent.jar> --launcher-closed --from-feed https://host/latest.json
pack profile list
pack profile remove Survival --launcher-closed
```

![creating a profile](docs/media/profile-create.png)
![listing profiles](docs/media/profile-list.png)
![the launcher file after two profiles](docs/media/profile-launcher.png)

Safety: `launcher_profiles.json` is changed only with `--launcher-closed` (the launcher rewrites it while open),
after a copy (`.before-pack` once, `.pack-backup` every time), through a temp file, and only the profile's own
entry is touched. `remove` takes the installation out and moves the folder to `_removed/`; worlds are never deleted.
`--from-feed` creates the profile and then matches the published set (hash-verified, with the update client's
backup and rollback). The tests run against a temporary launcher file only.

## API-drift doctor

`pack doctor <mods folder> --against <jar...>` answers "which of my mods break on that build?" from bytecode alone.
The reference is an Arbor API jar (a newer or older Arbor) and/or a game jar. Every call or field access a mod
makes on a class from a package family the reference covers is looked up there, through super classes and
interfaces; classes named in string constants (reflection) are checked too. Exit code 2 when something is broken.

Against the current API every released mod is fine:

![doctor against Arbor 0.7.0](docs/media/doctor-ok.png)

Against an older API the result matches each mod's own `requires-arbor` line, now with the exact missing symbols:

![doctor against Arbor 0.3.0](docs/media/doctor-old.png)

`--json game-update.json` writes the ok and broken lists; `--disable-broken` moves broken jars to `mods-disabled/<time>/`
next to the mods folder (never deletes). Limits: method return types are not compared (the argument list is), and a
call made through reflection with a name built at run time is not seen.

![switching broken mods off](docs/media/doctor-disable.png)

## Lint

`pack lint` checks the pack file and its lock before publishing. Errors always fail; `--strict` makes warnings fail
too, for CI.

![pack lint before locking](docs/media/lint-nolock.png)
![pack lint with problems](docs/media/lint-problems.png)
![a clean pack](docs/media/lint-clean.png)

| Code | Level | Finds |
|------|-------|-------|
| L001 | error | a private, loopback or link-local address or a `.local` / `localhost` name anywhere in the pack or lock (a LAN host must never be published) |
| L002 | warn | a public IP address in a URL instead of a host name |
| L003 | warn | an `http://` URL (use https; the hash still protects the jar) |
| L004 | error | the pack file breaks its schema |
| L005 | error | a mod whose hash is not pinned (no lock, or no sha256 in it) |
| L006 | error | the lock is stale (other version or mod list) |
| L007 | warn | a version that is not pinned (`unknown`, `latest`, ranges) |
| L008 | warn | a jar file name that does not start with the mod id |
| L009 | warn | a pinned config key that is personal or undeclared |
| L010 | error | one mod id in both lists with different versions |

`--json file` writes the findings. A bare dotted quad in prose is only reported when it is a private address, because
`26.3.1.2` is also a version.

## Resource pack

The pack file's `resource_pack` object (`{"file": "resourcepacks/world.zip", "required": true, "prompt": "..."}`, or a
`url`) says what the game and Arbor push today: `resource-pack`, `resource-pack-sha1`, `resource-pack-id`,
`require-resource-pack` and `resource-pack-prompt` in `server.properties`.

![pack lock pins the pack's sha1](docs/media/rp-lock.png)

- `pack lock` pins `sha1` (what the game verifies), `sha256`, the size and a stable id (a UUID derived from the pack
  name and the sha1, so a changed pack makes clients download it again). A zip without `pack.mcmeta` is refused. A
  url-only pack is downloaded once to hash it.
- `pack verify` re-hashes the local zip against the lock, so a pack edited after locking is DRIFT.
- `pack publish` copies the zip to `resourcepack/<sha1>.zip` and the feed carries `url`, `sha1`, `size`, `id`,
  `required` and `prompt`; `pack serve` serves it like everything else in the folder.
- `pack resourcepack props|apply --server <dir> [--base-url <where the folder is served> | --url <url>]` prints or
  writes the properties. Other lines stay, one `.bak-<time>` copy is kept, and the URL must be absolute.

![pack verify with a resource pack](docs/media/rp-verify.png)
![the feed's resource_pack](docs/media/rp-feed.png)
![writing server.properties](docs/media/rp-apply.png)

Proven against a real Arbor server (`tools/real-pack-push-check.sh`): the pack tool locks, publishes and serves the
zip and writes `server.properties`; the real server pushes it; Arbor's test bot receives the push and fetches the pack
from `pack serve`, and the sha1 matches.

![the real push](docs/media/real-push.png)

## Proven against a real Arbor server

`tools/real-server-check.sh` starts a real Arbor server (built from Arborworks/arbor#92, the download endpoint) with
three client mods and the endpoint on loopback, runs `pack update --from-server` against it from a folder with a
different mod, and checks that the folder's fingerprint equals the one the server logs. No mismatch was found: the
endpoint's `/modset.txt` and `/mods/<sha256>.jar` are read as the spec describes.

![from-server against a real server](docs/media/real-server.png)

## Docs

- [docs/pack-format.md](docs/pack-format.md): the pack file and lock file, versioned.
- The fingerprint and the handshake are specified in Arbor's `docs/mod-set-sync.md`; `tests/test_core.py` runs that
  document's test vectors.

## Safety rules

Nothing here deletes a mod or touches a world. Every state-changing command has `--dry-run`: `init`, `add`,
`lock`, `publish`, `bundle`, `update`, `profile create|remove`, `doctor --disable-broken`, `config apply` and
`resourcepack apply`. It runs the same checks, says what would change and writes nothing (`publish` and `bundle` build
their result in a temporary folder and throw it away). Files are written atomically (temp file, then rename), and the
tools only read jars.

## Tests

```
python3 -m unittest discover -s tests
```

`tests/fixtures` holds real jars from the released Arborworks mods (MIT, each from its GitHub release), so the
tests read genuine `arbor-mod.properties` files and class files.

MIT licensed.
