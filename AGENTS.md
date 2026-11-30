# Sirena Agent Instructions

## Delegation

- The primary high-capability agent owns requirements, architecture, task decomposition, integration review, and final verification.
- Delegate bounded exploration, implementation, tests, and documentation work to `gpt-5.6-terra` or a lower-cost model whenever subagent spawning is available.
- The primary agent must review subagent changes and run or inspect the relevant verification before accepting them.
- If spawning is unavailable, planning and read-only investigation may continue, but report the limitation before undertaking a large implementation task.

## Data safety

- Treat every configured music-library root as a read-only media source by default.
- Do not rename, move, rewrite, retag, consolidate, or delete audio files unless the user explicitly authorizes a separately reviewed cleanup operation.
- Represent organization, names, ratings, tags, duplicate groups, and playlist changes in the application database.
- Preserve original Suno playlist names, URLs, local folder names, and import history even when the application combines or renames collections.
- Never infer that tracks are the same merely because their filenames or displayed titles match.

## Project priorities

1. Deliver a reliable local playlist browser and music player first.
2. Add incremental cataloging, metadata confidence, ratings, and daily organization.
3. Add editable logical collections without changing physical media.
4. Build the Explore wheel as a polished, useful experience rather than a novelty.
5. Keep local-AI recommendations modular and on the back burner until the catalog is well classified.

## Engineering expectations

- Target Windows first and keep the server usable from trusted devices on the private home network.
- Store code, the SQLite catalog, logs, exports, and caches under the project directory; stream audio from configured library roots.
- Prefer idempotent scans, reversible migrations, explicit confidence/source fields, and rebuildable derived data.
- Add tests for catalog identity, range-based audio streaming, playlist membership, metadata updates, and non-mutation of source media.
- Keep ordinary 1–5 personal ratings separate from the user's multi-valued `type 0` through `type 5` classification.
