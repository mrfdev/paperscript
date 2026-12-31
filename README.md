# PaperScript

**PaperScript 5.3.0 build 057 · 2026-12-29**

PaperScript uses the PaperMC Fill v3 downloads service to stage Paper JARs on demand. It verifies each download and publishes the versioned JAR beside the one already in use. Start, stop, and restart the server through your usual workflow.

**New in 5.3.0** · [`status`](#status) shows what ran last, what should launch next and which action to take. Use [`status --offline`](#offline-status) during an outage and [`doctor`](#doctor) to check a server without changing its files.

On **2026-12-27**, PaperMC listed [26.3 build 278](https://fill.papermc.io/v3/projects/paper/versions/26.3/builds) as `STABLE` and [26.4.1 build 91](https://fill.papermc.io/v3/projects/paper/versions/26.4.1/builds) as `BETA`. The bundled launcher stays on 26.3. See [Testing Paper 26.4.1 Beta](#testing-paper-2641-beta) to try the preview separately.

It is designed for the layout where your server root stays readable, while PaperScript keeps its own files in a visible `paperscript/` directory:

```text
/anydirectory/
/anydirectory/server.properties
/anydirectory/Paper-26.3-278.jar
/anydirectory/paperscript.sh
/anydirectory/paperscript/
/anydirectory/paperscript/paperscript.py
/anydirectory/paperscript/config.example.json
/anydirectory/paperscript/config.json
/anydirectory/paperscript/state.json
/anydirectory/paperscript/last-launched-jar.txt
/anydirectory/paperscript/cache/
/anydirectory/paperscript/downloads/
/anydirectory/paperscript/backups/jars/26.3/
/anydirectory/paperscript/locks/
/anydirectory/paperscript/logs.log
/anydirectory/paperscript/todo.log
```

This keeps staging-tool clutter out of the server root and makes the disposable cache, download workspace, and logs easy to clean. Preserve `config.json`, `state.json`, `last-launched-jar.txt`, and the tracked PaperScript source files unless you intentionally want to reset them.

## Why Python Instead Of Bash

Python is the best fit here for this project:

- It works well on modern macOS and Ubuntu without needing `jq`, npm packages, or extra shell tooling.
- JSON, version sorting, checksums, prompts, logging, and future expansion are much easier to keep readable.
- The runtime stays small: one Python script plus one tiny shell launcher.
- It is much easier to maintain than a large Bash script once features like status views, integrity checks, cleanup, and per-server config exist.

Bash still has a place here, which is why the launcher remains a simple `paperscript.sh`.

## Features

- Uses the PaperMC Fill v3 API.
- Sends a custom User-Agent by default:
  `mrfloris-PaperScript/2.0 (https://github.com/mrfdev/PaperScript)`
- Finds the latest stable Paper version and latest stable build automatically.
- Can inspect and stage the latest preview release that is newer than the current stable line, preferring `BETA` and falling back to `ALPHA`.
- Stages a newer same-version build from the configured update channel (default `STABLE`) only when the command is run manually.
- Prompts before staging a newer or older Minecraft version family.
- Supports forced re-download of the same build with `--force`.
- Requires the Paper API size and SHA-256 before staging and never writes beyond the declared size.
- Recomputes every requested latest-version/channel policy, or revalidates an explicitly requested exact build, against fresh Paper API data immediately before staging; cached metadata is never artifact authorization.
- Preflights server-root write access, durable directory sync, and enough free space for the JAR plus a safety reserve.
- Verifies the exact private staging inode against the API size/SHA-256 and checks its executable manifest, Main-Class bytecode, and every ZIP entry CRC.
- Stores staged-build identity and SHA-256 in `state.json` for later fail-closed `verify` checks.
- Caches Paper API metadata locally through an owner-checked, descriptor-bound directory and atomic private regular files so repeated read-only release checks are faster.
- Escapes untrusted terminal controls from API, HTTP, and other dynamic text before console or log output.
- Publishes the verified download atomically as `Paper-<version>-<build>.jar` without replacing an existing JAR.
- Uses the launcher's atomic `last-launched-jar.txt` marker to protect the JAR selected for the last start.
- Keeps the last-launched JAR plus the newest staged JAR in the server root by default.
- While a launcher/JVM run is in flight, temporarily protects its one prior rollback JAR as well.
- Archives older exact same-version numeric builds under `paperscript/backups/jars/<version>/` and keeps five by default.
- Provides explicit `cleanup --server-jars --keep N --dry-run` reconciliation.
- Serializes staging and root-JAR cleanup with a per-server lock.
- Refuses overlapping launcher runs with a fail-closed lock held for the JVM lifetime.
- Detects likely running servers and checks the exact tmux session name without controlling either.
- Uses [pastel terminal colors](#terminal-colors) for check results and command hints, with plain text for logs and pipes.
- Offers summary, compact and full status views, including offline access to local checks and dated release data.
- Diagnoses launcher settings, Java, permissions, free space, recorded checksums and PaperMC access with `doctor`.
- Keeps each target server's runtime files isolated inside that server's `paperscript/` directory.

## Requirements

- macOS or Linux
- Bash for the shell launchers
- Python `3.9+`
- `python3` available on your path
- `lsof` and `ps` for the optional read-only running-server checks
- `tmux` for the optional session check in `status --full` and `doctor`
- `java` on `PATH` for the compatibility check in `doctor` and for launching the server. Staging and verification work without Java.

No third-party Python packages are required.

## Setup

For a central checkout that targets an existing server, clone separately and pass the server root explicitly:

```bash
git clone https://github.com/mrfdev/PaperScript.git /opt/PaperScript
cd /opt/PaperScript
chmod +x paperscript.sh paperscript/paperscript.py
./paperscript.sh --server-dir /srv/minecraft/live doctor --offline
./paperscript.sh --server-dir /srv/minecraft/live status
```

For the compact layout shown above, place `paperscript.sh` and the tracked `paperscript/` directory directly in the server root. Do not run from a child checkout without `--server-dir`, because the current working directory is the default target.

When you supply `--server-dir`, suggested commands include the resolved server path, quoted for the shell. For example, a check against `/srv/minecraft/Live Server` keeps that target in the suggested update command.

```bash
./paperscript.sh --server-dir '/srv/minecraft/Live Server' update --dry-run
```

If you want to initialize or repair the runtime files manually:

```bash
./paperscript.sh --server-dir /srv/minecraft/live init
```

In a compact in-root installation, the shorter `./paperscript.sh init` is equivalent. App startup may create target-local config, directories, and logging scaffolding; `init` asks before creating or repairing its remaining runtime files.

## Refreshing An Existing Live Server

If you already run a live server and want to replace an older local PaperScript checkout with a fresh copy from GitHub, the normal safe path is:

```bash
./paperscript.sh --server-dir /srv/minecraft/live status
./paperscript.sh --server-dir /srv/minecraft/live update --dry-run
./paperscript.sh --server-dir /srv/minecraft/live update
```

These examples assume a central checkout. In the compact in-root layout, omit the repeated `--server-dir` option.

PaperScript remains a drop-in component for server roots launched through `1MB-start.sh` and `1MB-minecraft.sh`. Refresh `paperscript.sh` and `paperscript/paperscript.py` together; replacing the shell launcher alone does not update the Python implementation. The tracked `paperscript/config.example.json` and `paperscript/LICENSE` can also be refreshed in place. This does not require a launcher edit, config migration, new package, or new command-line option. Preserve the server-local `paperscript/config.json`, `paperscript/state.json`, and `paperscript/last-launched-jar.txt`; the file locations, marker format, numeric JAR naming contract, and manual-start behavior are unchanged.

For servers that use numeric filenames such as `Paper-26.3-278.jar`, PaperScript detects the newest local build and stages the latest eligible build beside it. The bundled `1MB-minecraft.sh` selects the greatest numeric build for its configured Minecraft version on the next manual start.

Keep your local `paperscript/config.json`, `paperscript/state.json`, and `paperscript/last-launched-jar.txt` when refreshing the checkout. In particular, review changes to:

- `default_channel`
- `check_latest_channel_only`
- `tmux_session`

Copy the tracked source files into the existing directory. Do not replace the entire runtime directory with another server's copy or delete it: that would overwrite or discard these per-server preferences and launcher/staging records.

PaperScript always stages the canonical `Paper-<version>-<numeric-build>.jar` name. Legacy names such as `Paper-26.3.jar` remain launcher fallbacks, but PaperScript never overwrites them.

If you intentionally want a fresh runtime, start once with the bundled `1MB-minecraft.sh` before root-JAR cleanup. Until a valid marker exists, staging succeeds but automatic root cleanup is deliberately deferred.

## Quick Start

From the server root, check the current state and preview the changes. If you use a central checkout, add `--server-dir /path/to/server` to each command.

```bash
./paperscript.sh status
./paperscript.sh update --dry-run
```

Upgrading from 5.2.2? PaperScript keeps your saved view. Try `./paperscript.sh status --summary`, then set `"default_status_view": "summary"` in `paperscript/config.json` if you want it every time. For a first check without writing any files, run `./paperscript.sh doctor --offline`.

Review the proposed download, archive moves and permanent deletions. When ready, stage the latest eligible build for the launcher's Minecraft version on the configured channel (`STABLE` by default). Running `./paperscript.sh` without a command also runs `update`.

```bash
./paperscript.sh update
```

If the bundled launcher has already recorded a selection, check the JAR it should use on the next manual start. On a fresh installation without a launcher marker, use `verify` to check the newest managed JAR.

```bash
./paperscript.sh verify --next
```

Force a re-download and verification of the latest build on that update channel for the launcher family:

```bash
./paperscript.sh --force update
```

Inspect the latest preview release beyond stable:

```bash
./paperscript.sh experimental
```

Download that preview build:

```bash
./paperscript.sh experimental --download
```

## Commands

Run `./paperscript.sh --help` to see the installed release, its date, and the available commands.

### `update`

Running `./paperscript.sh` with no command runs `update`. It checks the server directory, finds the latest build for the selected Minecraft family on `check_latest_channel_only` (`STABLE` by default), and stages it beside existing JARs when appropriate. It uses the family recorded by the launcher marker, falling back to the newest managed JAR when the marker is unavailable. Changing `default_channel` alone does not change `update`.

Behavior:

- If no managed Paper JAR or usable launcher family is detected, it offers the latest build on the configured update channel.
- If the launcher-selected version has a newer build on the configured update channel, it stages that build, unless `allow_same_version_build_upgrade` is disabled.
- If the selected build is already staged, `--force update` re-downloads and verifies it without replacing the existing file.
- If that family has no build on the configured update channel, it reports that fact and stages nothing. A beta-only family requires `check_latest_channel_only: "BETA"` to follow beta builds with bare `./paperscript.sh`.
- `update` stays on the launcher-selected Minecraft version even when a newer family exists. To request another family, use `download --version ...`, `stable --download`, `experimental --download`, or the interactive browser. Change the launcher's `_minecraftVersion` yourself before starting that family.
- Release selection uses fresh API data, including when it reports that no newer build is available.
- After fetching fresh API metadata and before downloading JAR bytes, PaperScript confirms that the server root can create a private file and durably sync directory entries. It also requires enough free space for the API-declared JAR size plus at least 64 MiB of remaining headroom (or 10% of the JAR size when that is larger).
- The response is capped at the API-declared size. The exact on-disk inode must match that size and SHA-256, contain one executable JAR manifest and its Main-Class bytecode, and pass CRC/decompression checks for every ZIP entry.
- The verified file is mode `0644`, fsynced, then atomically published under its numeric build filename without overwriting any path that appeared concurrently.
- PaperScript never asks to stop the server and contains no stop/kill path.
- After staging, valid launcher identity enables bounded root cleanup; missing/invalid identity defers cleanup without guessing.
- `update --dry-run` includes the proposed JAR in the retention calculation. It lists the JARs to keep, each move to the archive and each archived file that would be permanently deleted. If the archive already contains a matching filename, the preview distinguishes removal of an identical root copy from a conflict that stops cleanup.
- If cleanup is disabled or the launcher marker is unusable, the preview explains why cleanup would be skipped.
- The same preview applies to `download`, `stable --download` and `experimental --download`. It distinguishes a new download from reusing an existing target or rechecking it with `--force`. The real run recalculates the plan because the server directory or available builds may have changed.
- A staging preview leaves JARs, archives and staging records untouched. Config, logs and API cache files may still be written. Disk-space, write-access and directory-sync preflight checks run only during an actual download.

Examples:

```bash
./paperscript.sh
./paperscript.sh update
./paperscript.sh --force update
./paperscript.sh update --dry-run
./paperscript.sh --no-color update
./paperscript.sh --server-dir /srv/mc/live update
```

### `status`

`status` shows local information before looking up releases. Start with **Last launched** and **Next launch**. A pending build takes effect on the next manual start. The process line shows likely matching PIDs, which cannot prove which JAR a running JVM loaded.

| Command | What it shows |
| --- | --- |
| `./paperscript.sh status` | Your saved view. New configs default to `summary`. |
| `./paperscript.sh status --summary` | Server, process, update channel, launch plan, recorded checksum, releases and a suggested next step. |
| `./paperscript.sh status --compact` | Launch plan and update result. Looks up just the selected family when known and skips hashing, the release list and storage details. |
| `./paperscript.sh status --full` | Adds paths, server port, tmux, full digests, channels, retention, archive counts, cache settings and command hints. |
| `./paperscript.sh status --json` | [Versioned JSON and exit codes](#machine-readable-status) for scripts. Add `--offline` to skip network requests and all writes. |

For example, the launcher last selected 26.3 build 270. You staged build 278 and also downloaded a newer preview in another family. The marker keeps the next launch prediction on 26.3.

```text
Last launched         : Paper-26.3-270.jar
Next launch           : Paper-26.3-278.jar (pending next manual start)
Newest local JAR      : Paper-26.4.1-91.jar
```

The prediction uses the highest numeric build for the version in `paperscript/last-launched-jar.txt`. If a readable `1MB-minecraft.sh` now targets a different version, check the launcher before starting. If the marker is absent, the prediction is unknown and the update comparison uses the newest managed JAR. Tied build numbers are reported as ambiguous.

**Recorded SHA-256** checks the JAR named in `state.json` against the locally saved digests. Check the filename on that line, especially after staging a preview. Use [`verify --next`](#verify) for a fresh PaperMC checksum of the predicted JAR. A local mismatch calls for investigation before starting the server.

#### Offline status

```bash
./paperscript.sh status --offline
./paperscript.sh status --offline --full
./paperscript.sh --server-dir /srv/mc/live status --no-metadata-cache
```

`status --offline` reads local files and checks local processes without contacting PaperMC, creating directories, updating config, writing logs or refreshing the cache. Use `--no-metadata-cache` with `--offline` to ignore saved release data too.

Normal `status` can use recent metadata for 300 seconds by default. **Release data** identifies live responses and the age of cached data. If a lookup fails, the local report remains available. In offline mode or after a failed lookup, **Last known** shows a previously cached build for the selected version and update channel when available. Expired entries are marked `stale cache`. **Update status** stays `unknown`, even when the cached number matches the local JAR.

A successful human-readable local report exits `0`, including during an outage. Use `doctor` for a live connectivity check with a failing exit code. Staging and `verify` always require fresh metadata. Only `status` and `doctor` accept `--offline`.

#### Machine-readable status

`status --json` prints one JSON object on stdout, even with `--quiet`, `--debug-http` or `--color`. It selects the summary comparison independently of the saved text view. Use it alone or with global options. Combining it with `--compact`, `--summary` or `--full` is a usage error. **`cleanup --json` still selects config and state files for deletion.**

Capture the exit code before piping the report to another program. This example also works in a shell with `set -e`.

```bash
code=0
report=$(./paperscript.sh status --json --offline) || code=$?
printf 'PaperScript exit %s\n' "$code"
printf '%s\n' "$report" | python3 -m json.tool
```

Only `status --json` uses these outcome codes. Codes 10–12 describe normal decisions. Status never stages a JAR or launches a server.

| Exit | `outcome` | Meaning |
| ---: | --- | --- |
| 0 | `current` | The comparison build matches the selected channel and no different next launch is known. |
| 10 | `update_available` | An allowed newer build exists in the selected family, or a first install is available. |
| 11 | `staged` | The latest matching build is already present and differs from the last launch. It takes effect on manual start. |
| 12 | `no_op` | No matching channel build, local build ahead, or same-version upgrades disabled for a newer build. |
| 20 | `mismatch` | A local issue needs attention. Inspect `local.issues` and run `doctor --offline`. |
| 21 | `degraded` | Explicit offline mode or incomplete release lookup. The comparison is unknown. |
| 22 | `invalid_config` | PaperScript could not load or validate `config.json`. |
| 1 | `error` | Other local setup or I/O error, such as a missing server directory. |
| 130 | `interrupted` | The command caught a keyboard interrupt. |

Invalid CLI syntax exits `2` with usage text on stderr. Once setup succeeds, a local mismatch takes priority over an outage. A complete comparison checks for a newer eligible build before returning `staged`. Read `local.pending` separately to see whether a manual start would select a different JAR. A newer Minecraft family alone never triggers an upgrade.

**Schema version 1** has five top-level fields. Check the integer `schema_version` before using the report and ignore unknown fields. `outcome` is a string and `exit_code` is the integer returned to the shell. The `local` and `releases` objects are both `null` for exits 1, 22 and 130. Unavailable individual values are `null`.

- `local` includes `server_dir`, optional `server_name`, `channel`, `allow_same_version_build_upgrade`, `launcher_version` and `process_ids` (integer list, empty if none detected, `null` if disabled). Process arguments are omitted.
- `local.last_launched`, `next_launch`, `newest` and `basis` use the shape `{"name":"Paper-26.3-278.jar","version":"26.3","build":278}`. A legacy build can be unknown. `basis` identifies the JAR used for comparison. Missing or conflicting launch information leaves `next_launch` and the boolean `pending` unknown.
- `local.recorded_jar` names the file checked against saved digests. `checksum` is `match`, `mismatch`, `unrecorded` or `unavailable`. The `issues` array can contain `invalid_marker`, `ambiguous_launch`, `launcher_version`, `invalid_state` or `checksum_mismatch`. A missing first-launch marker or unrecorded digest alone is allowed. Use `verify` for fresh artifact verification.
- `releases.source` is `live`, `cache`, `mixed`, `offline` or `unavailable`. `oldest_cache_age_seconds` is the age in whole seconds of the oldest entry used in a completed comparison.
- `releases.stable`, `latest` (configured channel across families), `family` (configured channel for `basis`) and `preview` use the shape `{"version":"26.3","build":278,"channel":"STABLE"}`. All four are `null` offline or after a failed lookup. Only then can `last_known` contain a historical `release`, integer `age_seconds` and boolean `stale`. History never determines an update outcome.

JSON status requires an existing server directory. It leaves config, logs, state and JARs untouched. Online lookups may refresh metadata unless you pass `--no-metadata-cache`.

### `doctor`

Run this before staging, on a fresh install or when the launch plan looks wrong. Both modes are read-only. They never source the launcher, run a JAR, send tmux keys, take a staging lock or write to the server directory.

```bash
./paperscript.sh doctor
./paperscript.sh doctor --offline
./paperscript.sh --server-dir /srv/mc/live doctor --timeout 5 --tmux-session production
```

| Check | What to look for |
| --- | --- |
| Python, config and state | Python 3.9+, valid JSON, supported settings and a recorded JAR that belongs to this server. Fix reported errors in the named files. |
| Launcher and JARs | The literal `_minecraftVersion` in `1MB-minecraft.sh`, the marker, ambiguous builds, executable JAR entry points and recorded SHA-256 values. Before the first manual launch the marker can be absent. The doctor still checks the highest numeric JAR for the configured version. |
| Java | `java -version` on `PATH` against the detected Paper and launcher requirements. The bundled launcher requires Java 26. Check a custom `_javaBin` separately. |
| Permissions and disk | Access to the server and existing runtime paths, plus space for a new JAR and a reserve of 64 MiB or 10%, whichever is larger. The estimate uses release metadata when available, otherwise a local JAR size or just the reserve. Staging repeats the actual write and space checks. |
| PaperMC | A live metadata request that bypasses the cache. `--offline` skips it. Neither mode downloads a JAR. |
| tmux | An exact session-name lookup. If you do not use tmux, you can ignore this warning. |

`[PASS]` means the check succeeded. `[WARN]` calls out an optional or incomplete check. `[SKIP]` marks the network check in offline mode. `[FAIL]` identifies a problem to fix. The final count gives exit code `1` for any failure and `0` otherwise. Invalid CLI arguments exit `2`. An unsafe runtime path or missing server directory can stop setup before the individual checks run.

### `stable`

Shows the latest `STABLE` Paper release overall and can stage it directly. It always uses `STABLE`, regardless of `default_channel` or `check_latest_channel_only`.

This is useful when you want a clear stable overview without running a full update flow first.

Examples:

```bash
./paperscript.sh stable
./paperscript.sh stable --download
./paperscript.sh --force stable --download
./paperscript.sh stable --download --yes --force
```

### `experimental`

This command name is kept for compatibility, but it now behaves like a preview-channel helper.

It checks versions newer than the current `STABLE` line from newest to oldest. Within each version, it prefers `BETA` and falls back to `ALPHA`; a newer alpha version can therefore take precedence over an older beta version. The stable baseline is independent of the configured update channel, so choosing beta updates does not hide the beta preview.

If the current stable release is already the newest line, PaperScript says so instead of pointing you at an older beta build from that same now-stable version.

For example:

- `Latest channels for stable version 26.3` means the channels that exist for `26.3`
- `Latest preview release` is only shown when a newer not-yet-stable line exists beyond the current stable release

Examples:

```bash
./paperscript.sh experimental
./paperscript.sh experimental --download
./paperscript.sh --yes experimental --download
./paperscript.sh experimental --download --yes
```

### `verify`

| Command | JAR checked |
| --- | --- |
| `verify` | Newest managed JAR across all Minecraft versions, including staged previews. |
| `verify --next` | Highest numeric build for the Minecraft version in `paperscript/last-launched-jar.txt`, using the same prediction as `status`. |

For example, if the launcher last selected `Paper-26.3-270.jar` and you staged both `Paper-26.3-278.jar` and `Paper-26.4.1-91.jar`, `verify --next` checks 26.3 build 278. Plain `verify` checks 26.4.1 build 91.

`verify --next` assumes the launcher's configured version is unchanged since the last launch. It follows the marker even if you have edited `_minecraftVersion`. Use `doctor` to check for a difference. A valid legacy marker can identify the version if a numeric build is available. If the marker is missing, invalid or changes during verification, or if the highest numeric build is missing or ambiguous, the command exits with status `1` without falling back to another version.

Both modes hold the per-server mutation lock, hash the selected JAR through a no-follow file descriptor and check that its path, inode, contents and selection remain unchanged. They compare every applicable digest in `state.json` and fetch a fresh SHA-256 for the exact build from the Paper API. The output also reports the recorded staging channel when available and the current API channel.

`verify` exits with status `0` only after the target remains stable and every applicable
digest matches. It exits with status `1` when the jar is missing or changes during the
check, recorded digest data is malformed or mismatched, the fresh API lookup fails or
cannot find the exact build, the API omits a valid SHA-256, or the jar differs from that
SHA-256. Optional historical state may be absent or name another jar; a matching fresh API
digest remains authoritative. Consequently, `verify` requires Paper API connectivity and
never treats cached metadata as sufficient verification.

Examples:

```bash
./paperscript.sh verify
./paperscript.sh verify --next
./paperscript.sh --server-dir /srv/mc/live verify --next
```

### `list-versions`

Lists every Paper version the API currently exposes, including its version group, support status and minimum Java version when available. PaperMC can mark a version as `SUPPORTED` while its newest build is still in `BETA`. Use `--channels` to check the release channel.

Examples:

```bash
./paperscript.sh list-versions
./paperscript.sh list-versions --channels
./paperscript.sh list-versions --channels --limit 10
./paperscript.sh --debug-http list-versions --channels --limit 10
```

With `--channels`, PaperScript shows the newest available build per channel for each version. It retries transient API and Cloudflare errors and continues past temporary per-version failures by default. Use `--limit` to query fewer versions or `--channel-delay-ms` to slow the request rate.

Use this view to see which versions have stable builds, whether a newer version has alpha or beta builds, and whether older versions such as `1.20.4` or `1.19.2` still have builds available.

### `inspect VERSION`

Shows the newest available build per channel for one specific version, then offers to download one when standard input is an interactive terminal. With redirected input, it only displays the builds.

If the selected build is already staged, PaperScript can offer a direct confirmation. An existing target is never overwritten: it is accepted only when its SHA-256 already matches PaperMC.

Examples:

```bash
./paperscript.sh inspect 26.3
./paperscript.sh inspect 1.20.4
./paperscript.sh inspect 1.19.2
```

### `explore`

Interactive version picker. It lists all available versions, lets you choose one by number, shows the newest builds for that version, and can then download it.

If the build you choose is already staged, `explore` can offer the same confirmation flow as `inspect`.

Examples:

```bash
./paperscript.sh explore
```

### `download`

Downloads, verifies, and stages a chosen version or exact build on demand.

Examples:

```bash
./paperscript.sh download --version 26.3
./paperscript.sh download --version 1.20.4
./paperscript.sh download --version 1.20.4 --build 123
./paperscript.sh download --version 26.3 --channel STABLE
./paperscript.sh --force download --version 26.3
./paperscript.sh --force download --version 26.3 --build 278
./paperscript.sh download --version 26.3 --build 278 --force --yes
```

Notes:

- `--version` downloads the newest build for that version on the selected channel.
- `--build` downloads that exact build number for the version, regardless of `--channel` or the configured default channel.
- When `--build` and `--channel` are omitted, the download channel comes from `default_channel` in `config.json`, which defaults to `STABLE`. This setting does not control bare `./paperscript.sh` or `update`.
- Version upgrades still prompt unless you add `--yes`.
- `--force` allows an already-selected build through the command flow, but never overwrites an existing target path.
- PaperScript refuses same-version build downgrades because `1MB-minecraft.sh` always chooses the greatest numeric build, so an older file could not become the next launch.
- Use `./paperscript.sh --force update` to re-download the current latest build on the configured update channel.
- Use `./paperscript.sh --force download --version <version> --build <build>` to re-download one exact build.

If staging stops before publication, retry the same download after resolving the cause. If the verified JAR appeared but `state.json` still names the previous build, review `status --offline` before restarting. The launcher can already select the new file. Use the exact `--force download` command above to recheck the published JAR and record its state without replacing it. A checksum mismatch requires investigation.

### `cleanup`

Removes selected local runtime files and caches, or explicitly reconciles versioned JARs in the server root.

Default behavior:

- `./paperscript.sh cleanup`
  Cleans the safe/default targets: `downloads/` and Python `__pycache__/`

Targets:

- `--downloads`
  Delete old download workspace files in `downloads/`
- `--backups`
  Delete all legacy top-level backup items while preserving the managed `backups/jars/` archive; `keep_backups` does not supply an implicit `--keep`
- `--backups --keep N`
  Keep the newest `N` backup files by modification time and remove older files. `cleanup --keep N` also selects this target.
- `--server-jars`
  Protect the valid launcher-marked JAR, greatest numeric next-start JAR, and any in-flight launcher rollback JAR, then archive older exact numeric builds for that same version
- `--server-jars --keep N`
  Use `N` as the steady-state matching-root limit (minimum `2`); omitting `--keep` uses `keep_server_jars`, which defaults to `2`. With the default limit, when last-launched and newest are the same file, only one physical JAR is needed. An active launcher may temporarily add one prior rollback JAR, so the safe transient maximum is normally `3`.
- `--server-jars --version VERSION`
  Restrict reconciliation to this version; it must agree with the launch marker target
- `--all`
  Clean downloads, legacy top-level backups, metadata cache, `__pycache__`, logs, and JSON state/config together. It never implies `--server-jars` and preserves `backups/jars/`.
- `--metadata-cache`
  Delete cached Paper API metadata and its corrupt-entry history in `cache/`
- `--pycache`
  Delete Python `__pycache__/` folders under the target server's `paperscript/` directory
- `--logs`
  Clear `logs.log`
- `--json` or `--config`
  Delete `config.json` and `state.json` so the next run starts fresh

Confirmation behavior:

- cleanup explains what will be removed
- cleanup asks for `y/N` confirmation by default
- `--yes` skips the prompt
- `--dry-run` lists both root-to-archive moves and exact archive-cap prunes without removing anything

`--server-jars` is fail-closed: it refuses to move anything when the launcher marker is missing, malformed, points outside the server root, identifies a symlink or legacy filename, or names another version. Other Minecraft versions, legacy names, partial downloads, malformed names, symlinks, plugin JARs, and unknown files are never managed. Run `--server-jars` separately from `--backups` or `--all`; combining them is rejected.

Examples:

```bash
./paperscript.sh cleanup
./paperscript.sh cleanup --all
./paperscript.sh cleanup --downloads
./paperscript.sh cleanup --backups
./paperscript.sh cleanup --metadata-cache
./paperscript.sh cleanup --backups --keep 10
./paperscript.sh cleanup --server-jars --dry-run
./paperscript.sh cleanup --server-jars --keep 2
./paperscript.sh cleanup --server-jars --version 26.3 --keep 2
./paperscript.sh cleanup --pycache
./paperscript.sh cleanup --logs
./paperscript.sh cleanup --json
./paperscript.sh cleanup --yes --downloads --pycache
./paperscript.sh cleanup --dry-run --json
```

### `init`

Creates or repairs local runtime files inside `paperscript/`.

It can create:

- `config.json`
- `state.json`
- `logs.log`
- `todo.log`
- `downloads/`
- `backups/`
- `cache/`

`init --dry-run` lists missing directories, files and pending config updates without creating directories, rewriting config or appending to logs. A normal `init` can create config, directories and logs at startup. It asks before the remaining repair actions unless you use `--yes`.

Examples:

```bash
./paperscript.sh init
./paperscript.sh --yes init
./paperscript.sh init --dry-run
```

## Terminal colors

PaperScript uses pastel colors automatically in iTerm2 and other detected true-color terminals. Ordinary text keeps your terminal's foreground color, so labels and results stand out. The text still identifies each result when colors are off.

| Color | Meaning |
| --- | --- |
| Blue `#93C5FD` | Information and field labels |
| Mint `#A7E6BC` | Passed checks, matching checksums and successful staging |
| Amber `#FFD28F` | Warnings, missing checksums, stale data and proposed deletions |
| Rose `#FF9EAD` | Failures and checksum mismatches |
| Lavender `#CDB4FF` | Suggested commands and routine dry-run steps |
| Gray `#A9B6C8` | Skipped checks, inactive counts and offline mode |

If a terminal shows plain text, try `--color` for one run. It overrides `NO_COLOR`, `TERM=dumb` and the per-server `no_color` preference. To opt in for a single server that inherits `NO_COLOR`, set `"color_theme": "pastel"` in its `paperscript/config.json`. You can still turn styling off with `--no-color` or `"no_color": true`. Logs, pipes and redirected output stay plain.

```bash
./paperscript.sh status --offline --color
./paperscript.sh doctor --color
./paperscript.sh update --dry-run --no-color
```

## Global Options

- `--server-dir PATH`
  Use a specific server directory instead of the current directory.
- `--contact VALUE`
  Legacy contact value used to build a `PaperScript/<version> (<contact>)` User-Agent when standard input is an interactive terminal and no full User-Agent override is set. It falls back to `PAPERSCRIPT_CONTACT`, then the `contact` config value.
- `--user-agent VALUE`
  Full custom User-Agent header. Precedence is this option, `PAPERSCRIPT_USER_AGENT`, then the `user_agent` config value. Without a full override or interactive legacy contact, PaperScript uses the built-in default.
- `--tmux-session NAME`
  Exact tmux session name for `status --full` and `doctor`. Precedence is this option, `PAPERSCRIPT_TMUX_SESSION`, the config value, then `mcserver`.
- `--timeout SECONDS`
  HTTP timeout in seconds. Default comes from `config.json` and is `30` unless changed.
- `--debug-http`
  Log HTTP request attempts and retries for Paper API troubleshooting.
- `--no-metadata-cache`
  Bypass the local Paper API metadata cache for this run.
- `--offline`
  Run `status` or `doctor` with local checks only and no runtime writes. Works before or after either command.
- `--yes`
  Accept prompts automatically where it is safe to do so.
- `--force`
  Allow the same build to be selected again. PaperScript still refuses to overwrite an existing JAR whose checksum differs.
- `--dry-run`
  Preview downloads, moves and archive deletions without changing JARs. These previews can write runtime files. `init --dry-run` previews setup without any writes.
- `--quiet`
  Suppress normal console output. `status --json` still emits its report. `doctor`, `status --offline`, `status --json` and `init --dry-run` skip the activity log entirely.
- `--color`, `--no-color`
  Enable or disable [terminal colors](#terminal-colors) for one command.

You can put global options before or after the command, including `--debug-http` and `--no-metadata-cache`. These two examples are equivalent.

```bash
./paperscript.sh --yes --force stable --download
./paperscript.sh stable --download --yes --force
```

PaperScript is intended for manual invocation. This project does not recommend cron or unattended staging.

For API troubleshooting, a good pattern is:

```bash
./paperscript.sh --debug-http --timeout 5 stable
./paperscript.sh --debug-http list-versions --channels --limit 10
./paperscript.sh --no-metadata-cache --debug-http stable
```

## How Server Directory Detection Works

PaperScript uses this behavior:

- If you pass `--server-dir`, that path is used.
- If you run from a normal directory, the current working directory is treated as the server directory.
- If the current directory is the directory containing `paperscript.py` and is named `paperscript` (case-insensitive), its parent is treated as the server directory. Merely invoking a script located there from another directory does not change the target.

That makes this work naturally:

```bash
cd /server
./paperscript.sh update
```

and also:

```bash
cd /server/paperscript
python3 paperscript.py update
```

## Running Server Detection

`status` performs read-only checks for a likely matching Java process, even when `server.properties` is absent.

With `auto_detect_server_by_port` enabled, it first uses the `server-port` value from `server.properties` (default `25565` when absent) and looks for a Java process listening on that exact TCP port. That makes it safer on a machine that runs several Minecraft servers at once.

If port-based detection does not find anything and `fallback_process_detection` is enabled, it falls back to:

- jar-name matching
- command-line matching
- working-directory matching

Detection never controls that process. Staging does not run a stop command, send tmux keys, send Unix signals, start Java, or restart a tmux session. Stop the server manually through your normal CLI/tmux workflow when you are ready, then run `1MB-minecraft.sh`; it will select the greatest numeric build for its configured version.

Examples:

```bash
./paperscript.sh --tmux-session production status --full
PAPERSCRIPT_TMUX_SESSION=test-server ./paperscript.sh doctor --offline
```

## Logging And Runtime Files

Normal online `status` can create runtime directories, update config, log output and cache metadata. `status --offline`, `doctor` and `init --dry-run` leave these files untouched. PaperScript stores its runtime files inside the visible `paperscript/` directory.

- `paperscript/config.example.json`
  Tracked config template for the repo
- `paperscript/config.json`
  Local per-server config, intentionally ignored by git
- `paperscript/state.json`
  Last staged jar information, intentionally ignored by git
- `paperscript/last-launched-jar.txt`
  Exact basename selected by the customized `1MB-minecraft.sh`, written atomically immediately before Java starts; a nonzero JVM exit restores the previous valid marker
- `paperscript/.launcher-marker-rollback`
  Previous launcher marker retained while the JVM runs so a failed launch can restore it; do not remove it while a launch is in flight
- `paperscript/logs.log`
  Activity log
- `paperscript/downloads/`
  Legacy/diagnostic download workspace; active staging uses one private hidden temp inode in the server root so publication stays on the same filesystem
- `paperscript/cache/`
  Cached Paper API metadata used only to speed up discovery and read-only checks. PaperScript rejects unsafe cache directories and leaves, binds cache I/O to an opened directory descriptor, and freshly recomputes the requested staging policy.
  Before replacing a corrupt entry with a validated response, PaperScript saves a diagnostic sample in `corrupt-cache.json` in the configured cache directory. This owner-only file (mode `0600`) keeps the last four samples within 96 KiB. Each entry records `leaf`, UTC `saved_at`, original byte `size` and `prefix_base64` for the first 16 KiB. Treat samples as private, untrusted data. Entries over 8 MiB are rejected as oversized. Valid expired metadata rotates normally without a sample.
  If the diagnostic file is unsafe or cannot be saved, the corrupt entry stays in place and the validated response is still available to the command. Offline checks and failed requests leave the affected entry alone. Copy the history elsewhere before `cleanup --metadata-cache` or `cleanup --all` if you need to keep it.
- `paperscript/backups/jars/<version>/`
  Bounded archive of older exact numeric Paper builds moved out of the server root
- `paperscript/locks/`
  Per-server advisory staging/cleanup lock plus the fail-closed active-launch guard
- `paperscript/todo.log`
  Deferred future ideas for the project

These runtime files are isolated on purpose so the server root stays clean and different `--server-dir` targets keep separate config, state, cache, logs, archive, marker, and lock files without git noise.

If an older central checkout kept `config.json` or `state.json` beside `paperscript.py`, the first run against a separate `--server-dir` prints a migration warning and leaves those legacy files untouched. Review and manually copy only the settings/state that belong to that target; PaperScript does not guess which server shared legacy state belongs to.

## Config Defaults

PaperScript creates `paperscript/config.json` automatically if it does not exist yet.

The repo includes a tracked template at [paperscript/config.example.json](./paperscript/config.example.json).

Current default config:

```json
{
  "server_name": null,
  "tmux_session": "mcserver",
  "default_channel": "STABLE",
  "check_latest_channel_only": "STABLE",
  "allow_same_version_build_upgrade": true,
  "keep_backups": 10,
  "keep_server_jars": 2,
  "keep_archived_jars": 5,
  "reconcile_server_jars_after_stage": true,
  "http_timeout_seconds": 30,
  "status_show_all_channels": true,
  "log_file": "logs.log",
  "backup_dir": "backups",
  "downloads_dir": "downloads",
  "metadata_cache_dir": "cache",
  "metadata_cache_enabled": true,
  "metadata_cache_ttl_seconds": 300,
  "confirm_before_force_download": true,
  "confirm_before_downgrade": true,
  "auto_detect_server_by_port": true,
  "fallback_process_detection": true,
  "quiet": false,
  "no_color": false,
  "color_theme": "default",
  "default_status_view": "summary",
  "command_hint_mode": "auto",
  "release_link_mode": "auto",
  "debug_http": false,
  "http_retries": 2,
  "http_retry_backoff_seconds": 1.5,
  "list_versions_channel_delay_ms": 150,
  "list_versions_continue_on_error": true
}
```

Useful per-server settings:

- `server_name`
  Friendly label for status output
- `tmux_session`
  Exact session name to check in `status --full` and `doctor`
- `keep_backups`
  Threshold used by `status` to suggest trimming legacy backup files. To retain that many files, pass `cleanup --backups --keep N` explicitly; `cleanup --backups` alone deletes all legacy backup items.
- `keep_server_jars`
  Steady-state exact same-version numeric JAR limit (minimum `2`): valid last-launched plus greatest numeric next-start JAR. One in-flight launcher rollback JAR may temporarily exceed it.
- `keep_archived_jars`
  Maximum exact numeric Paper JARs retained per version under `paperscript/backups/jars/` (minimum `1`)
- `reconcile_server_jars_after_stage`
  Archive older matching root JARs after a successful stage, but only when launcher identity validates
- `default_channel`
  Default channel for `download --version` when neither `--channel` nor an exact `--build` is supplied. Defaults to `STABLE`.
- `check_latest_channel_only`
  Channel followed by bare `./paperscript.sh`, `update`, and the update comparison in `status`. Defaults to `STABLE`; use `BETA` in a server's local config to follow beta builds for that server's selected Minecraft family. The `stable` command and preview baseline remain `STABLE`.
- `metadata_cache_enabled`
  Enable or disable the local Paper API metadata cache. Cached metadata can influence display and preliminary selection, but fresh API data recomputes every latest-build policy and authenticates every exact-build staging operation.
- `metadata_cache_ttl_seconds`
  How long cached metadata stays valid for release discovery. Defaults to `300` seconds. Only the offline or degraded status display can show older data, labelled as stale.
- `quiet`
  Suppress normal console output while retaining the activity log
- `no_color`
  Disable ANSI colors by default
- `color_theme`
  `default` uses pastel blue labels, `soft` uses teal labels, and `high-contrast` uses the terminal's bright ANSI palette. The first two fall back to ANSI colors without detected true-color support. `pastel` explicitly enables 24-bit colors in the terminal for this server.
- `default_status_view`
  `summary` (default), `full` or `compact`. A command-line view flag overrides it for one run.
- `command_hint_mode`
  `auto` suggests a next step in the summary, `always` expands the list of commands there and `never` hides command hints.
- `release_link_mode`
  `auto`, `always`, or `never`
- `debug_http`
  Log HTTP request attempts and retries
- `http_retries`
  Retry count for transient API or Cloudflare errors
- `http_retry_backoff_seconds`
  Base retry delay before exponential backoff
- `list_versions_channel_delay_ms`
  Delay between per-version channel lookups during `list-versions --channels`
- `list_versions_continue_on_error`
  Continue past temporary per-version failures instead of aborting the whole listing

## Paper 26.3 Stable Defaults

The bundled `1MB-minecraft.sh` selects Minecraft **26.3**. Both `default_channel` and `check_latest_channel_only` default to `STABLE`. PaperScript discovers the latest eligible build from the Downloads Service.

Existing per-server config is preserved. If you previously opted into beta builds, edit only these settings in `paperscript/config.json` to follow stable releases again:

```json
{
  "default_channel": "STABLE",
  "check_latest_channel_only": "STABLE"
}
```

Preserve the other settings in that file. `check_latest_channel_only` controls bare `./paperscript.sh` and `update`; `default_channel` controls explicit downloads without `--channel`. Leaving either setting at `BETA` continues selecting beta builds for that command, even after newer stable builds appear.

For a server already on 26.3, check the current selection and then stage the newest stable build:

```bash
./paperscript.sh --no-metadata-cache stable
./paperscript.sh update --dry-run
./paperscript.sh update
```

For an existing 26.2 or older server, review plugin compatibility and backups, stage 26.3 explicitly, and set `_minecraftVersion="26.3"` in that server's launcher before the next manual start:

```bash
./paperscript.sh download --version 26.3 --channel STABLE --dry-run
./paperscript.sh download --version 26.3 --channel STABLE
```

`update` follows the family in `paperscript/last-launched-jar.txt`. The launcher writes the newly selected JAR to that marker immediately before invoking Java and restores the previous marker if Java exits with an error. With no usable marker, `update` falls back to the newest managed JAR. PaperScript never edits the launcher's configured version or migrates an existing server to a different family automatically.

## Testing Paper 26.4.1 Beta

Use a separate test directory and back up your server before trying a new version. [PaperMC's 26.4 release notes](https://papermc.io/news/26-4/) explain the configuration migration and warn that upgraded worlds cannot be downgraded. Keeping an older JAR alone does not let you roll back a world.

From the PaperScript checkout, check the current preview and stage the newest 26.4.1 beta in a fresh directory. Keep the directory path printed by the first command for the manual launch.

```bash
test_server="$(mktemp -d)" &&
  printf '%s\n' "$test_server" &&
  ./paperscript.sh --server-dir "$test_server" --no-metadata-cache experimental &&
  ./paperscript.sh --server-dir "$test_server" download --version 26.4.1 --channel BETA &&
  ./paperscript.sh --server-dir "$test_server" verify
```

For the exact build checked on 2026-12-27, replace `--channel BETA` with `--build 91`. To follow the newest preview across versions, use `experimental --download` instead of the version-specific download.

To launch the beta, copy `1MB-minecraft.sh` into the test directory and set `_minecraftVersion` to `26.4.1` in that copy. The launcher matches the full version, so a setting of `26.4` will skip `Paper-26.4.1-91.jar`. For local testing, set `server-ip=127.0.0.1` and choose an unused port in the test server's `server.properties` before starting it manually.

On a first start, Paper may stop after creating `eula.txt`. Review the Minecraft EULA and restart only if you accept it and have recorded that choice in the test directory.

For subsequent `update` runs on that test server, set `check_latest_channel_only` to `"BETA"` in its `paperscript/config.json`. With the default `STABLE` setting, `update` stages nothing while 26.4.1 has no stable build. Change the setting back to `"STABLE"` when you want stable builds.

## When The Website Shows A Newer Build

Check the API channel and your server-local settings before comparing build numbers:

```bash
cat paperscript/config.json
cat paperscript/last-launched-jar.txt
./paperscript.sh --no-metadata-cache inspect 26.3
./paperscript.sh update --dry-run
```

`inspect` offers a download after displaying channels; press Enter to cancel when only checking. Read-only release views (`status`, `stable`, `experimental`, and the display in `inspect`) can reuse metadata for **300 seconds** by default. `--no-metadata-cache` bypasses that local cache. `update`, `download`, `stable --download`, and `experimental --download` use fresh metadata for selection and staging.

Upstream caching can cause short publication delays even when PaperScript's cache is bypassed. If results still differ, confirm the server directory, local channel settings, launcher marker, and installed `paperscript/paperscript.py`, then capture fresh HTTP diagnostics:

```bash
./paperscript.sh --no-metadata-cache --debug-http inspect 26.3
./paperscript.sh --debug-http update --dry-run
```

Refresh both the shell wrapper and tracked Python files as described above, preserve the target's runtime files, and compare the new dry-run output.

## Force Re-Downloading A Build

If a build is already selected and you want PaperScript to re-check that request, use one of these:

```bash
./paperscript.sh --force update
./paperscript.sh --force stable --download
./paperscript.sh --force experimental --download
./paperscript.sh --force download --version 26.3 --build 278
./paperscript.sh stable --download --yes --force
```

Inside `inspect` and `explore`, PaperScript can also offer:

```text
Build Paper-26.3-278.jar is already staged. Re-check it against the Paper API? [y/N]
```

when the selected build is already staged. An existing target is kept byte-for-byte and is only accepted when its checksum matches the Paper API.

## Example Workflows

Check a live server without changing server JARs or controlling its lifecycle:

```bash
./paperscript.sh status
./paperscript.sh verify
./paperscript.sh update --dry-run
```

Stage a newer build for a dev server in the current directory:

```bash
./paperscript.sh update
```

See whether a newer version family exists before touching production:

```bash
./paperscript.sh list-versions --channels
./paperscript.sh stable
./paperscript.sh experimental
```

If `experimental` reports that no preview release newer than stable exists, that means the current stable line, such as `26.3`, is already the newest main target.

Inspect an older branch:

```bash
./paperscript.sh inspect 1.20.4
```

Download an exact historical build:

```bash
./paperscript.sh download --version 1.19.2 --build 88
```

Target a separate server directory:

```bash
./paperscript.sh --server-dir /Users/you/minecraft/test-server update
```

## Test-Instance 1MB Launcher

This repository includes a customized test-instance copy of `1MB-minecraft.sh` at the
server root. The copy records the SHA-256 of the original launcher it came from so its
changes can be reviewed and manually applied to the canonical 1MB source later.

The bundled default is `_minecraftVersion="26.3"`, with Java 26 as the launcher requirement. Paper itself requires Java 25 or newer, as documented in its [getting-started guide](https://docs.papermc.io/paper/getting-started/).

For the configured `_minecraftVersion`, the customized launcher:

- prefers `Paper-<version>-<numeric-build>.jar`
- compares build numbers numerically and selects the greatest build
- ignores other Minecraft versions, partial downloads, and malformed build names
- ignores symlink JAR candidates
- falls back to the legacy `paper-<version>.jar` name when no versioned build exists
- creates `logs/` before Java opens `logs/gc.log` on first launch
- writes the exact selected basename atomically to `paperscript/last-launched-jar.txt` before invoking Java
- resolves and enters its own directory first, so launching it from another working directory cannot select another server's JAR
- keeps a fail-closed launch lock for the JVM lifetime, refuses overlapping launches, and restores the prior valid marker when Java returns an error

The launcher only chooses a jar when the server is started. It does not download jars,
stop a running server, or modify the external canonical 1MB source.

The launcher never guesses that an abandoned launch lock is stale: the wrapper can die while Java remains alive. If `paperscript/locks/server-launch/` remains after a crash, first confirm that the Minecraft JVM is fully stopped, then remove only that lock directory before retrying the launcher.

## Testing

PaperScript does not keep a Minecraft server, world, plugin directory, or reusable server template in this repository. Those files would be large, environment-specific, and too easy to mix with production data. Tests use disposable server directories instead.

Run the dependency-free unit and drift checks:

```bash
python3 -m unittest discover -s tests -p 'test_*.py' -v
bash -n paperscript.sh
bash -n 1MB-minecraft.sh
bash -n tests/live-smoke.sh
python3 -m py_compile paperscript/paperscript.py tests/test_*.py
```

Run `bash -n` separately for each script; additional filenames in a single invocation are script arguments and are not checked.

The drift checks compare the documented config with the runtime defaults and tracked example config, keep `paperscript/todo.log` equal to the runtime's `TODO_TEMPLATE`, and compare the README's launcher defaults, layout example, and CLI version example with the bundled launcher's Minecraft and Java settings. Update those references together when changing defaults; dated release observations remain historical evidence.

The suite checks all status views, timeouts, expired or malformed cache entries, offline operation and read-only `doctor` checks. It exercises missing tools, bad settings, changed JARs and low disk space in disposable directories. It also checks quoted command hints, setup previews, release channels, fresh API authorization, checksums, terminal output, atomic writes, download limits, JAR validation, locks, retention and rollback. Launcher tests use a disposable fake `java` executable and never start a real server.

`tests/test_offline_reliability.py` drives the CLI with mocked HTTP responses and tiny fabricated JARs. It checks JSON outcomes and cache recovery, interrupts downloads before and after publication, overlaps staging commands and injects checksum, metadata and disk-full failures. Recovery checks compare the bytes and inodes of the launcher marker, active JAR, backups and prior state, then retry staging. No test fills the disk.

Run the opt-in live PaperMC smoke test:

```bash
./tests/live-smoke.sh
```

The live test creates a temporary server root, uses the shipped `STABLE` channel defaults, requires a stable release at least as new as 26.3 and stages the canonical `Paper-{version}-{build}.jar`. It checks full status, the offline checksum and last-known build, then runs `verify` against PaperMC. It never starts or stops a server. The temporary JAR and runtime files are removed afterward.

To retain the disposable directory for troubleshooting:

```bash
PAPERSCRIPT_SMOKE_KEEP=1 ./tests/live-smoke.sh
```

GitHub Actions runs the network-free unit and syntax checks on current macOS and Ubuntu runners with the minimum supported Python 3.9. The full live download remains opt-in so routine CI does not repeatedly download a Paper server jar or add avoidable load to PaperMC.

## Todo

PaperScript keeps a live local todo file at [paperscript/todo.log](./paperscript/todo.log) for deferred ideas that are not implemented yet.

Current completed production foundations include manual non-disruptive transactional staging, fresh staging-policy authorization, descriptor-bound private atomic metadata-cache writes, terminal-safe dynamic output, per-server locking, atomic no-overwrite publication/state, bounded JAR retention, and latest-build launcher selection with an active marker. Remaining queued ideas include:

- manual review/application of the launcher diff to the canonical `1MB-minecraft.sh`
- review of the Codex Security report's Security Objectives and Assumptions sections
- broader failure-injection, CLI integration, and launcher compatibility tests

Full server, world, plugin, and BlueMap backups remain a separate operational concern so
staging a new Paper jar does not wait for very large backup jobs.

## API Notes

PaperScript is built around the current PaperMC downloads service and its User-Agent expectations:

- Docs: [https://docs.papermc.io/misc/downloads-service/](https://docs.papermc.io/misc/downloads-service/)
- Swagger UI: [https://fill.papermc.io/swagger-ui/index.html#/](https://fill.papermc.io/swagger-ui/index.html#/)
- Downloads page: [https://papermc.io/downloads/paper](https://papermc.io/downloads/paper)

## License

MIT. See [LICENSE](./LICENSE).
