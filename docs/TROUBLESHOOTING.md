# Troubleshooting

Start here:

```bash
jarvis diagnostics        # aggregated health, with issue severities and reasons
jarvis doctor             # database, schema, backups, permissions
jarvis runtime status     # kill switch, ticks, monitoring, budget
jarvis capabilities --registry
```

The dashboard's **System** view shows the same data. When something is wrong, `diagnostics.health`
is `warning` or `error` and each issue names the area.

## The service

| Symptom | Likely cause | What to do |
|---|---|---|
| `Address already in use` | Another `jarvis up`/`serve` is running, or another program holds the port | `pgrep -af "jarvis (up|serve)"`; use `--port 8766`, or stop the older process |
| `Refusing non-loopback bind` | `--host` or `JARVIS_HOST` is not loopback | This is intentional (no TLS). Use a reverse proxy on the same machine; see `JARVIS_TRUSTED_HOST_SUFFIXES` |
| Dashboard shows `forbidden_host` / `forbidden_origin` (403) | You reached it through a proxy or a non-loopback name | Open `http://127.0.0.1:8765/ui`, or set the proxy suffix explicitly and restart |
| Dashboard cannot reach the service | Service stopped, or the browser was opened on another machine | `jarvis up` keeps running only in that terminal/service; run `jarvis ui` for the link |
| Login rejected (401) | Wrong token, or the token was rotated (file deleted) | Read `~/.jarvis/api_token` (0600) and paste it; deleting the file rotates it on next start |
| `jarvis up` prints a URL without `#token=` | stdout is not a terminal (service manager) | Intentional: paste the token from the printed token file |
| Stopping the terminal also stopped monitoring | The service runs in the foreground | Use `scripts/jarvis.service` or `scripts/termux-boot.sh` to supervise it |
| After reboot nothing runs | No supervisor was enabled | Enable the user unit (INSTALLATION §9) |

## Runtime and monitoring

| Symptom | Likely cause | What to do |
|---|---|---|
| `runtime paused` / chip says paused | Kill switch on | `jarvis runtime start` (or System → Start) |
| No monitoring events | All sources are off by default, or their intervals have not elapsed | `jarvis monitors status`, then `jarvis monitors enable workspace` |
| `no monitored URLs are configured` | The `information` source needs URLs | Configure monitored URLs through the source's settings; otherwise leave it disabled |
| Notifications never appear on the desktop | No channel installed | `jarvis notifications inventory`; install `notify-send` (Linux) or Termux:API, otherwise use the in-app inbox |
| Duplicate notification | At-least-once delivery after a crash | Expected and documented; acknowledge the duplicate |
| Ticks fail repeatedly | Look at the phase recorded on the last tick | `jarvis runtime status`, `jarvis events --limit 50`, `jarvis diagnostics` |

## Cognition and memory

| Symptom | Likely cause | What to do |
|---|---|---|
| "No language model is configured…" | No provider key, or network disabled | Set `JARVIS_NETWORK_ENABLED=true` and a provider key; deterministic behaviour is still correct |
| Model configured but answers do not use it | Provider unreachable, or the request was routed deterministically | `jarvis models` for health; `jarvis trace` shows the cycle's provider outcome |
| An objective is `needs_approval` | A step is a write/irreversible operation | `jarvis ops --status proposed`, then `jarvis approve <id>` in the CLI (or the operation's approval route) |
| An objective is `blocked` | Missing capability or information | `jarvis objective --show <id>` for the reason; resume after fixing |
| Memory search misses an obvious item | Retrieval is lexical (FTS5), not semantic | Use words that were actually stored; `jarvis memory search "<phrase>"` |
| Wrong memory | Correct it instead of deleting: "actually, …" keeps history | `jarvis memory correct`/chat correction; conflicts stay visible |
| Forgotten memory still in a backup | Backups are outside live erasure | Delete the backup file if required; this is stated by the erasure report |

## Voice, perception, computer

| Symptom | Likely cause | What to do |
|---|---|---|
| `voice is unavailable: microphone, recognition, synthesis not found` | No adapters installed | Install one of each (INSTALLATION §6); the error names all missing components |
| Transcription is wrong | Your recogniser's accuracy; JARVIS does not correct it silently | Use text for critical requests; voice is an input modality, not an authority |
| OCR unavailable | `tesseract` not installed | Install it; until then inspection still reports format/size/pixels and says OCR is unavailable |
| Computer refuses a program | Not allow-listed | Add it to `JARVIS_COMPUTER_PROGRAMS` explicitly; there is no shell |
| `The PNG header is truncated` / bad image | The file is not a valid image | Check the file; JARVIS will not guess its content |

## Data, backup and upgrade

| Symptom | Likely cause | What to do |
|---|---|---|
| Database integrity warning | Disk/filesystem problem | Stop the service, `jarvis backup`, then restore a known-good backup; `jarvis doctor` shows the check |
| Restore refuses a file | Corrupt archive or newer schema | Use a backup from this version or older; upgrade first for newer |
| Restore without `--yes` | Safety guard | Re-run with `--yes`; a pre-restore safety copy is kept automatically |
| `error: jarvis.sqlite3 is not a readable SQLite database` | The database file is damaged or is not SQLite | The file is left untouched. `jarvis restore <backup> --yes` replaces it and moves the damaged file to `jarvis.sqlite3.corrupt-<stamp>`; if you want a clean start instead, move the file aside yourself |
| `error: cannot use the data directory …` | The home directory is missing, unwritable or read-only | `jarvis doctor --fix-permissions` (opt-in) or point `JARVIS_HOME` at a writable path |
| Home directory is `0755` after moving from an older install | Created before owner-only defaults | `jarvis doctor --fix-permissions` tightens the home to `0o700` and the database files to `0o600` |
| Interrupted operation | Process died mid-operation | Expected: outcome is marked unknown and never retried as success. Decide manually with `jarvis ops` |
| Upgrade left old schema | Migrations run at startup | `jarvis doctor` shows `migration_at_startup`; the previous database was backed up automatically |
| Disk grows | Every request writes events, an episodic memory row and journal rows; events and memories are only purged when they carry an `expires_at` (affect data does, ordinary turns do not) | `jarvis diagnostics` shows the database size. Measured in Mission 014: about **1.5 MB per 100 requests** (634 events, 76 memory rows after 89 requests). There is no automatic retention for episodic turns in `1.0.0rc1`, so a continuously used instance grows linearly with traffic. Compact deliberately, with the service stopped: `jarvis backup`, then `sqlite3 "$JARVIS_HOME/jarvis.sqlite3" 'VACUUM;'` (or re-create from a backup). Deleting `JARVIS_HOME` throws away all memories — export first with `jarvis memory export --out memories.json` |

## Getting a bug report together

```bash
jarvis diagnostics --full --out /tmp/diag.json
jarvis doctor > /tmp/doctor.json
jarvis events --limit 100 > /tmp/events.json
jarvis --version
```

These contain configuration summaries (secrets reported as set/unset), paths and event decisions.
They do **not** contain memory text or file content; check them before sharing, and redact paths if
you need to.
