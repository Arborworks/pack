# Pack file and lock file

Both are JSON, UTF-8, with a `format` field naming the version. A change that old readers cannot read is a new
format number, never an edit.

## `arbor-pack.json` (format `arbor-pack/1`, edited by people)

```json
{
  "format": "arbor-pack/1",
  "pack": "smp",
  "version": "1.2.0",
  "minecraft": "26.3",
  "arbor": "0.7.0",
  "whatsnew": "Homes now work across dimensions.",
  "client": [
    {"id": "homes", "version": "0.1.0", "file": "mods/homes-0.1.0.jar",
     "url": "https://example.org/homes-0.1.0.jar"}
  ],
  "server": [
    {"id": "economy", "version": "0.2.0", "file": "mods/economy-0.2.0.jar"}
  ],
  "config": {"economy": {"startingCoins": "10"}}
}
```

| Field | Meaning |
|-------|---------|
| `pack` | Pack name, `[a-z0-9_-]{1,64}`. |
| `version` | Pack version, dotted numbers with an optional `-suffix` (`1.2.0`, `2.0-rc1`). |
| `minecraft`, `arbor` | The game version and the lowest Arbor the pack was tested with. |
| `whatsnew` | Optional text shown after an update. |
| `client` | The client set: the jars a player must run (what Arbor calls the client set). |
| `server` | Server-only mods. They never change the fingerprint. |
| `*.id`, `*.version` | Must equal the jar's `arbor-mod.properties`; `pack lock` refuses a mismatch. |
| `*.file` | Path inside the pack folder (relative, no `..`). |
| `*.url` | Optional published download URL for this mod (a mirror; the server's own endpoint stays the default). |
| `config` | Optional per-mod values the pack pins. Carried into the lock; not yet applied by any tool. |

A mod needs a `file` or a `url`. Duplicate ids within one list are refused.

## `arbor-pack.lock.json` (format `arbor-pack-lock/1`, written by `pack lock`)

The same lists with every mod pinned (`id`, `version`, `sha256`, `size`, `file`, optional `url`), sorted by id,
plus `client_fingerprint` and `server_fingerprint`: the `arbor-fp1` code of each list, computed exactly as in
Arbor's `docs/mod-set-sync.md` section 2. Commit the lock; `pack verify` compares jars to it.

Hash pinning is the point: a rebuilt jar with the same version number is reported as `DRIFT`.
