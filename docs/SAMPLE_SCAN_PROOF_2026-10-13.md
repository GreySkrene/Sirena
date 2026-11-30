# Read-only sample-scan proof — 2026-10-13

Scope: two capped, read-only samples of a configured Suno library. No other media root and no full scan was used.

## Result

Both scans used the same fixed limit and seed. They completed successfully and selected identical manifests.

| Check | Result |
|---|---|
| Deterministic selection | Identical manifests across both scans |
| Folder stratification | Multiple top-level source playlists represented |
| Identity coverage | UUID-bearing and UUID-less WAV files represented |
| Source-media mutation | No size or modification-time mismatches |
| Scanner anomalies | None |
| Repeated-scan idempotence | No duplicate assets or generations |

Byte-range playback checks returned HTTP 206 with the requested byte count for a UUID-bearing generation, a UUID-less generation, and a Type-seeded generation.

## Evidence

- Project-local reports under `data/reports/`
- Project-local SQLite catalog under `data/`

The ignored local reports contain each selected relative path and its before/after size and modification timestamp. Every sampled entry recorded `unchanged: true` and `outcome: indexed`.

## Gate

This establishes the capped sample proof. It does not authorize or imply a full-library scan. Full indexing remains a separate reviewed action.
