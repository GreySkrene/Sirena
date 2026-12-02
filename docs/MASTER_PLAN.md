# Sirena — Master Product and Implementation Plan

Status: local listener foundation integrated; approved read-only full-library catalog imported, October 2026<br>
Project location: repository root<br>
Primary media location: user-configured external library root

## 1. Vision

Build Sirena, a Windows-first local music application for browsing, playing, exploring, and gradually organizing a large personal library of Suno-generated music. The application will run as a local web server with a polished browser interface. It will initially be opened on the host computer and will later be available to phones and tablets on the trusted private network behind a PIN.

The application has three primary experiences:

1. **Library:** browse source playlists and editable collections, search and filter tracks, and use a persistent music player.
2. **Organize:** receive a manageable batch of tracks, listen, classify, rate, relate, and flag them for future work. Daily 10 provides one stable ten-song review batch per local calendar day.
3. **Explore:** use a futuristic spinner/color-wheel interface plus a Background-to-Stunner control and other filters to generate an exploratory listening queue.

The application database is the organization layer. Audio files remain on the hard drive and are not renamed, moved, or edited by normal application operations.

## 2. Confirmed product decisions

- Run a FastAPI backend with a React/TypeScript frontend and SQLite catalog.
- Keep the project, database, cache, and exports on the SSD under the project directory.
- Stream WAV files directly from the fixed `E:` hard drive using HTTP range requests.
- Provide both a terminal start command and a double-click Windows launcher. A current-user desktop-shortcut installer is available but only creates a shortcut when explicitly run.
- Serve localhost first. LAN/PIN login support is implemented as an explicit opt-in; do not expose the application to the public internet.
- Scan the primary Suno downloads plus legacy/display/published areas so older ratings and publication status can be recovered.
- Treat source folders/playlists as immutable import history and editable collections as the new organization layer.
- Allow a generation to belong to any number of playlists, collections, navigation facets, styles, and `type 0–5` values without copying audio.
- Keep ordinary personal star ratings separate from the special `type 0–5` system.
- Infer Suno version from evidence and record the source and confidence; allow correction.
- Do not automatically equate identical titles. A forgotten title change may hide an entirely different song.
- Defer lyrics and local-AI integration until the core catalog is useful.

### 2.1 Integrated implementation status

- **Completed locally:** approved read-only full-library catalog import; project-local SQLite durability snapshots and human-readable JSON exports; Organize batches plus date-stable Daily 10 review batches with immediate annotation editing, history, and undo; editable logical collections with ordered members; an initial polished Explore queue interface; localhost launcher, repair, and desktop-shortcut installer scripts; and LAN-mode PIN login/session protection.
- **Deliberately not represented as complete:** Suno-version inference, family/relationship workflows, published/legacy/DigiKam imports, and source-registry import tooling are not implemented. Version-1 JSON export restore is now available as a validated offline operation.
- **Partially delivered:** collection lineage and append-only collection history exist in the catalog/API, but their UI is not exposed. Explore has its initial interaction and queue/save flow, but still needs real-library taxonomy validation and a full interaction/accessibility polish pass. The responsive implementation has not yet had a real phone/tablet device review.
- **Opt-in operations still pending:** no shortcut has been installed, no LAN instance has been enabled, and no Windows Firewall rule has been created by the application. The launcher intentionally leaves firewall configuration unchanged.

## 3. Current library baseline

As of the initial audit:

- 5,172 WAV files occupying about 201.28 GiB.
- 144 top-level playlist folders under `Suno Downloads 2026`.
- 4,298 files with embedded Suno UUIDs.
- 874 files without embedded Suno UUIDs.
- About 2,178 unique embedded Suno UUIDs.
- Heavy intentional overlap: one generated track may be copied into many physical playlist folders.
- The existing `Website` directory is media and artwork, not application code.
- The local DigiKam catalog currently contains only 378 older WAV records, not the full new library.

These figures are a planning baseline and must be recomputed by the application's first scan.

## 4. Source locations and roles

Configure library roots rather than hard-coding one directory:

| Initial source | Intended role |
|---|---|
| `<primary-library-root>\Suno Downloads 2026` | Primary and expected-complete source playlist collection |
| `<primary-library-root>\Songs To Display` | Legacy collection; possible old ratings, alternate formats, and display candidates |
| `<primary-library-root>\Website` | Published/site subset and artwork candidates; membership implies a `published` signal |

The scanner must tolerate an unavailable drive, show media as offline rather than deleting catalog records, and allow additional roots later.

## 5. Domain model

### 5.1 Physical asset

A file at a specific path. Store path, library root, size, modification time, format, duration, sample rate, channels, availability, quick scan state, and optional full content hash. Multiple assets may represent one generation.

### 5.2 Generation

A distinct playable Suno output. Prefer the embedded Suno UUID as identity. A generation owns playback-oriented metadata: title, creation time, Suno version, version confidence/source, duration, ordinary rating, Background-to-Stunner score, notes, and technical attributes.

Two files with the same Suno UUID are the same generation. Two files with the same title are not necessarily the same generation.

### 5.3 Song family

An optional, user-confirmed relationship grouping genuinely related generations: original, cover, remaster, extension, remix, mashup, duet, or other derivative. Filename markers may produce suggestions, but never automatic irreversible grouping. Identical titles alone are only a weak suggestion.

Examples:

- Several copies of one `Angel Kiss.wav` UUID are one generation with many playlist memberships.
- An `Angel Kiss (Remastered) (Cover)` UUID is a separate generation that may be linked to the same family.
- Several `Anywhere.wav` UUIDs may be unrelated compositions whose title was never changed; they remain independent unless confirmed.

### 5.4 Source playlist

An immutable record of an imported Suno/local playlist: original Suno name and URL, local folder, import timestamp, detected song order when available, and scan history. Source playlists remain traceable even after their content is reorganized.

### 5.5 Library collection

An editable logical playlist. Collections can rename, combine, split, or replace source playlists without changing folders. Store parent/category, aliases, purpose, version scope, rules/manual membership, and historical lineage such as `derived from`, `merged into`, or `replaced by`.

### 5.6 Classification

Use first-class tables rather than packing everything into filenames:

- Ordinary personal rating: 1–5 stars plus unrated.
- User types: multi-valued `type 0` through `type 5`.
- Primary style and additional styles: multi-valued.
- Mood, energy, vocal/instrumental, language, voice qualities, persona potential, and issue/fix tags.
- Background-to-Stunner: integer 1–7, with a clear midpoint. This describes whether a track works as background listening or as a distinctive standalone song, independently of quality and personal star rating. An excellent background track and a merely good standalone track are both possible.
- Published state and source evidence.
- Suno version and evidence confidence.

### 5.7 User type semantics

Preserve these as editable descriptions and allow multiple types per generation:

| Type | Initial meaning |
|---|---|
| Type 0 | Has a cool part, though the overall song may not work |
| Type 1 | Other people might like it, but the user does not |
| Type 2 | The user likes it, though other people might not |
| Type 3 | Alright or promising, but needs to be redone or fixed, such as making it clearer or changing the singer |
| Type 4 | An alright song |
| Type 5 | A song that has been meaningful to the user at some point |

Do not translate these types into ordinary numeric quality rankings.
The existing `0 Star` through `5 Star` source playlists seed the corresponding Type 0–5 classifications with provenance. They do not seed ordinary 1–5 personal star ratings. Keep the original playlist names and memberships as immutable source history; later user type edits are separate overrides, not changes to imported evidence.

## 6. Identity and duplicate strategy

Duplicate detection must distinguish physical duplication from musical similarity:

1. Parse embedded WAV `ICMT` metadata for the Suno UUID and creation time.
2. Treat matching Suno UUIDs as one exact generation with multiple assets.
3. For files without UUIDs, group candidates cheaply by file size and duration.
4. Compute a full SHA-256 only for UUID-less assets or plausible collision groups; run this as resumable background work.
5. Treat equal full hashes as exact byte copies.
6. Later add a local audio fingerprint for re-encoded or metadata-modified copies; label these as suggestions requiring review.
7. Never delete redundant assets automatically. A future cleanup report may recommend canonical files after backup and explicit approval.

DigiKam import is supplemental. Its database stores `uniqueHash` and file size and correctly grouped renamed exact copies in the older collection, but its WAV coverage is incomplete and its image-similarity database should not be treated as an audio-fingerprint source.

## 7. Suno version inference

Store `version`, `version_source`, `version_confidence`, and an optional explanation. Use this precedence:

1. User correction (`manual`, authoritative).
2. Authoritative Suno page/metadata retrieved later (`suno`, high confidence).
3. Explicit version-specific source playlist (`playlist`, medium/high confidence).
4. Embedded creation date compared with release boundaries (`date`, low/medium confidence).
5. Unknown.

Initial official release boundaries:

| Version | Boundary used for inference |
|---|---|
| v3 | Spring 2024 |
| v3.5 | Early access May 24, 2024; broad release May 30, 2024 |
| v4 | November 19, 2024 |
| v4.5 | May 1, 2025 |
| v4.5+ | July 2025 |
| v5 | September 23, 2025 |
| v5.5 | March 26, 2026 |

Date inference is never definitive because older models remained selectable after newer releases.

## 8. Information architecture

### 8.1 Library

- Playlist/collection sidebar with search, facet groups, counts, and source/editable distinction.
- Track table/grid with title, duration, version/confidence, types, rating, style, spectrum score, availability, and relationship indicators.
- Search across titles, aliases, notes, playlist names, styles, and IDs.
- Filters for source playlist, collection, version, type, rating, style, mood, vocal/instrumental, published, needs-cover/issues, and metadata completeness.
- Saved filters and manually ordered collections later.

Suggested navigation facets may overlap without duplicating audio:

- Ratings and user types
- Suno versions
- Styles and moods
- Production sessions/experiments
- Song families/projects
- Covers and remediation
- Publishing/website candidates
- Personal occasions
- Utility/reference/persona material

### 8.2 Persistent player

- Play, pause, seek, previous, next, queue, shuffle, repeat-one/repeat-all, volume, and playback history.
- Persistent mini-player across routes plus an expanded now-playing view.
- HTTP byte-range support for responsive WAV seeking.
- Clear offline/missing-file behavior.
- Remember queue and current position across refreshes.
- Later considerations: crossfade, gapless playback, replay gain, compressed listening cache, media keys, and installable/PWA behavior.

### 8.3 Organize

Present a configurable batch of 5–15 generations; default to 10. Exact duplicate assets must not appear as separate listening tasks.

Modes:

- **Discovery:** prioritize unrated/unclassified generations.
- **Cleanup:** prioritize uncertain duplicates, missing version, incomplete metadata, needs-cover tracks, and conflicting imports.
- **Rediscovery:** resurface previously rated tracks not heard recently.
- **Balanced (default):** combine the above, biased toward unrated tracks.
- **Focused:** constrain by playlist, collection, style, type, or version.

Organization controls:

- Ordinary 1–5 rating.
- Multi-select Type 0–5.
- Background-to-Stunner 1–7.
- Primary and additional styles.
- Mood and energy.
- Vocal/instrumental, language, voice quality, and persona potential.
- Issue tags: voice, instrument, mix, structure, ending, artifacts, lyrics, or other.
- Relationship suggestions and manual family linking.
- Notes, skip, undo, replace batch, and keyboard shortcuts.

The integrated workflow provides batches, immediate saves, visible confirmation, an audit/history record, and undo. Relationship/family linking, version inference/correction, and the remaining vocal/language/persona metadata controls are still future work.

### 8.4 Explore wheel

The wheel should combine the physical feel of a carnival spinner with the continuous visual language of a color picker, presented as a futuristic music-navigation instrument.

Functional design:

- Large style regions around the circumference: Epic, Rock, Sweet/Melodic, EDM, Calm/Ambient, Funny/Novelty, and other categories discovered during classification.
- Clicking a region selects a discrete style.
- Selecting near a boundary optionally creates a weighted blend of adjacent styles.
- A center action/spin creates a temporary exploratory queue, with tasteful motion and sound-optional feedback.
- Background-to-Stunner is a prominent horizontal control beneath or through the wheel.
- Optional filters: Suno version, vocal/instrumental, energy, rating floor, familiarity, and duration.
- Display why each result matched and allow quick tuning/re-spin.
- Save a generated queue as a collection.

Current delivery: the initial polished Explore screen provides style-wheel selection, spectrum/rating/type/source/collection filters, reproducible queue generation with match reasons, re-spin, playback, and save-as-collection. Its supported filters intentionally match only current catalog fields; it does not claim version, duration, energy, vocal/instrumental, familiarity, or AI signals.

Remaining design requirements:

- Spend a dedicated prototype/polish phase on interaction, visual hierarchy, animation, and usefulness.
- Avoid turning the wheel into a purely random novelty; selection weights must be understandable.
- Provide accessible non-radial controls, keyboard support, reduced-motion behavior, and sufficient contrast.
- Test several category layouts with real library data before locking the taxonomy.

## 9. Playlist organization and history

Maintain a source registry in `docs/PLAYLIST_REGISTRY.md` and eventually seed it into the database.

Source playlists remain immutable historical objects. Editable collections may:

- Adopt a clearer display name.
- Merge multiple source playlists.
- Split one large source by version, date, style, or project.
- Become a child of a broader collection.
- Be marked superseded without losing its source link.

Examples to evaluate, not automatically execute:

- Combine `Epic Morality 2 - Day`, `Flame`, `Hero`, and `Tower` into a cleaner author/project collection while preserving each origin.
- Reinterpret `Good Songs 3`, `4`, `5`, `5.5`, and `6` based on the actual model, date range, and purpose rather than assuming the number always means the same thing.
- Combine `Needs Cover` sources by model or style while retaining issue details and original playlist lineage.
- Decide whether broad traits such as Funny, Listen Easy, Inspire, Epic, and Sweet are cross-version collections or version-specific subcollections after inspecting their actual membership.
- Retain session/method playlists such as `Dad's Bday`, `V5.5 - AI Court`, `V5.5 - Dreams`, and `V5.5 - Electro Fem` as project/session facets when that history is useful.
- Treat `Voice Display 5.5` as a persona/voice-reference collection rather than an ordinary genre.

Suno playlist order is not required for the initial release. Default sorting should support title, creation date, imported order when available, rating, version, recent play, and random. Manual collection order can be added later.

## 10. Published and legacy data

- Scan `Website` and attach a `published` evidence record to matching generations using Suno UUID, exact hash, or reviewed filename/duration matching.
- Treat adjacent JPEG/PNG files as artwork candidates, not automatically authoritative covers.
- Scan `Songs To Display` as a legacy source and reconcile it with the primary library.
- Optionally import DigiKam ratings read-only from a user-configured database where a reliable asset match exists.
- Mark imported ratings with source and timestamp; do not overwrite newer application ratings.
- Never depend on DigiKam being installed or its database being available after the optional import.

## 11. Technical architecture

### Backend

- Python 3.12+ and FastAPI.
- SQLAlchemy 2 with Alembic migrations.
- SQLite in WAL mode for the single-household deployment.
- Pydantic settings with paths kept in an uncommitted local config file.
- Background job table for scans, hashes, metadata inference, and later fingerprints.
- REST endpoints initially; WebSocket or server-sent events only for scan/player progress where useful.
- Static production frontend served by FastAPI so normal use requires one local server process.

### Frontend

- React, TypeScript, and Vite.
- TanStack Query for server state and caching.
- A lightweight router and accessible component primitives.
- Native HTML audio initially, wrapped in one persistent player service/store.
- SVG/Canvas for the Explore wheel based on prototype performance and accessibility.
- Responsive desktop-first layout that remains usable on phones and tablets.

### Suggested API surface

- `GET /api/health`
- `GET/POST /api/library-roots`
- `POST /api/scans` and `GET /api/scans/{id}`
- `GET /api/generations` and `GET/PATCH /api/generations/{id}`
- `GET /api/generations/{id}/stream`
- `GET /api/source-playlists`
- `GET/POST/PATCH /api/collections`
- Membership endpoints for collections, styles, types, and families.
- `POST /api/organize/batches`
- `POST /api/explore/queues`
- `GET /api/player/history` and queue/session persistence endpoints.
- Export/import and backup endpoints before substantial manual classification begins.

API details may evolve, but IDs, many-to-many membership, confidence/source fields, and non-mutating media behavior are invariants.

## 12. Startup, desktop integration, and network access

### Initial development/use

- Completed: PowerShell and batch launchers start the server, wait for the exact health response, prevent unsafe reuse of port 8000, and open the browser. The repair script validates the environment and can explicitly rebuild it.
- Provide an explicit development command with visible logs.
- Avoid requiring Node during normal use after the frontend is built.

### Polished local release

- Completed in code: provide a current-user desktop-shortcut installer. It does not create or replace a shortcut until the user explicitly runs it; a custom icon is still not provided.
- Prevent accidental duplicate server instances.
- Offer a small status/log window or tray behavior only if it improves usability.
- Later evaluate packaging the backend and static frontend into a Windows executable.

### Private network

- Completed foundation: bind to localhost by default, opt in to all-interface LAN binding only with the launcher switch, and protect LAN mode with a session login backed by a salted PIN verifier.
- Remaining operational work: perform an intentional LAN opt-in and real trusted-device review; review and, only if desired, execute a Windows Firewall rule scoped to the private profile. The application does not create firewall rules or router port forwarding.
- Never configure router port forwarding or public exposure.

## 13. Data durability and privacy

- The catalog contains local paths and personal preferences; keep it local.
- Make the SQLite database replaceable from source scans, while treating manual annotations as valuable state.
- Completed: create automatic timestamped database backups with retention and a human-readable JSON export that includes catalog/provenance, annotations, batches, collections, lineage, and history.
- Completed: provide a reviewed offline JSON restore workflow that validates the full input, builds a separate current-schema catalog, preserves imported-source history and user relationships, snapshots the current catalog, and atomically replaces it without touching media. Current portable exports are version 5; legacy versions 1–4 remain supported.
- Keep source URLs and naming history in both the database and a human-readable/version-controlled export.
- Use migrations for every schema change.
- Log scan decisions and errors without logging PINs or sensitive data.

## 14. Delivery roadmap and priorities

### Phase 0 — Project foundation and catalog proof

- Completed foundation: repository, Python backend, React frontend, tests, configuration, migrations, launcher/repair/shortcut scripts, durability snapshots/exports, and a read-only WAV/UUID catalog path.
- Completed: two identical capped, folder-stratified, read-only samples of the primary library, with matching manifests, zero anomalies, zero mutation mismatches, and successful range playback checks. See [the sample proof](SAMPLE_SCAN_PROOF_2026-10-13.md).
- Active: review the sample proof and decide whether to authorize full indexing.
- Blocked pending review: any full-library scan or broad indexing of the 201 GiB library.

Exit condition: reproducible real-library sample scans with trustworthy counts, stable IDs, documented anomalies, and user approval to proceed to full indexing.

### Phase 1 — First usable listener

- Integrated: playlist/collection browsing, search, core filters, range-based WAV playback, startup scripts, and localhost browser launch.
- Remaining validation: exercise the listener against the explicitly authorized full catalog and real phone/tablet devices; keep offline-drive behavior in that acceptance review.

Exit condition: daily usable access to every imported playlist and reliable playback.

### Phase 2 — Organization and metadata

- **Completed:** ordinary 1–5/unrated ratings, multi-select Type 0–5 overrides, Background-to-Stunner, notes, styles, moods, issues, revision-conflict detection, annotation history/undo, and Discovery/Cleanup/Rediscovery/Balanced/Focused batches. Imported source Type evidence remains immutable.
- **Completed:** automatic SQLite backup and JSON export before substantial manual classification.
- Remaining: version inference with confidence/correction, relationship suggestions and manual song-family tools, and the planned vocal/language/persona controls.

Exit condition: the user can progressively classify the library without losing work or seeing exact duplicates as separate tasks.

### Phase 3 — Playlist refactoring

- Completed: editable logical collections with metadata, aliases, hierarchy, ordered membership, archive/unarchive, optimistic revisions, and API-level lineage/history/undo. They only store catalog references.
- Remaining: source registry UI and Suno URL preservation/import, collection lineage/history UI, merge/split workflows, saved filters/smart collections, and published/site/DigiKam imports.

Exit condition: confusing legacy playlists can be reorganized reversibly and traced to Suno.

### Phase 4 — Explore wheel

- Completed initial delivery: wheel-based style selection, spectrum and catalog-backed filters, exact match explanations, re-spin, playback, and save-as-collection.
- Remaining: validate category geometry against a substantially classified real catalog; develop optional weighted boundary behavior; and complete the dedicated visual, interaction, accessibility, and cross-device polish pass.

Exit condition: Explore is both delightful and consistently produces useful queues.

### Phase 5 — Home-network and desktop polish

- Completed foundation: PIN authentication/login, explicit LAN binding, robust launcher/repair instructions, and a current-user shortcut installer.
- Remaining: real responsive phone/tablet review, deliberate LAN opt-in on a trusted device, a reviewed private-profile firewall action if needed, actual shortcut installation, a custom icon, and optional executable packaging.

Exit condition: safe, convenient use from the host PC and trusted household devices.

### Phase 6 — Local AI recommendations (back burner)

- Export a compact, searchable metadata tree separate from audio.
- Define a local recommendation interface that receives mood/natural-language requests and returns generation IDs plus explanations.
- Integrate an interchangeable local provider such as Ollama or llama.cpp only after non-AI filtering/recommendation works well.
- Let the model ask clarifying questions and create temporary or saved collections; never give it direct file-deletion authority.
- **Implemented foundation:** Sirena owns a small versioned, read-only REST contract under `/api/companion/v1`; the separate Angor project can wrap those calls as MCP tools. It provides status, bounded/redacted track search, safe track lookup, collection listing, deterministic read-only Explore preview, and a deterministic natural-language intent interpreter for title, rating, Type, and Background-to-Stunner requests. It does not expose SQLite, media paths, filenames, source URLs/folders, notes, raw filesystem access, scanning, streaming, Telegram transport, or mutations to the model.
- Keep Angor's controller on the Sirena computer when practical. It can call Sirena over localhost while LM Studio's LM Link routes only LLM inference to the NVIDIA computer. Cross-machine Sirena calls require a separate scoped read-only credential and encrypted/private transport; the existing browser PIN cookie is not the permanent service credential.
- Player control waits for persisted listening events plus a browser player command/event bridge. Any future persistent change requires explicit confirmation and must use existing revisions/history; source-media mutation remains forbidden.

Exit condition: useful conversational recommendations that remain local, auditable, and replaceable.

### Phase 7 — Optional remote grading batches (post-core, non-blocking)

- After the local browser, player, catalog, grading, collections, and Explore experiences work well, optionally send configurable-frequency grading batches through Gmail for use away from home.
- Grading messages may provide links to the local application or smaller derived listening copies when attachments or remote access are more practical; never modify, move, rename, retag, rewrite, or delete original audio files.
- Choose and configure the Gmail account later; this feature must not block the core application or require a decision about the account during initial implementation.
- Each message must explain the available reply formats for ordinary stars, multi-valued Types 0–5, Background-to-Stunner, styles, mood, energy, vocal details, persona potential, issues, and notes, with enough context to apply replies to the intended generations.

Exit condition: optional remote grading is reliable, auditable, and fully separate from the local-first core roadmap.

#### Telegram Daily 10 companion (delivery and grading implemented)

- **Initial local foundation implemented (November 2026):** the Settings API can save a BotFather token only to ignored local `.env` configuration and returns only a configured/not-configured state. It never writes the token to SQLite or returns it in status data. A one-time, 15-minute pairing code is stored only as a digest; the long-poll worker replay-protects fetched `/start <code>` updates, creates a pending request, and waits for local approval before the private chat is allowlisted.

- **Outbound companion delivery and grading implemented (November 2026):** Sirena now uses a stoppable, outbound-only Bot API long-poll worker—there is no webhook, listening port, or router configuration. It records each handled update before resuming at the next offset, stays `starting` until its first successful poll, and exposes only redacted operational errors. A locally approved private chat can receive the date-stable Daily 10 either on the opt-in local schedule or via `/daily`. With the separate audio-upload opt-in, Sirena builds project-local derived MP3 listening copies, sends paced playable cards, and reuses bot-scoped Telegram `file_id` handles; source WAVs remain unchanged. Opaque, identity-bound controls save stars, Types 0–5, Background-to-Stunner, completion, and associated notes through Sirena's normal revision/history path. Delivery receipts prevent whole-batch duplicates after retries, approval is rechecked before every card, and `/find` plus `/recommend` provide bounded text-only catalog discovery without exposing source data.

- **Portable-export privacy:** SQLite backups retain the full local companion state for disaster recovery. Human-readable JSON exports omit every Telegram table, including chat/user identifiers, pairing-code digests, update receipts, worker state, cards, and callback actions; restoring one of those exports therefore requires pairing Telegram again.

- Prefer a private Telegram bot with **long polling** for the Windows home server: the worker makes outbound HTTPS `getUpdates` calls, so it needs no public Sirena endpoint, router port-forwarding, or webhook receiver. Persist each successfully applied update ID before advancing the polling offset; Telegram retains undelivered updates for no more than 24 hours.
- Setup sequence: create the bot with `@BotFather`, keep its revocable token only in ignored local configuration, open the bot on the phone and send `/start`, then approve that exact Telegram user/chat in Sirena. Bots cannot initiate the first conversation; unknown chats must never receive catalog information.
- Send the existing date-stable Daily 10 as ten individually paced cards. Telegram's music-player API accepts MP3/M4A only and currently limits bot audio to 50 MB, so sending playable library audio requires an explicit privacy opt-in to create temporary derived MP3/M4A cache files. It must never modify source WAVs and must clearly disclose that the derived copies are uploaded to Telegram; a private Sirena listening link remains the fallback.
- Use inline rating/classification buttons and opaque, short-lived action IDs rather than paths or raw metadata. Validate the paired user, batch, track, and annotation revision; make each mutation idempotent, write normal Sirena history, acknowledge each callback promptly, and visibly update the sent card. Notes should be accepted only in a clearly associated reply flow.
- Run the local bot worker and daily sender only while the PC is awake; provide status, a manual “send today now” action, token-revocation/unpair controls, and tests for stale/replayed callbacks, restarts, duplicate updates, source-media non-mutation, and generated-audio cache cleanup.
- Research basis: [Telegram Bot API](https://core.telegram.org/bots/api), [Bot FAQ](https://core.telegram.org/bots/faq), [bot features](https://core.telegram.org/bots/features), and [Telegram privacy policy](https://www.telegram.org/privacy).

## 15. Test and acceptance strategy

### Catalog and identity

- Re-running an unchanged scan produces no duplicate database rows.
- Matching Suno UUIDs collapse to one generation with multiple assets/memberships.
- Same-title/different-UUID tracks remain separate.
- UUID-less equal hashes group as exact duplicates.
- Removing or disconnecting `E:` marks assets offline without deleting annotations.
- Scanner tests assert source file size, timestamp, and content remain unchanged.

### Playback

- Range requests return correct status, boundaries, length, and content.
- Seek works near the beginning, middle, and end of representative WAVs.
- Queue/history survive navigation and refresh.
- Missing files fail visibly and advance safely when requested.

### Organization

- Rating and Type 0–5 are independent.
- Multiple user types and styles can coexist.
- Rating and Type edits detect stale revisions, preserve the prior value on conflict, and write audit history without mutating imported source evidence.
- Daily batches deduplicate generations, respect filters, and can be regenerated.
- Undo and concurrent rapid edits do not lose the previous value.
- Import provenance prevents stale DigiKam data from overwriting newer edits.

### Collections and history

- Merge/split/rename changes logical collections only.
- Original source name, URL, folder, and lineage remain visible.
- One generation can appear in many collections without additional audio copies.

### Security and durability

- LAN mode is off by default.
- Protected endpoints require authentication when LAN mode is enabled.
- Backup restoration preserves all annotations and relationships.
- Logs and exports never contain PIN material.

## 16. Deferred questions

These do not block initial implementation:

- Lyrics ingestion and display.
- Exact initial wheel taxonomy; derive it from real classification data and prototypes.
- Crossfade, gapless playback, replay gain, and compressed listening cache.
- Whether source playlist order is worth recovering from Suno.
- Exact local-AI runtime/model.
- **YuE2 standalone experiment:** deferred and separate from Sirena's catalog/player. YuE2's official supported starting point is a BF16-capable NVIDIA GPU with 24 GB VRAM. GreySkrene's other NVIDIA PC with 12 GB VRAM may be tried only in the documented experimental low-VRAM path, with short requests and explicit acceptance of slow generation or out-of-memory failure; it is not guaranteed. The current Windows AMD 16 GB machine is not the preferred official Windows baseline: the official project marks Windows AMD acceptance as pending/experimental. Record environment, peak memory, duration, output artifacts, and failures; do not integrate it into Sirena unless that experiment succeeds. Sources: [YuE2 README](https://github.com/multimodal-art-projection/YuE/blob/main/README.md), [hardware guidance](https://github.com/multimodal-art-projection/YuE/blob/main/docs/hardware.md), and [generation guide](https://github.com/multimodal-art-projection/YuE/blob/main/docs/generation.md).
- Whether a full `.exe`, tray application, or PWA adds enough value after the launcher is polished.
- Any future physical duplicate cleanup; this requires its own backup and approval plan.

## 17. Immediate next actions

Work through the following reliability backlog strictly one independently reviewable item at a time. Each item is a safe stopping point: finish its focused implementation, tests, primary-agent review, and documentation before beginning the next item. This keeps session handoffs small and avoids leaving several partially integrated changes at once.

1. **Completed 2026-10-23:** clean-environment repair now selects and validates an installed Python 3.12-or-newer runtime instead of requiring exactly Python 3.12, with a side-effect-free regression check for interpreter selection.
2. **Completed 2026-10-23:** `Test-Sirena.cmd` now runs backend tests, frontend tests, the production frontend build, and launcher checks from any current directory; a least-permission Windows GitHub Actions workflow verifies Python 3.12 and 3.13 with Node 22 and locked dependencies.
3. **Completed 2026-10-23:** the README now keeps the quick look, screenshots, prerequisites, locked first-time setup, normal start, and one-command verification visible while placing deeper safety, customization, repair, LAN, recovery, development, API, and status material in collapsible sections. Execution-policy-safe `.cmd` entry points and corrected PowerShell/Alembic examples are documented and checked.
4. **Immediate guard completed 2026-10-23:** full scans now require explicit `SIRENA_ALLOW_FULL_SCAN=true` opt-in, the default API rejects them before scanner work begins, and sample scans remain available. **Still required before a real full-library run:** move long scans to a progress-reporting background workflow with safe cancellation.
5. **Completed 2026-10-23; extended 2026-10-27:** the offline JSON restore path validates format and complete schema shape, preserves IDs, annotations, history, provenance, collections, ordering, lineage, and playlist-style assignments, creates pre-restore SQLite and JSON snapshots, verifies integrity/foreign keys, atomically replaces the catalog, and never reads or changes source media. Current portable exports are version 5; legacy versions 1–4 remain supported, and version-1 exports restore with truthful empty playlist-style defaults.
6. **Completed 2026-10-23:** the rendered test harness covers Library current-track highlighting and its Now Playing/player update; saving Suno-version, Background-to-Stunner, type-classification, and personal-rating edits through the real App flow; the explicit Explore spin action producing and rendering its queue after the wheel settles; the draggable Background-to-Stunner range reaching the queue request; and keyboard hold/release on the center wheel control.
7. **Completed 2026-10-23:** session handoff review recorded the repository state, implemented durability/restore, Library, Organize, Collections, and Explore work, verification counts, and the guarded next step before any full scan. The transient handoff file was removed before public release.

### Current product backlog — Explore grading and style evidence

Work through these as separate, reviewable issues. Keep manual choices distinct from imported or model-inferred evidence, and do not change source media.

1. **Rate from an Explore queue.** Let each queue row open a compact annotation editor containing the same personal stars, Type 0–5, and Background-to-Stunner controls used elsewhere. Also offer an explicit “View in Library” action that switches tabs, preserves or clears filters deliberately so the generation is visible, highlights it, and places its row near the middle of the usable viewport.
2. **Keep Library’s current row clear of the player.** When Library follows the current track, center the row when possible; near either end of the list, ensure the row remains above the fixed player instead of accepting the nearest technically visible edge. Cover desktop and mobile player heights with a rendered interaction regression.
3. **Explain Types in Explore.** Add an accessible question-mark disclosure beside the Types legend using the editable Type 0–5 meanings in this plan. State explicitly that Types are multi-select personal classifications, not a numeric quality scale or the ordinary star rating.
4. **Partially completed 2026-10-27 — style entry and wheel taxonomy.** Library now has compact direct-song style editing, Organize retains its richer editor, and the six wheel categories expand to explicit canonical aliases rather than comparing slash-separated display labels literally. Remaining: vocabulary suggestions and the same compact editor in Explore.
5. **Foundation completed 2026-10-27 — playlist-level style evidence.** A source playlist can now hold multiple manually assigned default styles with independent optimistic revision and provenance. Songs expose direct, inherited, and effective styles separately; Explore uses the effective union, while playlist defaults never become direct song tags. Current JSON exports (version 5) preserve the assignments, and restore remains compatible with legacy versions 1–4. Remaining: logical-collection defaults, per-track rejection of an inherited value, and optional reviewed suggestions from obvious playlist names.
6. **Ingest richer metadata before analyzing audio.** Preserve raw imported values and their source. The current WAV path only extracts INFO/ICMT comments, which in the sample contain Suno identity and creation time rather than styles. A future reviewed Suno/export importer may add prompts or style fields, but must not depend on an undocumented live service as the only source of truth.
7. **Pilot optional local audio classification last.** Store predictions separately from manual tags with model name/version, label, score, timestamp, and source asset. Evaluate an offline model on a labeled sample before enabling suggestions; never promote predictions automatically. First candidate: Essentia’s Discogs-EffNet/MTG-Jamendo classifiers for fixed music taxonomies, subject to Windows packaging and non-commercial model-license review. A CLAP-based custom-label experiment is a later alternative if Sirena needs flexible labels such as “Epic” or “Stunner.”
8. **Prepare for multiple raters without changing today’s single-user behavior.** Introduce explicit local profiles and per-profile ratings/Types only when household accounts are added. Default Explore and Library to “my ratings”; make aggregate/average ratings opt-in, show rater count, keep each person’s value editable only by that profile, and never overwrite the owner’s historical `personal_rating` during migration.

After that reliability sequence:

1. Review the finished capped-sample application: Library/player, Organize edits/history/undo, Collections ordering, Explore queue/save flow, and the current dark-purple visual direction. Record functional and aesthetic feedback before adding more scope.
2. Review the completed [primary-library sample proof](SAMPLE_SCAN_PROOF_2026-10-13.md); keep full indexing blocked until explicitly authorized and until the full-scan guard/background workflow above is complete.
3. After full-scan authorization, catalog the library and implement the evidence-backed version, family, and legacy/published import work needed for reliable classification.
4. After the functional review, run a focused visual/accessibility pass. Preserve the bespoke CSS identity and first consider semantic design tokens plus selective accessible headless primitives (Base UI or Radix; optionally shadcn/ui as a copy-and-own layer) instead of adopting a full generic theme prematurely.
5. Only when desired, opt in to LAN, review a trusted device and private-profile firewall configuration, and explicitly install the desktop shortcut. Keep all of these operations local and reversible.
