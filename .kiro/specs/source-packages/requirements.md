# Requirements: Data source packages

Users can create and share **data sources** the way they create screens: a folder or zip that feeds new values into
the data snapshot screens bind to. Example: a Google Calendar source plus a calendar screen. This is a separate spec
from `inkterface-v1` because v1 is closed (every task done and verified) and this feature has its own requirement
numbers, tasks and security model. It extends v1 requirements 4 (screen packages) and 7 (host data sources).

Terms: "snapshot" is the flat data dict the registry builds (see `docs/data-sources.md`). "Package source" is a source
that comes from an installed package, as opposed to the built-in ones. "Declarative source" has no code; "code source"
has one `source.py`.

## Requirements

### Requirement 1: Source package format

**User Story:** As a source author, I want a small documented package format, so that I can write and test a source
without a panel and without touching the plugin.

#### Acceptance Criteria

1. A source package SHALL be a folder or `.zip` containing `source.json` and optionally `assets/`, `sample-data.json` and, for the code tier only, one `source.py`, with an id of lowercase `[a-z0-9-]` equal to the folder name.
2. WHEN a `source.json` is validated, THEN the system SHALL report every problem with its JSON path, SHALL reject unknown keys with a "did you mean" hint, and SHALL reject duplicate keys and non-finite numbers.
3. The `kind` SHALL be one of `http_json`, `ical` or `code`. A `code` package SHALL contain `source.py`; any other kind SHALL NOT.
4. The `interval` SHALL be an integer from 60 to 86400 seconds and SHALL default to 900.
5. WHEN a package ships any executable-looking file other than `source.py`, THEN the importer SHALL refuse it.
6. A package SHALL NOT be both a screen and a source: a folder with `screen.json` and `source.json` SHALL be refused.

### Requirement 2: Declarative sources

**User Story:** As a user, I want to feed a screen from a web API or a calendar link without installing code, so that
adding data costs me no trust decision.

#### Acceptance Criteria

1. WHEN a declarative package is installed, THEN the system SHALL enable it and SHALL NOT run any package code.
2. For `http_json` the `url` SHALL be a template that only references the package's own settings (`{settings.<key>}`) and the `fields` SHALL map output keys to paths in a JSONPath subset (`$`, `.name`, `['name']`, `[n]`, `[*]`); the evaluator SHALL NOT use `eval` and SHALL return `None` for any path that does not match, for any JSON input.
3. For `ical` the system SHALL parse the feed with a built-in standard-library parser and SHALL publish `events` (next N events from now, each with `title`, `start`, `end`, `all_day`, `location`), `count`, `next_title` and `next_start`.
4. WHEN an event has a time zone (`TZID` or UTC `Z`), THEN the system SHALL honour it; WHEN it is floating or all-day, THEN the system SHALL use the source's `timezone` setting, or the system zone when none is set.
5. The `ical` parser SHALL expand `RRULE` with `FREQ` DAILY, WEEKLY, MONTHLY or YEARLY, `INTERVAL`, `COUNT`, `UNTIL`, `BYDAY` (plain weekdays, WEEKLY), `EXDATE` and `RECURRENCE-ID` overrides, and SHALL skip cancelled events.
6. IF an `RRULE` uses an unsupported part, THEN the system SHALL show the first occurrence only and SHALL report a warning naming the part.
7. IF the feed is malformed, THEN the parser SHALL skip the broken event and warn, or SHALL fail the poll when the whole feed is not an iCalendar; it SHALL NOT raise for any input text.
8. WHEN a required setting is empty, THEN the system SHALL make no request, SHALL publish `None` and SHALL report a "not configured" warning.
9. The `ical` parser SHALL spend at most one shared work budget (a step count and a wall-clock limit) on the whole feed, and WHEN it is spent SHALL publish what it computed and report a warning, instead of continuing.

### Requirement 3: Code sources

**User Story:** As an advanced author, I want to write a source in Python for APIs the declarative tier cannot reach,
so that anything can be a data source, with the user's explicit approval.

#### Acceptance Criteria

1. WHEN a code package is installed, THEN the system SHALL keep it disabled until the user approves its exact id, version and sha256 of `source.py`.
2. WHEN `source.py` changes after approval, THEN the system SHALL revoke the approval, disable the source and SHALL NOT run the changed code.
3. WHEN a code source is polled, THEN the system SHALL re-read and re-hash `source.py`, SHALL run `poll(settings, now)` in the same guarded child process as `screen.py` (empty environment, wall-clock timeout, resource limits, response size cap, JSON-only result), and SHALL treat a timeout, crash or invalid output as a failed poll.
4. The result of `poll` SHALL be a JSON object whose keys are all listed in the manifest's `provides`.
5. The documentation SHALL state that the guardrail is not a sandbox and that a code source has the plugin user's file and network access.

### Requirement 4: Namespacing and snapshot

**User Story:** As a user, I want a downloaded source never to be able to change what the built-in screens show, so
that a bad source cannot break my panel.

#### Acceptance Criteria

1. The system SHALL publish every key of a package source as `ext.<id>.<key>` and SHALL NOT publish any other key from it.
2. Output keys SHALL match `[a-z][a-z0-9_]*`; a result with any other key SHALL fail the poll.
3. WHERE a snapshot is built, the keys of a package source SHALL be present (value `None` until known), and `_meta.sources["ext.<id>"]` SHALL carry the same fields as a built-in source.
4. The serialized output of one poll SHALL NOT exceed 64 KiB.

### Requirement 5: Registry behaviour

**User Story:** As a user, I want a failing or slow source to behave like the built-in ones, so that nothing else on the panel is affected.

#### Acceptance Criteria

1. Each enabled package source SHALL be polled on its own thread at its `interval`; a failing source SHALL NOT affect another.
2. WHEN polls fail, THEN the system SHALL back off exponentially, SHALL mark the values stale after 3 intervals and SHALL replace them by `None` after 10 intervals.
3. WHEN a source is enabled, disabled, approved, changed or uninstalled, THEN the system SHALL apply it to the running registry without restarting the other sources.
4. WHEN a watched `ext.*` key changes, THEN the system SHALL notify subscribers like for a built-in key.
5. Network access of declarative sources SHALL be https only (redirects included), SHALL time out and SHALL cap the response at 2 MiB, through the injectable `fetch`.
6. The system SHALL allow at most 16 enabled package sources.

### Requirement 6: Secret settings

**User Story:** As a user, I want an API key or a private calendar link to stay private, so that it never ends up in a log, an error or a screenshot.

#### Acceptance Criteria

1. A setting of type `string` MAY be declared `"secret": true`; its manifest default SHALL be empty.
2. The system SHALL store source settings in a file readable only by its owner and SHALL NOT put any setting value into the snapshot.
3. The system SHALL return `"set"` or `"unset"` instead of the value of a secret setting from every API call and SHALL remove exact copies of secret values, and their common encodings, from every error and warning, and SHALL NOT log them.
4. WHEN the user sets a secret to an empty string, THEN the system SHALL delete it.
5. WHEN a declarative source that has a saved secret is upgraded, THEN the system SHALL install the new version disabled, SHALL send no request with the saved secret, and SHALL enable it only after the user confirms the host it now sends the secret to.
6. WHEN the user saves a secret setting, THEN the system SHALL pin it to the host the source sends it to, and SHALL NOT send it to any other host until the user confirms that host, whatever a later version of the package declares about the setting.
7. A value that was stored as secret SHALL stay secret (masked, scrubbed, pinned) until the user clears it, even when a later version of the package declares the setting plain.
8. WHEN a source is uninstalled, THEN the system SHALL delete its saved values before it removes the package, so that a failure at any point leaves no value for a later package with the same id; values of a package that is not installed SHALL be dropped at start.
9. The system SHALL read the host of an address in one way (percent-decoded, IDNA, lower case, no trailing dot, no userinfo, no port) for the pin, for the host shown to the user and for the request, SHALL connect to exactly that host, and SHALL refuse, sending nothing, an address whose host does not normalise.
10. The documentation SHALL state that the pin covers the host only, not the port or the path.
11. WHEN the user is asked to approve a code source, THEN the dialog SHALL state that the code receives the settings the user saved for the source, secrets included.

### Requirement 7: Screens that use sources

**User Story:** As a screen author, I want to bind to a source's values and declare which sources I need, so that users see a clear message instead of a blank screen.

#### Acceptance Criteria

1. The validator SHALL accept an optional `requires_sources` in `screen.json`, a list of up to 8 unique source ids.
2. The validator SHALL accept bindings and template references `ext.<id>.<path>` and SHALL reject one whose `<id>` is not in `requires_sources`.
3. WHEN a required source is not installed, is disabled or needs approval, THEN the plugin SHALL tell the user which one and why on the screen's entry in the Screens page.
4. The emulator SHALL accept `--source-data <id>=<file-or-source-folder>` and SHALL render with that data under `ext.<id>.*` without network access, and SHALL refuse an id the screen does not require.

### Requirement 8: Packaging, import and approval

**User Story:** As an author, I want the same packaging and import tools for sources as for screens, so that there is one thing to learn.

#### Acceptance Criteria

1. `make_package.py` SHALL accept a source folder and produce a zip that the importer accepts.
2. WHEN a source zip is imported, THEN the system SHALL enforce the same size, entry-count, path, entry-type and compression-ratio limits as for screens before anything is installed, and SHALL install atomically.
3. Importing a source zip or link SHALL be refused until Developer mode is on.
4. IF a package id is already installed at the same or a newer version, THEN the system SHALL refuse the upgrade; an upgrade of a code source SHALL need a new approval.

### Requirement 9: Plugin UI

**User Story:** As a user, I want to see and control my sources on the Settings page, so that I can set a calendar link or approve code in a few taps.

#### Acceptance Criteria

1. The Settings page SHALL list installed package sources with name, author, version, kind and state (on, off, needs approval, needs setup, error).
2. The user SHALL be able to enable or disable a source, edit its settings and approve a code source after seeing its id, version, author and sha256.
3. Secret settings SHALL be edited through the existing write-only secret field and SHALL NOT be shown again.
4. Every action SHALL be reachable with the controller and follow `.kiro/steering/decky-ui.md`.

### Out of scope

- Screen Store catalog support for sources (a follow-up in the screens repository; the catalog format only gets a `type` field when it is touched).
- Panel-side (standby) use of package sources: standby screens fetch their own data over Wi-Fi.
- Custom HTTP headers, OAuth flows and POST requests in the declarative tier (use a code source).
