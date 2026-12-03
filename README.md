# Sirena

Sirena is a public, noncommercial, source-available Windows-first local
music-library browser and audio player. It streams music from configured
read-only media roots while storing organization, provenance, ratings,
classifications, and logical collections in a project-local SQLite database.

Sirena's source code is licensed under the
[PolyForm Noncommercial License 1.0.0](LICENSE), so commercial use requires
separate permission. The bundled demo recordings have separate
[CC BY-NC 4.0 terms](examples/demo-library/LICENSE.md). Third-party components
and the FFmpeg delivery dependency are covered in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

The current app includes Library, Organize, Daily 10, Collections, and Explore workflows; a persistent player; local backups and JSON exports; and localhost-first launch, repair, and offline restore tools. An optional private Telegram companion can deliver the Daily 10 as playable listening copies and save ratings and classifications from a phone. A narrow local companion API supports status, search, Explore previews, and deterministic recommendation requests without exposing media paths or invoking an AI model by default.

Sirena is an actively developed personal, Windows-first local application rather than a finished commercial product. The PC and Sirena server must remain running for Telegram delivery and replies, LAN access is opt-in, and external imports, collection lineage/history controls, long-running background service support, and further polish remain planned. Use `sirena start`, `sirena status`, and `sirena stop` after installing the optional command; see the setup and status sections below.

<details>
<summary>Listen on Suno</summary>

- [Favorite v6](https://suno.com/playlist/d4737525-9443-4776-b60d-8e8ce26cce1a)
- [Favorite v5.5](https://suno.com/playlist/fef38e1d-2219-4dbf-abfa-82ed69887dbb)
- [Favorite 5](https://suno.com/playlist/b12a841e-f764-4086-8ab9-395880d28f9d)
- [Favorite 3](https://suno.com/playlist/1afbf635-416d-411a-a6ea-0d702ff1574e)
- [Prod - Personal Favorite](https://suno.com/playlist/4fbfdabf-61de-4820-b7b2-97008aada8b7)

</details>

## Screenshots

<table>
  <tr>
    <td width="50%">
      <strong>Library</strong><br>
      Browse, search, filter, and play the catalog without changing source files.<br><br>
      <img src="docs/images/library.png" alt="Sirena Library showing catalog filters, tracks, source playlists, and the persistent player" width="100%">
    </td>
    <td width="50%">
      <strong>Daily 10</strong><br>
      Listen, rate, classify, annotate, and complete a stable daily review batch.<br><br>
      <img src="docs/images/daily-10.png" alt="Sirena Daily 10 showing ratings, Types, Background-to-Stunner, notes, and review progress" width="100%">
    </td>
  </tr>
  <tr>
    <td width="50%">
      <strong>Explore</strong><br>
      Spin the style wheel or tune filters to build a temporary listening queue.<br><br>
      <img src="docs/images/explore.png" alt="Sirena Explore wheel with style segments and Background-to-Stunner filters" width="100%">
    </td>
    <td width="50%">
      <strong>Telegram companion</strong><br>
      Pair a private bot, monitor polling, and send the Daily 10 to a phone.<br><br>
      <img src="docs/images/telegram-settings.png" alt="Sirena Settings showing private Telegram bot connection, pairing, and Daily 10 delivery controls" width="100%">
    </td>
  </tr>
</table>

### Telegram on iPhone

<table>
  <tr>
    <td width="50%">
      <strong>Listen and grade the Daily 10</strong><br>
      Play each delivered song, assign a star rating and classifications, add a note, or mark the review complete from the phone.<br><br>
      <img src="docs/images/telegram-iphone-daily-10.png" alt="Sirena Telegram bot on iPhone playing a Daily 10 song with rating, classification, note, and completion controls" width="100%">
    </td>
    <td width="50%">
      <strong>Ask in plain English or use commands</strong><br>
      Request the Daily 10, check delivery status, find songs, or ask for a recommendation while Sirena is running on the PC.<br><br>
      <img src="docs/images/telegram-iphone-commands.png" alt="Sirena Telegram bot help on iPhone listing Daily 10, status, search, and recommendation commands" width="100%">
    </td>
  </tr>
</table>

## Included demo library

For a self-contained first run, register [`examples/demo-library`](examples/demo-library) as a library root and scan it. Its `Test - Examples` source playlist contains five full-song WAV files by GreySkrene: one illustrative 5-star track, one 4-star track, and three unrated tracks. These are full-quality stereo 48 kHz copies; the original library files remain unchanged.

The intended ratings and SHA-256 checksums are recorded in [`manifest.json`](examples/demo-library/manifest.json). Ratings are deliberately not inferred from folders or imported manifests, so apply the two example ratings manually after scanning. The included recordings are licensed for noncommercial sharing and adaptation with attribution under [CC BY-NC 4.0](examples/demo-library/LICENSE.md).

## Prerequisites

- Windows 10 or 11
- Python **3.12 or newer**
- Node.js **>=22.12 and <23** (npm is included)

## First-time setup

From the project root, run the execution-policy-safe repair launcher. It creates `.venv` if needed, installs the locked backend and frontend dependencies, and creates the production frontend build. It changes only files inside this project; it never reads or changes your music library.

```powershell
.\Repair-Sirena.cmd -Repair
```

To try Sirena with the included five-song demo, run this while the server is stopped. The command registers and scans only the supplied demo folder, writes catalog and report data under the project, and does not modify the WAV files:

```powershell
.\Start-Sample-Scan.cmd -LibraryRoot .\examples\demo-library -SampleLimit 5 -DisplayName "Included demo library"
```

## Start Sirena

```powershell
.\Start-Sirena.cmd
```

The launcher applies database migrations, serves the built app at [http://127.0.0.1:8000](http://127.0.0.1:8000), and opens it in your browser. It uses localhost only by default. It verifies the backend API revision before reusing an existing server; an incompatible server is restarted automatically only when Sirena's project-local process marker proves this launcher started it.

### Use `sirena` from any terminal folder (optional)

Run this once from the project root to add this repository directory to your **current user's** `PATH` without replacing any existing entries:

```powershell
.\Install-SirenaCommand.cmd
```

Open a new terminal, then use the managed commands from any directory:

```powershell
sirena start     # starts Sirena (or opens an already healthy server)
sirena status    # shows running/stopped and managed/unmanaged ownership
sirena stop      # stops only the listener proven by Sirena's project PID marker
```

`sirena` by itself remains shorthand for `sirena start`. `sirena stop` deliberately refuses to stop a healthy server that was started outside this launcher's project marker; it never treats a port-discovered process as permission to kill it. The command keeps pointing to this copy of Sirena, so rerun the installer after moving the repository. To remove the current-user command later, run:

```powershell
.\Install-SirenaCommand.cmd -Remove
```

These commands control only the local Sirena process that this project launches. They do not grant Codex, a terminal, or Sirena extra sandbox permissions; they do not change firewall, router, Internet, or account access policy.

`start` intentionally keeps its terminal open while it owns the server, so startup failures remain visible and closing that terminal performs a clean shutdown. Use a second terminal for `sirena status` or `sirena stop`; a future explicit autostart/tray option can provide persistent background lifetime without hiding failures.

## Verify the project

```powershell
.\Test-Sirena.cmd
```

This runs backend and frontend tests, makes a production frontend build, and checks the launcher scripts. It does not start the app or scan media.

<details>
<summary>Safety and catalog principles</summary>

Sirena opens media roots for reading only. Normal application actions never rename, move, retag, rewrite, or delete audio files. It stores organization and playlists as logical catalog data instead.

- Matching Suno UUIDs may identify one generation; matching titles or filenames never do.
- Original playlist names, URLs, folder mappings, memberships, and import observations remain traceable.
- Personal 1–5 star ratings are separate from the multi-valued Type 0–5 classification.

</details>

<details>
<summary>Using the catalog, Daily 10, and scanning</summary>

In the Library and Organize views, click a star to set a personal rating, **Clear** to remove it, and a T0–T5 chip to toggle that Type. Library now has an editable comma-separated Styles column. Selecting a source playlist also exposes its Default styles; songs inherit those defaults for Explore without turning them into direct song annotations. Organize additionally supports Background-to-Stunner, notes, moods, issues, durable review batches, history, and undo. Changes save immediately. A gold underline identifies a Type seeded from an imported source playlist; its provenance stays available even if the Type is toggled off.

Collections are editable, ordered references to catalog tracks. They never copy or move source media. **Daily 10** keeps the same balanced set of ten available songs for your local calendar day across page refreshes and devices, so you can listen, rate, classify, complete, or skip them at your own pace.

The guarded scanner is sample-only. It cannot request a full scan and writes its proof artifact under `data/reports/`:

```powershell
.\Start-Sample-Scan.cmd -LibraryRoot "<library-root>" -SampleLimit 150
```

When the sample looks right, the separate full-scan command reads every WAV in an already registered library root. It accepts the catalog root ID or an unambiguous label, never a filesystem path. It is synchronous (there is no per-file progress), creates a matching SQLite backup and JSON export immediately before and after the scan, and writes a report under `data/reports/`. Stop the Sirena server first so it is the only catalog writer:

```powershell
.\Start-Full-Scan.cmd -RegisteredRoot "<registered root ID or label>" -Confirm
```

The command only reads source media; it does not rename, move, retag, or modify WAV files. The regular HTTP API remains unable to start a full scan unless separately enabled in configuration.

</details>

<details>
<summary>Settings, customization, repair, and shortcut</summary>

By default, Sirena stores its catalog in `data/`. Copy `.env.example` to `.env` only to override project-local catalog or backup locations; `.env` is ignored by Git. Library roots are stored in the local catalog rather than committed configuration. The guarded sample-scan command above registers a root while previewing it; full scans accept only an already registered root.

To validate the installed environment without changing dependencies or the build:

```powershell
.\Repair-Sirena.cmd
```

Use `-Repair` only when recreating a missing virtual environment, reinstalling locked dependencies, or rebuilding `frontend/dist`:

```powershell
.\Repair-Sirena.cmd -Repair
```

To add a current-user desktop shortcut, run:

```powershell
.\Install-SirenaShortcut.cmd
```

It will not replace an existing `Sirena.lnk` unless `-Force` is supplied. These `.cmd` entry points invoke PowerShell with the needed execution-policy bypass for this project only.

</details>

<details>
<summary>LAN access and security</summary>

LAN access is off by default. To opt in, provision a PIN from the project root, then launch with `-Lan`:

```powershell
.\.venv\Scripts\python.exe -m app.provision_pin
.\Start-Sirena.cmd -Lan
```

The launcher temporarily gives only its Uvicorn child `SIRENA_LAN_MODE=true`, binds it to `0.0.0.0`, and still opens the local browser URL. It does not create a firewall rule or otherwise change network settings. If port 8000 already has a listener, LAN mode reuses it only after confirming that it requires authentication and listens beyond loopback; otherwise it stops with an explanation.

</details>

<details>
<summary>Backups and recovery</summary>

Each startup writes a timestamped SQLite backup under `data/backups/` and a matching human-readable catalog export under `data/exports/`; the newest 10 of each are retained by default. Before a migration changes an existing catalog, Sirena writes the backup first, then creates a fresh backup and export after startup.

These artifacts contain catalog data—ratings, classifications, annotations, source playlists, provenance, batches, and collections—not WAV files or copied audio. `POST /api/durability/snapshot` creates an extra snapshot, and `GET /api/durability` reports the latest retained artifact names.

To restore a supported JSON export (legacy versions 1–4 or the current version 5), first stop Sirena and any SQLite browser. From the project root, use the execution-policy-safe offline command and its explicit confirmation:

```powershell
.\Restore-Sirena.cmd -ExportPath .\data\exports\catalog-YYYYMMDDTHHMMSSffffffZ.json -Confirm
```

The command validates the entire export and imports it into a separate temporary database at the current schema before opening the live catalog. It checks SQLite integrity and every foreign key, writes a new SQLite backup and JSON export of the current catalog, then atomically replaces the configured catalog. If validation or replacement cannot be completed safely, it leaves the live catalog in place. It never reads, copies, or changes WAV files or configured media roots.

Set `SIRENA_BACKUP_RETENTION_COUNT`, `SIRENA_BACKUP_DIR`, or `SIRENA_EXPORT_DIR` in `.env` only when the defaults need changing. Existing `AMADEUS_*` settings remain supported as migration aliases, and `data/amadeus.sqlite3` remains the intentional legacy catalog filename.

</details>

<details>
<summary>Development workflow</summary>

`Repair-Sirena.cmd -Repair` is the preferred reproducible setup path: it installs `backend/requirements.lock`, installs the local backend editable with `--no-deps`, then uses `npm.cmd ci` for the locked frontend tree.

For development servers, first complete setup, then use two PowerShell windows from the project root:

```powershell
Set-Location .\backend
..\.venv\Scripts\python.exe -m alembic upgrade head
..\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

```powershell
Set-Location .\frontend
npm.cmd run dev
```

For an explicit one-off migration target, use the virtual-environment-qualified Alembic command from `backend/`:

```powershell
..\.venv\Scripts\python.exe -m alembic -x database_url=sqlite:///C:/path/catalog.sqlite3 upgrade head
```

Alembic uses the app's `SIRENA_DATABASE_URL` setting and continues to accept `AMADEUS_DATABASE_URL` as an alias.

</details>

<details>
<summary>Local companion API</summary>

Sirena exposes a deliberately narrow, read-only REST contract at `/api/companion/v1` for the future Angor controller. It includes catalog status, title search (up to 25 results), safe track lookup, minimal collection listing, deterministic Explore previews, and a deterministic natural-language recommendation interpreter. The latter understands title lookup plus rating, Type, and Background-to-Stunner requests; it never invokes a model by default.

Responses omit media paths and filenames, source URLs and folders, notes, raw assets, streams, scanner controls, and every mutation operation. On the normal local server, try `GET http://127.0.0.1:8000/api/companion/v1/status` or `POST /api/companion/v1/recommendations/interpret` with `{"request":"Give me a five-star song"}`. In LAN mode these routes use the same authenticated boundary as the rest of `/api`; cross-computer service authentication remains pending review.

</details>

<details>
<summary>Detailed project status</summary>

Completed work includes the approved read-only full-library import, durable local backups and exports, Organize and Daily 10 review batches, logical collections, the initial Explore queue experience, private Telegram Daily 10 delivery and interactions, the read-only local companion API, and local launch/repair/shortcut tooling.

Open work includes version inference, song-family tools, external imports, collection lineage/history controls, a persistent background-service or tray mode, broader real-device review, firewall-rule execution, LAN opt-in completion, shortcut execution confirmation, optional model-assisted recommendations, and further visual polish.

The current forward-looking work is in [docs/ROADMAP.md](docs/ROADMAP.md). The detailed product plan and project evolution remain in [docs/MASTER_PLAN.md](docs/MASTER_PLAN.md).

</details>
