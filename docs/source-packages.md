# Data source packages: feed your screens with your own data

A **data source package** is a folder (or zip) with a `source.json` that adds new values to the data snapshot screens bind to, for example the next
events of a Google Calendar. Screens read them as `ext.<source id>.<key>` ([screen-format.md](screen-format.md#data-sources)); a source can never change
a built-in value such as `system.cpu.load`.

There are two tiers, like screens ([screen-packages.md](screen-packages.md)):

| Tier | `kind` | Contains | What happens on install |
|------|--------|----------|-------------------------|
| Declarative | `http_json`, `ical` | `source.json` only | Validated, installed, **enabled**. No package code runs: the plugin downloads and reads the data itself. |
| Code | `code` | `source.json` + one `source.py` | Validated, installed **disabled**, waits for the user to approve the exact code. |

Working examples: `decky/examples/ical-calendar/` (declarative, a calendar feed), `decky/examples/calendar-screen/` (a screen that shows it) and
`decky/examples/hello-code-source/` (code tier). Commands below run from `decky/py_modules` (or set `PYTHONPATH` to it).

<img src="../decky/examples/calendar-screen/preview.png" alt="The calendar example screen: the next four events with day, time, title and place" width="420">

## For users

1. Turn on **Settings, Developer mode** (importing a zip or link is a developer feature; sources in the Screen Store are a planned follow-up).
2. **Settings, Data sources**: type the path of the `.zip` or an `https://` link under *Data source* and press **Import**.
3. Open the source's card and fill in its settings. Example, a Google Calendar: in Google Calendar on a computer open *Settings*, under *Settings for my calendars* pick the calendar, open **Integrate calendar**,
   copy **Secret address in iCal format** and paste it as *iCal address*. Anyone with that address can read the calendar: do not share it, and use *Reset* there if it leaks. Not every calendar has one:
   a Google Workspace admin can switch secret addresses off, and family calendars have none (then use another calendar of yours, or a feed from a different provider). Optionally set your *Time zone*
   (`Europe/Berlin`); empty uses this machine's.
4. Install the screen that uses it (for example *Calendar*, which lists `ical-calendar` as a required source) and add it to your rotation.

A screen whose source is missing, off or not approved shows a **Needs data source** badge and says which source and why. The screen still draws, with `--` where a value is missing.

The card header says what the source is doing: **On**, **Off**, **Needs setup** (a setting it needs is empty: it makes no request), **Needs approval** (code source) or **Error**.
**Enabled** turns it off and on; at most **16** sources can be on at once. **Uninstall** also deletes its saved settings.

**Upgrades.** Upgrading a declarative source that has a **saved secret** (an address or an API key) installs the new version **off**, and the card says *Needs confirmation* and **to which host** it now sends
your saved settings (the host of its address, built with your saved non-secret settings; if the host comes from a secret setting, or one that is not set, the card says so instead of guessing).
The record that it waits is written **before** the new version is installed, so a full disk or a crash at any point leaves the source off, never on with the old secret and a new address. A new version could point the same setting somewhere else, so nothing is sent until you press **Confirm and turn on**. The same goes for any change that would send a saved secret to a host other than the one it was saved for (for example when you edit a host setting): each saved secret is **pinned to its host**, and a source whose request would go elsewhere waits for your confirmation, whatever its new version says about the setting. **The pin is the host only, not the port or the path**: another port or another path on the same host is trusted without a prompt. The host is read one way everywhere (the pin, the text on the card and the request itself): percent-escapes are decoded (`local%68ost` is `localhost`), case and a trailing dot are ignored, an address with a user name or password (`user@host`) is refused, an international name becomes its punycode form, an IPv6 address loses its brackets, and a host that does not read cleanly (a decoded `:` `/` `@` or space, a bad internationalised label, an IPv4 address written as `0x7f.1` or `2130706433`, a missing host) is refused: nothing is sent and nothing is pinned. Without a saved secret an upgrade just keeps running. Code sources ask for approval again on every upgrade anyway.

**Your address and keys stay private.** A setting a package marks as secret (a calendar address, an API key) is stored in `sources/settings.json` in the plugin's settings
folder with mode `0600`, is never shown again (the UI only says *saved* or *not set*), is never returned by any call, never put into the data snapshot, never written to the log and
removed from every error message. *Delete my settings and packages when the plugin is uninstalled* removes the file.

### Approving a code source

A code source shows its **id, version, author and the sha256 of `source.py`** before it can run, with the warning that it is not sandboxed and a second line saying that **its code receives the settings you saved for the source, secrets included (an address, an API key), and can send them anywhere**. The same dialog appears when a source you already use as a declarative one is upgraded to the code kind.
Approve only code you have read, from an author you trust: see [the security model](#security-model-and-its-limits).
Changing `source.py` afterwards revokes the approval and turns the source off; upgrading to a new version asks again, even for identical code.
The approved bytes are re-hashed before **every** poll, and those exact bytes run.

## For authors

### 1. The folder

```
my-source/            folder name == "id" in source.json
  source.json
  sample-data.json    optional: what the source publishes, used by the emulator (--source-data)
  source.py           code tier only
```

`source.json` (all kinds):

| Key | Required | Notes |
|-----|----------|-------|
| `schema` | yes | `1` |
| `id`, `name`, `version`, `author`, `description` | yes (not `description`) | `id` is lowercase `[a-z0-9-]` and equals the folder name; `version` is `x.y.z` |
| `kind` | yes | `http_json`, `ical` or `code` |
| `interval` | no | seconds between updates, 60 to 86400, default 900 |
| `settings` | no | like screen settings ([screen-format.md](screen-format.md#settings)): `bool`, `number`, `string`, `enum`; a `string` setting may also set `"secret": true` (its `default` must be `""`) |

Output keys (the part after `ext.<id>.`) are lowercase letters, digits and `_`, starting with a letter.

### Kind `http_json`: a JSON web API

```json
{ "schema": 1, "id": "city-weather", "name": "City weather", "version": "1.0.0", "author": "you", "kind": "http_json",
  "url": "https://api.example.com/v1/current?city={settings.city}&key={settings.api_key}",
  "fields": { "temp": "$.main.temp", "name": "$.name", "first_tag": "$.tags[0]" },
  "settings": [ { "key": "city", "type": "string", "label": "City", "default": "Berlin" },
                { "key": "api_key", "type": "string", "label": "API key", "default": "", "secret": true } ] }
```

- `url` is a template. Only `{settings.<key>}` of a string, enum or number setting is allowed, nothing else. A value is **percent-encoded**, except when the template **starts** with the placeholder
  (`"url": "{settings.address}"`): then the setting is the whole address and goes in as is. The result must be `https://`. An empty setting means no request (state *Needs setup*).
- `fields` maps output keys to paths in a small JSONPath subset, evaluated by the plugin without `eval`:

  | Path | Meaning |
  |------|---------|
  | `$` | the whole document (every path starts with it) |
  | `.name`, `['name']` | a member of an object |
  | `[3]`, `[-1]` | an array element (negative counts from the end) |
  | `[*]` | every element (or object value); the result is a **list** and the rest of the path applies to each element |

  No filters (`[?()]`), recursive descent (`..`), slices or functions: the manifest is refused with a message. A path that matches nothing gives `null`; if **no** field matches the
  poll fails, if only some do the source runs with a warning naming them.
- The answer must be JSON, at most 2 MiB, fetched with a 15 s deadline. No custom headers, POST bodies or OAuth: use a code source for those.

### Kind `ical`: a calendar feed

```json
{ "schema": 1, "id": "ical-calendar", "name": "iCal Calendar", "version": "1.0.0", "author": "you", "kind": "ical",
  "url": "{settings.url}", "timezone": "{settings.timezone}", "max_events": 8,
  "settings": [ { "key": "url", "type": "string", "label": "iCal address (secret)", "default": "", "secret": true },
                { "key": "timezone", "type": "string", "label": "Time zone", "default": "" } ] }
```

`url` as above. `timezone` is an IANA name or exactly one `{settings.<key>}` (empty or absent: this machine's zone, with its daylight-saving rules). `max_events` is 1 to 20, default 5.
It publishes:

| Key | Type | |
|-----|------|-|
| `events` | list | the next `max_events` events that have not ended yet, soonest first |
| `count` | number | length of `events` |
| `next_title`, `next_start` | string or `null` | of the first event |

Each event has `title`, `start`, `end` (ISO 8601 with the offset of the source's zone, for example `2026-12-02T09:30:00+01:00`), `all_day` (bool), `location` (`""` if none), and two ready-to-print
strings: `day` (`Wed 02 Dec`) and `time` (`09:30`, or `all day`). Reason: a widget cannot pick a time format per event, and a date-only value would print as `00:00`. `%a` and `%b` are English.
For an all-day event `start` and `end` are dates and `end` is the day **after** the last day, as in iCalendar.

What is read: `UTC`, `TZID=<IANA name>`, floating (read in the source's zone) and all-day times; `DTEND` and `DURATION`; recurring events with `RRULE` `FREQ` DAILY, WEEKLY, MONTHLY or YEARLY
with `INTERVAL`, `COUNT`, `UNTIL`, plain-weekday `BYDAY` (WEEKLY, and DAILY as a filter), `EXDATE` and `RECURRENCE-ID` overrides (moved or cancelled single occurrences); `STATUS:CANCELLED` events are skipped.
Occurrences keep their wall-clock time across daylight saving, and so does the length: whole days of an event are nominal (a Fri 09:00 to Mon 17:00 series ends at 17:00 every week), the part of a day after them is exact time. Recurrences are expanded up to one year ahead.

**Not supported** (the event shows its **first occurrence only** and the source's warning names the part): `FREQ` HOURLY and shorter, `BYSETPOS`, ordinal `BYDAY` (`2MO`, `-1FR`), `BYMONTHDAY` or `BYMONTH` other than the
start's own, `BYYEARDAY`, `BYWEEKNO`, `BYHOUR` / `BYMINUTE` / `BYSECOND`, a `WKST` other than `MO`, `RDATE`. `VTIMEZONE` blocks are ignored: a `TZID` that is not an IANA name (Outlook's `W. Europe Standard Time`) falls back to
the source's zone with a warning. A broken event is skipped with a warning; text that is not an iCalendar fails the poll. At most 2000 events and 200000 lines are read, and **one shared work budget** covers the whole feed (200000 recurrence steps and 2 s of wall clock per update): when a feed has more repeating events than that, the
ones expanded so far are published and the source's warning says *the feed has too many repeating events to expand in time*. A series without `COUNT` is not walked from its first date, only from near today, so ordinary calendars never get near the budget.

### Kind `code`: `source.py`

```json
{ "schema": 1, "id": "hello-code-source", "name": "Hello Code Source", "version": "1.0.0", "author": "you", "kind": "code",
  "interval": 60, "provides": ["greeting", "minute"],
  "settings": [ { "key": "greeting", "type": "string", "default": "Hello from source.py" } ] }
```

```python
def poll(settings, now):
    # settings: your settings with the user's values (secrets included); now: an aware datetime
    return {"greeting": settings["greeting"], "minute": now.minute}   # plain JSON values only
```

- `provides` lists every output key; a result with another key (or a key that is not lowercase letters, digits and `_`) fails the poll.
- Runs in the **same guarded child process as `screen.py`** (`python -I`, empty environment, `setrlimit` caps, 1 MiB answer cap), once per `interval`, with a **20 s** timeout. The result goes through JSON
  in the child, so it can only be JSON. Raise an exception to report a failed poll: the host keeps the old values, marks them stale after 3 intervals and drops them after 10, and backs off.
- One file only: any other `.py`, `.pyc`, `.pyd`, `.so`, `.dll`, `.dylib` or `.sh` in the package is refused. Standard library only (Pillow is available but you will not need it).
- `print()` goes nowhere useful: the child's output is discarded, and only the last lines of it are put in the error text when the process crashes. It never reaches the data. Do not print secrets; log nothing you would not show on screen.

### Output limits (all kinds)

At most 32 output keys; the serialized output of one poll is at most **64 KiB**; values are plain JSON (no `NaN`). Keys that were not produced are `null`, so a screen always finds the path.

### 2. Test it without a panel

```bash
python -m inkterface_core.screens.emulate my-screen --source-data my-source=my-source    # the source folder: its sample-data.json
python -m inkterface_core.screens.emulate my-screen --source-data my-source=events.json  # or any JSON file with the values
```

`--source-data <id>=<file or source folder>` fills `ext.<id>.*` for a screen that lists the id in `requires_sources`; it does not touch the network. An id the screen does not require is refused.

To see what the **source itself** publishes, give it the answer a server would send. Nothing is installed and nothing goes over the network:

```bash
python -m inkterface_core.extsources my-source --body response.json --set city=Berlin              # http_json: response.json is the API's answer
python -m inkterface_core.extsources my-source --body feed.ics --set url=https://x.example/a.ics --set timezone=Europe/Berlin --now 2026-12-01T08:00:00+01:00
python -m inkterface_core.extsources my-source --allow-code --set greeting=moin                    # code tier: runs source.py in the guarded child process
```

It prints the `ext.<id>.<key>` values and the warning. A setting the template needs must be set (any `https://` address will do: it is never fetched). Errors name the file and field.

### 3. Use it from a screen

```json
{ "id": "calendar-screen", "requires_sources": ["ical-calendar"],
  "active": { "widgets": [
    { "type": "text", "x": 16, "y": 70, "w": 600, "h": 40, "text": "{ext.ical-calendar.events[0].time}  {ext.ical-calendar.events[0].title}" } ] } }
```

`requires_sources` (up to 8 ids) is how the plugin knows what to tell the user. The validator accepts `ext.<id>.<path>` in `bind` and in templates, for any widget that binds, and refuses one whose id is not listed.
A screen cannot require a source and run without it: it just draws `--`.

### 4. Package and share

```bash
python decky/examples/make_package.py my-source -o my-source-1.0.0.zip     # a folder with source.json is packaged as a source
```

`make_package.py` validates the folder, writes the zip (single `my-source/` root, plain files, fixed timestamps) and re-imports it with the importer's own checks. Share the zip over **https** or as a file.
Bump `version` for every release: an upgrade must be strictly newer. Tell code-tier users the sha256 of your `source.py` (`sha256sum my-source/source.py`): the approval dialog shows the same value.

Screen Store (catalog) support for sources is **not part of this release**: it is a follow-up in the screens repository. The catalog index already has room for it (see [screen-catalog.md](screen-catalog.md)); until then sources are
installed from a zip in Developer mode.

## Security model and its limits

### What the plugin enforces

| Check | Declarative | Code |
|-------|-------------|------|
| Package import | the same importer as screens: https download only, 5 MiB zip, at most 200 entries, safe names, regular files only, 4 MiB per file, 20 MiB total, compression ratio limit, atomic install | same |
| Runs author code | **no** | only after the user approved the exact sha256; re-hashed before every poll; a change revokes it |
| Where its values go | `ext.<id>.<key>` only; built-in keys cannot be overwritten, keys are validated | same wrapper |
| Network | https only (redirects included), 2 MiB, 15 s, through one injectable `fetch`; the address is never put in an error | **full network as the plugin user**, see below |
| Secret settings | `0600` file, never in the snapshot or the API; an exact copy of the value (and its percent, form, JSON and base64 encodings, and the token-like pieces of an address: its path and query, path segments of 16 or more characters or with a digit or mixed case, and the values of its query parameters, so a token goes but a word like `calendar` or `json` stays) is removed from errors and warnings; fixed error texts never contain the address | same removal; the code itself receives them |
| Pinning | each stored secret is pinned to the host it was saved for (host only: port and path are not pinned; one normalised reading of the host for the pin, the card and the request); a request to another host is not made until the user confirms, whatever the package now declares (a setting declared plain by a later version stays secret until the user clears it) | n/a (the approved code decides where it sends them) |
| Uninstall | the saved values are deleted before the package files, so a failure leaves nothing for a later package with the same id | same |
| Upgrades | a new version of a source with a saved secret is off until the user confirms where it now sends it; which sources hold a secret is read from the saved values, so one whose installed version no longer loads is still covered | new approval of the exact code |
| Resources | one thread per source, 16 sources at most, 64 KiB output, backoff on failure | timeout 20 s, memory 512 MB, CPU, file size, no fork, few file descriptors, 1 MiB answer |

### What it does NOT do

**The code tier is a guardrail against buggy sources, not a sandbox.** An approved `source.py` is a program running as the same user as the plugin: it can read and write that user's files, use the
network and look at anything the user can. It **can** send a secret setting (or anything else) anywhere. In particular:

- the network limits of the declarative tier (https only, size cap) do **not** apply to `source.py`
- no filesystem or network isolation (no chroot, namespaces, seccomp or Landlock); `RLIMIT_NPROC` is not enforced for root; the memory limit is not enforced on macOS
- the approval is a hash of one file: it proves "this is the code you saw", not "this code is safe"
- an approved code source can read **every other source's saved secrets** (`sources/settings.json`) and the Steam key and Wi-Fi password in `host.json`: they are files of the same user in the same plugin settings folder
- **no SSRF filtering.** A declarative source fetches whatever https address its template produces, including one that resolves to a private, loopback or link-local address (it needs a certificate the host trusts, but a name
  that resolves to a LAN address and has a real certificate is easy to arrange). The page shows only the fields the JSONPath selected, but a hostile package could still make the Steam Machine send a GET to a service on your
  network. This is **not fixed on purpose**: reaching a home server over https on the LAN is a legitimate use. Look at the host a source uses (the card shows it after an upgrade; `source.json` shows it before you install)
- the declarative tier trusts the **server** you point it at: a malicious feed can only fill the keys of that source, but it can make a screen show misleading text
- removing secrets from error text and warnings is a safety net for accidents (a library that echoes an address): it knows exact copies and the usual encodings, not a split or re-encoded copy, and it is not a defence against code that wants to leak

Install a code source only from an author you trust, after reading it. Prefer the declarative tier whenever it can do the job.

### Known limits

- a source runs on the host, so it updates only while the plugin runs; standby (idle) screens fetch their own data over Wi-Fi and cannot use package sources
- values are polled, not pushed: the shortest interval is 60 s
- at most 16 enabled sources; the plugin lists them on one page without a search
