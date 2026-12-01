# Design: Data source packages

Requirements: `requirements.md`. User and author docs: `docs/source-packages.md`.

## Decisions

- **New spec folder, not an edit of `inkterface-v1`.** v1 is a closed record (all tasks done, verified). A feature added later gets its own numbered requirements and tasks so that "done" stays checkable.
- **Mirror screen packages.** Same folder/zip shape, same importer, same approval model, same store. The code is shared, not copied: `PackageStore` takes a `PackageKind` (screen or source), the importer's `extract_zip` is reused as is, and the child process that runs `screen.py` also runs `source.py`.
- **Packages publish under `ext.<id>.*` only.** The wrapper adds the prefix; a package cannot name a key outside it. Keys are `[a-z][a-z0-9_]*` and listed in `provides` (declarative kinds derive the list), so the registry knows each source's paths up front (needed for `None`-on-expiry and `_meta`).
- **No new registry concept.** A package source is a `Source` subclass. The registry gets two small additions: `add()` works on a running registry (starts a thread) and `remove(name)` stops one, so enabling a source does not reset the history of the system source or refetch the weather.

## Components

```
decky/py_modules/inkterface_core/
  extsources/
    manifest.py    SourcePackage, load_source, validate_source (source.json), load_source_zip, SOURCE kind
    jsonpath.py    parse() / evaluate(): the JSONPath subset, no eval, never raises on data
    ical.py        parse_ical(text, now, tz, max_events) -> events + warnings (stdlib)
    sources.py     ExtSource (prefix, scrub, output checks), HttpJsonSource, IcalSource, CodeSource
    __main__.py    `python -m inkterface_core.extsources <folder> --body FILE`: try a source with a local answer, no install, no network
    fetch.py       https_fetch(url, timeout): https-only redirects, 2 MiB cap, whole-transfer deadline, no URL in errors
    manager.py     SourceManager: PackageStore(kind=SOURCE) + settings file + registry sync + UI view
  packages/
    store.py       PackageStore(kind=...) ; code_for_run(pid) re-checks approval and returns the bytes to run
    sandbox.py     _spawn() shared by run_code (screens) and run_source (sources)
    _runner.py     request "mode": "render" (default) | "poll"
  sources/base.py  Registry.add on a running registry, Registry.remove
  screens/         schema (requires_sources, secret-free setting keys, ext bindings), data (ext kind), emulate (--source-data)
  plugin_core.py   list_sources, set_source_enabled, approve_source, set_source_settings, import_source, uninstall_source
decky/src/         components/DataSources.tsx on the Settings page, api.ts, ApprovalDialog (file name prop)
```

### source.json

```json
{ "schema": 1, "id": "ical-calendar", "name": "...", "version": "1.0.0", "author": "...", "description": "...",
  "kind": "ical", "interval": 900, "url": "{settings.url}", "timezone": "{settings.timezone}", "max_events": 8,
  "settings": [ { "key": "url", "type": "string", "label": "...", "default": "", "secret": true } ] }
```

| Key | Kinds | Rule |
|-----|-------|------|
| `url` | http_json, ical | Template. Only `{settings.<key>}` of a string/enum/number setting. A value is percent-encoded, except when the template starts with the placeholder: then it is the whole URL and is inserted as is. Must resolve to `https://`. |
| `fields` | http_json | 1 to 32 `output_key: path` entries. Output keys `[a-z][a-z0-9_]*`. |
| `timezone`, `max_events` | ical | IANA name or exactly one `{settings.<key>}` (default: system zone, whose DST rules apply); 1..20 (default 5). |
| `provides` | code | 1 to 32 output keys. Declarative kinds derive it (`fields` keys; ical: `events count next_title next_start`). |
| `settings[].secret` | all | `true` only on `type: string` with default `""`. |

### Events published by `ical`

`events[]` has `title`, `start`, `end`, `all_day`, `location` as asked, plus `day` (`Tue 01 Dec`) and `time` (`09:30` / `all day`). Reason: a widget has one time format per widget, and a date-only `start` printed with
`%H:%M` shows `00:00`; with `day` and `time` a screen prints every event correctly. Top-level `count`, `next_title`, `next_start` save a screen from indexing for the common case.

### Review hardening

- **One work budget per feed.** `parse_ical` owns a `_Budget` (200000 steps, 2 s) that every recurrence series spends from, one tick per candidate date. The per-series caps alone multiplied (2000 series x 20000 steps = 40 s of CPU).
  A series without `COUNT` also starts near today instead of at its first date. When the budget is spent the already expanded events are published and a warning says so.
- **Upgrades re-confirm.** `SourceManager.install` notes which sources hold a saved secret; if one is upgraded (declarative kind), the new version is installed disabled and `settings.json` records `confirm: {id: {from, version}}`.
  `view()` shows `confirm: {from, version, sends_to}` (the host of the new address template, rendered with the saved non-secret settings; a host that comes from a secret or unset setting is named as such), `set_enabled` refuses, `confirm_source(id, version)` enables. Code sources already need a new approval.
  Fail closed: because the upgraded id is only known after the zip is read, the marker is first written for **every** source that holds a secret, **before** `store.install`; afterwards the others are released. A pending marker also wins over the store's enabled flag in `sync()`, so a crash or a full disk at any step leaves the source off. A marker without a version confirms whatever version is installed.
  Which sources hold a secret comes from the stored values (with a record of which settings were secret when saved), not from loading the installed packages: one that no longer loads must not escape the prompt.
- **Event length across DST:** whole days of an event are nominal and the part after them is exact time, in the event's own zone (RFC 5545 reading of DURATION), for the first instance and every later one.
- **Pins (issue #12).** The upgrade prompt decided from what the *package* says about itself, so a v2 that declared the setting plain, or a failed uninstall, could still move a stored value. The root-cause fix keeps the decision with the stored value:
  `settings.json` records per source `secret_keys` (grows; shrinks only when the user clears the value) and `pins` (setting key -> the host the value was saved for, written when the user types it or confirms an update).
  `sync()` resolves the host a declarative source would send to with its current manifest and values; a stored secret whose pin differs makes the source wait for confirmation (same marker and card as an upgrade), regardless of the manifest. `set_settings`
  pins only the keys the user typed (and keys never pinned because no host was known yet, when no update is pending), never old values. `confirm` pins what the user was shown. Files from before pins are pinned once to where the installed version sends them.
- **One host reading (issue #14).** `extsources/hosts.py` `normalise_host` / `host_of_url` / `with_host` are the only place a host is read: the pin stored at confirm, the text on the card and the check right before a request call them, and the request is made to the address `with_host` rebuilds, so what was pinned, shown and connected to cannot differ (urllib decodes `%68` in a host, the old pin kept it raw). A host that does not normalise raises `HostError`: the source stays off (sync), a save is refused, a request is not made. The pin is the host only; port and path are not pinned (documented).
- **Uninstall wipes first.** The values are removed and saved before the package files; a failed save aborts the uninstall (nothing half done), a failure after it leaves values wiped. Values of packages that are not installed are dropped at start.
- **Accepted, documented limits:** no SSRF filtering (a LAN home server over https is a legitimate source), and an approved code source can read other sources' secrets and `host.json`.

### Poll pipeline

1. Registry thread calls `ExtSource.poll()`. 2. Settings are read from the manager's snapshot (taken when the source object was built). 3. `_fetch_and_map()` (declarative) or `run_source()` (code) returns a dict. 4. `ExtSource` checks keys against `provides`, the 64 KiB cap, JSON-ability, then prefixes `ext.<id>.`. Its `max_backoff` is one hour (built-in sources: 15 minutes): a failing calendar should not be hammered every 15 minutes. 5. Any exception becomes `SourceError` with every secret value (raw and percent-encoded) replaced by `***`.

`poll` of the code tier returns only what the child printed as JSON; the host never `eval`s or unpickles anything.

### Code tier on the existing runner

`_runner.py` gets `mode: "poll"`: it executes `source.py`, calls `poll(settings, now)` with `now` an aware `datetime`, and answers `{"ok": true, "data": {...}}`. `sandbox._spawn(request, cwd, timeout, python)` holds what `run_code` did before (empty env, `-I`, rlimits, killpg, size cap); `run_code` and the new `run_source` call it. Sources get a 20 s timeout (they use the network) instead of 2 s. Limits and non-limits are the same as `screen.py`: a guardrail, not a sandbox.

`PackageStore.code_for_run(pid)` loads the package, re-hashes `source.py` against the approval (revoking it on a mismatch) and returns the exact bytes; `CodeSource.poll` runs those bytes, so there is no gap between check and run.

### Secrets

`<settings dir>/sources/settings.json`, mode 0600, `{"schema": 1, "values": {"<id>": {key: value}}}`. `list_sources()` returns `"set"|"unset"` for secret keys. `set_source_settings(id, patch)` validates with `resolve_settings` (unknown key, wrong type or range are errors whose text holds no value). Error texts and `Source.last_error` pass through `scrub()`. The snapshot is built from `provides` keys only, so settings cannot reach it.

### Registry sync

`SourceManager.attach(registry)` adds every enabled, loadable source (`PluginCore.start` and the settings path that rebuilds the registry). Enable, disable, approve, settings change and uninstall call `sync()`, which removes and re-adds only the affected `ext.<id>` source. A source that fails to build (bad stored settings) is skipped and shows its error in the list.

### Screens

`screen.json` `requires_sources: [ids]`. The validator knows `ext.<id>.<path>` as a binding of kind `ext` (any widget that binds accepts it; the shape of the value is the source's contract) and requires the id to be listed. `list_screens` adds `requires_sources` and `missing_sources: [{id, reason}]` with reason `not installed`, `disabled`, `needs approval`; the Screens page shows a "Needs data source" badge and the reason.

### Emulator

`--source-data <id>=<file|source folder>` loads a JSON object (or the folder's `sample-data.json`), checks the keys, and merges it as `ext.<id>.<key>` over the screen's own `sample-data.json`.

## Security model (summary; the user-facing text is in `docs/source-packages.md`)

| Threat | Declarative | Code |
|--------|-------------|------|
| Runs author code | no | yes, only after approval of the exact sha256, re-checked each poll |
| Overwrite built-in data | cannot: `ext.<id>.` prefix | cannot: same wrapper |
| Network | https only, 2 MiB, timeout, via `fetch` | **full network as the plugin user** (not a sandbox) |
| Secret leakage | scrubbed from errors, never in snapshot or API | same scrub; the code itself receives the secrets and could send them anywhere |
| Resource abuse | size/time caps, 16 sources max | timeout, rlimits, response cap |

## Known limits

- No custom headers, POST bodies or OAuth in the declarative tier.
- iCalendar: `VTIMEZONE` blocks are ignored (IANA `TZID` names only; Windows zone names fall back to the source zone with a warning); no `RDATE`, `BYSETPOS`, ordinal `BYDAY`, `BYMONTHDAY` lists, `BYYEARDAY`; recurrence is expanded up to one year ahead.
- A source is polled by the host, so it only updates while the plugin runs; standby screens cannot use it.
