# Sirena Roadmap

This roadmap records the forward-looking work identified in the December 1, 2026 public-release audit. It is the current planning reference for unfinished product, architecture, and release work. The dated investigation logs and `MASTER_PLAN.md` preserve the reasoning and evolution behind these priorities.

Sirena remains local-first. Music-library roots are read-only media sources: planned organization, metadata, duplicate detection, and collection features belong in the application database and must not rename, move, retag, consolidate, or delete source audio.

## Planned and partially implemented features

### YuE2

This work concerns YuE2 audio generation, not Vue 2 testing. A one-second RX 7800 XT/Vulkan render produced valid, non-silent audio in about 18 seconds, but repeatability and an integration layer have not been established.

Next experiment:

1. Run fixed-seed 15-, 30-, and 60-second cases.
2. If those are stable, test a two- or three-minute generation.
3. Record wall time, checksum, non-silence, failures, output length, and peak VRAM.
4. Write outputs only to ignored project experiment directories.
5. Build a thin optional adapter only after repeatability is established.

Keep recommendation and generation AI modular and behind catalog-quality work, consistent with the project priorities.

### Telegram

The core integration is substantially more complete than older planning documents imply. Remaining worthwhile work:

- Bound the derived-MP3 cache by age and total bytes.
- Test stale Telegram `file_id` recovery against a live bot.
- Add `/privacy` and `/forget` commands.
- Add explicit autostart status, installation, and removal behavior.

Callback acknowledgement and caption editing are already implemented and should not remain listed as missing.

### Other confirmed gaps

- Safe localhost/admin library-root management
- Source and Suno playlist import
- Version inference with explicit confidence and source fields
- Generation and family-link UI
- Collection-lineage UI
- Smart rule-based collections
- Persistent listening events
- Background and incremental scan jobs
- Explore type legend, taxonomy editor, and accessibility refinement
- Browser-level end-to-end testing

## Structural improvements

Avoid a pre-release big-bang refactor. After release, split the application by domain and preserve behavior with focused tests.

Proposed backend structure:

```text
backend/app/
|-- api/
|-- schemas/
|-- services/
|-- integrations/
|   `-- telegram/
`-- main.py
```

At the audit baseline, `main.py` was roughly 2,900 lines and the Telegram module roughly 970 lines. Keep application creation and route registration in `main.py`; move domain behavior into services one area at a time.

Proposed frontend structure:

```text
frontend/src/
|-- api/
|   |-- auth.ts
|   |-- catalog.ts
|   `-- telegram.ts
|-- features/
|   |-- library/
|   |-- player/
|   |-- collections/
|   |-- organize/
|   |-- explore/
|   `-- settings/
`-- app/
```

At the audit baseline, `App.tsx` was 724 lines, the API client 807 lines, and the Telegram test 1,145 lines. Split these and the large global stylesheet incrementally, with one domain and its tests per pull request.

## Applicable external ideas

High-value ideas that fit Sirena's local-first model:

- Add browser [Media Session API](https://developer.mozilla.org/en-US/docs/Web/API/Media_Session_API) support for lock-screen metadata and hardware media controls.
- Use watcher-assisted incremental scans plus periodic full reconciliation. Never classify media as deleted when a root is unavailable or a scan fails.
- Add rule-based smart collections with refreshable materialized membership.
- Offer optional [Chromaprint](https://acoustid.org/chromaprint) duplicate suggestions. Treat matches as evidence only; never automatically merge records or mutate source media.
- Consider a minimal installable PWA later, but do not cache audio or API responses in a service worker. Address trusted-LAN HTTPS first.
- Add compatibility transcoding only for demonstrated browser codec failures, using bounded, cancellable, project-local cache jobs.

Lower priority or poor fits for the current stage are embedding-first recommendations, autonomous metadata rewriting, cloud-first synchronization, automatic duplicate consolidation, and a large LLM intent layer.

## Verification baseline

The December 1, 2026 audit recorded this passing baseline:

- Backend: 90 tests passed
- Frontend: 10 test files and 72 tests passed
- TypeScript and Vite production build passed
- Windows launcher tests passed
- Alembic had one head and reported no pending schema changes
- `pip check` passed
- The npm dependency tree was internally consistent
- Markdown relative-link scan passed
- `git diff --check` passed
- The working tree was clean
- No source-media mutation occurred

These are historical audit results, not a substitute for rerunning verification after changes.

Remaining verification gaps at that baseline:

- `npm audit` could not complete because network access was unavailable.
- Python exact-lock fidelity was weak: installed `certifi` and `opentelemetry-api` patch versions differed from the lock even though Repair validation passed.
- The Python lock was unhashed and appeared to retain an unused `httpx` and `httpcore` dependency chain.
- CI tested Python 3.12 and 3.13 while launcher behavior supported 3.14.
- There was no Playwright clean-clone/browser smoke test.
- CI lacked secret scanning, dependency review, SBOM generation, and artifact attestations.

## Implementation order

### 1. Publish the current repository

- Publish the existing repository as an actively developed, source-available project rather than creating an artificial new major version.
- Retain the README screenshots, approved Suno song and playlist links, bundled licensed demo WAVs, and useful project-evolution documents.
- Keep local credentials, catalogs, logs, exports, caches, and other runtime state ignored and untracked.
- Treat the historical Windows username and library-layout references as non-secret project history; current public-facing files use generic paths.

### 2. Fix onboarding

- Completed for publication: sample-scan paths are resolved before changing directories, caller-relative and missing-root behavior is tested, and the README contains a working demo-first sequence.

### 3. Resolve public-contract gaps

- Centralize and implement the advertised v6 classification support.
- Completed for publication: blanket-ignore project-local `/data` and `/config` contents while retaining optional `.gitkeep` exceptions.
- Add a redacted playlist-registry template.
- Completed for publication: document Telegram polling direction, audio-upload opt-in, FFmpeg settings, derived-cache behavior, and cloud-storage consequences.

### 4. Reconcile documentation and experiments

- Move dated plans into History and Research without deleting their chronology.
- Preserve every screenshot used by the README; review unreferenced historical screenshots later without making publication depend on their removal.
- Move the local-intent evaluator into an explicitly labeled Experiments area.

### 5. Strengthen release engineering

- Regenerate and hash the Python lock.
- Verify and remove the unused HTTP dependency chain if confirmed.
- Make Repair validate exact locked versions.
- Add Python 3.14 to CI or cap the declared supported range.
- Add `.gitattributes`, `CHANGELOG.md`, dependency review, secret scanning, and SBOM generation.

### 6. Exercise the public artifact

- Test from a fresh clone of the public repository.
- Repair, demo scan, start, authenticate, browse, range-play audio, use Explore and Collections, and open Settings.
- Run the test suite, security scans, license inventory, and release checklist.
- Tag the first public version.

### 7. Improve post-release reliability

- Add Media Session support.
- Add Telegram cache retention and lifecycle controls.
- Add a safe root manager.
- Add incremental and background scans.
- Add Playwright browser coverage.

### 8. Expand the product

- Add importers, version inference, family links, lineage UI, smart collections, listening history, and Explore refinement.
- Consider a YuE2 adapter, PWA, Chromaprint, and local-AI parsing only after the reliability work.
