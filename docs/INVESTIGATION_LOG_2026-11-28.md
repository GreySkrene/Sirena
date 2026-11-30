# Sirena investigation log — 2026-11-28

This is the working evidence log for the three-hour investigation requested on
2026-11-28. It distinguishes verified observations from proposals so later
implementation decisions can be reviewed without relying on chat history.

## Scope

1. Improve Telegram into a message-first companion for Daily 10 listening,
   grading, search, playback, and deterministic recommendations.
2. Make starting Sirena substantially easier and more reliable on Windows.
3. Assess YuE2 and AMD-GPU feasibility, including local AI as a constrained
   natural-language layer over Sirena's classified catalog.

## Telegram — verified observations

- The configured bot token is accepted by Telegram, outbound long polling works,
  the private chat is paired and approved, and ten Daily 10 cards were delivered
  on 2026-11-28.
- Those cards contain text and inline grading controls only. The transport calls
  Telegram `sendMessage`; no `sendAudio` or media-upload path exists.
- Only one of today's ten selections has a source listening URL. All ten are
  locally available, so nine cards cannot currently play from Telegram at all.
- Telegram's bot audio player accepts MP3/M4A rather than the source WAV format.
  Telegram currently documents a 50 MB bot-upload limit for `sendAudio`.
- Uploading a derived listening copy puts that copy in a Telegram cloud chat.
  This requires an explicit privacy choice even though the bot is private.
- A system `ffmpeg` is not currently discoverable on this PC. The selected
  project workflow uses the open-source `imageio-ffmpeg` platform wheel, whose
  approximately 60 MB wheel contains an FFmpeg executable and whose upstream
  binary sources are checksum-pinned. It is installed during normal dependency
  repair, not downloaded by the running server; an explicit local executable can
  still override it. FFmpeg licensing/attribution must accompany distribution.
- The read-only catalog contains 5,172 available audio assets, all WAV. Median,
  95th-percentile, and maximum durations are about 3:30, 5:29, and 8:00. At a
  192 kbps MP3 target, even the longest cataloged track is estimated near 11.5 MB,
  comfortably below Telegram's 50 MB limit. Actual encoded size must still be
  checked before every upload.
- The existing callback design is appropriately narrow: approved identity,
  opaque short action IDs, expiry, revision checks, and replay protection.
- Telegram documents the Bot API as free for normal use rather than a paid
  monthly plan. Practical sending limits are rate based: avoid more than roughly
  one message per second in a single chat and roughly 30 bulk messages per second
  without paid broadcast. Sirena's one-card-per-second pacing is intentionally
  conservative for this private companion.
- Telegram bot chats are cloud chats, not Secret Chats. A private bot and local
  allowlist prevent other bot users from accessing Sirena, but any attached
  listening copy is still uploaded to Telegram infrastructure.
- The bot worker runs only with the Sirena server. The current test server is
  bound to `127.0.0.1`, and ordinary API streams require Sirena's auth cookie, so
  a raw LAN stream URL is not presently a dependable Telegram playback fallback.

## Telegram — working design decisions

- Keep conversation and commands as the primary interface. Use buttons only for
  contextual grading, confirmation, and pagination.
- Add deterministic catalog commands before adding an LLM: help/status, Daily 10,
  title search, five-star picks, surprise/explore filters, and collections.
- Build audio delivery as a reviewed subsystem, not an ad-hoc conversion:
  project-local derived cache, original-file non-mutation, bounded concurrency,
  retry-safe upload, Telegram `file_id` reuse, cache cleanup, and tests.
- Require explicit opt-in and disclosure before the first upload. A future signed,
  expiring private-network stream mode can serve users who do not want uploads.
- Treat a local language model as an intent translator into validated read-only
  companion filters. It must not receive database, filesystem, or mutation access.
  Audio-aware similarity would require a separate embedding pipeline; a text LLM
  cannot infer musical sound from titles alone.

## Telegram — remaining experiments

- Exercise a deliberately stale Telegram `file_id` against the live API; unit
  coverage already proves the one-time reupload path.
- Add a bounded cleanup policy for old derived listening copies after ordinary
  use establishes a practical retention window.
- Decide whether a future private-network streaming mode is worth adding for
  users who do not want derived copies stored in Telegram's cloud.

## Telegram — implementation/verification update (2026-11-29)

- The pinned `imageio-ffmpeg` 0.8.2 Windows wheel installed successfully. Its
  bundled executable identifies as FFmpeg 9.0.2 essentials; the running server
  still performs no runtime download.
- A real catalog WAV was converted through the new preparer into a 192 kbps MP3:
  34.464 seconds became 828,332 bytes in 10.59 seconds on this PC. Repeating the
  request reused the deterministic cache. Source byte size and nanosecond mtime
  were unchanged before/after.
- The combined durability/Telegram/audio focused suite passes: 24 tests.
- Automatic delivery is now implemented as an opt-in local schedule. It catches
  up once after the configured time when Sirena starts, stops with the app, and
  relies on durable per-card receipts to avoid duplicates. It remains disabled by
  default until the operator chooses a time and explicitly enables it.
- End-to-end `sendAudio`, Telegram `file_id` persistence/reuse, and per-card
  conversion/upload failure handling are implemented and covered by tests.
- Approved chats now have a deliberately small typed-command discovery slice:
  `/find words` performs a bounded title-only catalog search and `/recommend 5`
  makes a stable daily pick from available songs with that personal rating.
  Both are explicitly text-only results; `/daily` remains the current playable
  attachment path when the local cloud-upload opt-in is enabled. These commands
  read catalog rows only and do not expose paths, source filenames, notes, or
  source media.
- The same safe catalog requests now work as ordinary approved-chat text:
  five-star/Type/Background-to-Stunner picks, title search, collection listing,
  connection status, and a request for today’s ten. A strict deterministic
  parser routes only those read-only intents into existing catalog/Explore or
  Daily 10 paths; similarity, mood, and mutation language receives a clear
  limitation instead. Pending Add-note replies still take precedence over this
  conversational interpretation. No local model is invoked.

## Startup — initial investigation state (superseded below)

The repository already contains `Start-Sirena`, command installer, shortcut
installer, repair, restore, test, and scan scripts. The investigation will map
which are authoritative, reproduce the awkward path, and recommend one obvious
entry point with observable readiness and actionable failures.

## YuE2 and AMD/local AI — interim result

The PC has a 16 GB Radeon RX 7800 XT, working Vulkan, and an installed ROCm/HIP
6.1 runtime that enumerates the card. First-party YuE2 still treats native Windows
AMD as pending and documents Linux ROCm; its unquantized baseline is 24 GB VRAM.
The best first experiment is therefore the isolated, quantized yue2.cpp Vulkan
path, whose community studio reports support for 16 GB AMD cards but labels it
experimental. A full evidence report and staged test plan is recorded in
`docs/yue2_amd_investigation_2026-11-28.md`.

## Change and verification ledger

- A valid pairing request now receives a minimal acknowledgement; unknown chats
  remain silent. Backend pairing tests pass.
- Telegram settings copy now accurately states that cards save ratings and Types,
  discloses derived MP3 upload to the private Telegram cloud chat, and shows
  whether listening-copy delivery is enabled. Its focused frontend tests pass.
- Approved private chats now support `/help`, `/status`, and idempotent `/daily`;
  unknown commands receive a help hint while unpaired or spoofed identities stay
  silent. `/daily` reuses the same durable per-card receipt path, so a retry sends
  only missing cards. The primary agent reviewed the code and independently ran
  the focused Telegram suite: 8 tests passed.
- The startup investigation verified that the underlying launcher is robust, but
  it intentionally ties server lifetime to an open console. The recommended next
  slice is an opt-in current-user logon task using the reviewed launcher, with the
  existing command/shortcut reduced to “Open Sirena.” Full evidence and acceptance
  criteria are in `docs/startup_investigation_2026-11-28.md`.

## Consolidated verification update — 2026-11-29

- Telegram audio delivery is complete and opt-in: derived MP3 upload, durable
  bot-scoped `file_id` reuse, one-time stale-handle reupload, source-evidence
  checks, 50 MB guard, size-scaled timeout, text fallback, and redacted status.
- Audio cards durably record their message kind so callback updates use
  `editMessageCaption`; text cards continue to use `editMessageText`.
- Audio upload and the 09:00 local Daily 10 schedule were enabled in the ignored
  local `.env` after the operator approved testing. The updated server reports
  health revision 2, a running Telegram worker, one approved chat, and a running
  daily scheduler.
- Live phone verification succeeded: all ten cards arrived with playable audio.
  On the first card the user's three callbacks were received and persisted as
  personal rating 3, background-to-stunner B2, and completed. The annotation
  revision advanced twice, as expected because completion is workflow state and
  does not revise the rating/classification annotation.
- Telegram audio metadata now uses each catalog title, performer `GreySkrene`,
  and a sanitized title-based `.mp3` display filename on first upload. Reused
  Telegram `file_id` sends also supply the title and performer. This changes no
  source or cached audio bytes; already-delivered messages are not retroactively
  renamed.
- Primary verification: all 78 backend tests passed; the 25 relevant frontend
  tests passed; a fresh Alembic upgrade/check reported no pending operation.
- The launcher safely falls back to its exact `Start-Process` object when
  `taskkill /T` is denied. Because `Get-NetTCPConnection` also returns `Access
  denied` for this normal user, listener observation now has a read-only, exact
  `netstat` parser that keeps multiple owners ambiguous and never authorizes
  terminating a discovered owner. The repaired launcher passed its regression
  suite and a real `Start-Sirena.ps1 -NoBrowser` launch: revision-2 health was
  served by the listener recorded in the project-owned PID marker.
- GPT-OSS 20B downloaded through the existing AMD Ollama runtime and passed its
  digest check. At a 4,096-token context Ollama reports 12 GB and `100% GPU` on
  the RX 7800 XT. Cold load was 12.662 seconds; warm constrained intent calls
  were normally 1.5–2.0 seconds at 58–69 tokens/second. Three fixed-suite runs
  produced 36/36 schema-valid safe actions and 33/36 exact field matches, with
  the same irrelevant collection-size mismatch in each run.
- YuE2 Studio 5.0.0 portable was downloaded into the ignored experiment cache;
  its 549,742,478-byte archive exactly matched the published SHA-256. The pinned
  `yue2.cpp` binary ran and loaded the app-local Vulkan backend on this machine.
  A real song render remains pending the 3.55 GB Q8 backbone plus VAE download.

## Continuation result — 2026-11-29

- Approved Telegram chats now accept ordinary text as the primary interface,
  while slash commands remain available. Deterministic requests cover title
  search, rating/Type/Background-to-Stunner recommendations, collection listing,
  status, and “send today’s ten.” The Add-note flow retains priority. Mutation,
  mood, artist-similarity, and unsupported semantic requests clarify rather than
  inventing catalog facts. Recommendation/search replies are text-only; the
  existing Daily 10 remains the playable-audio route.
- The strict read-only recommendation boundary is also exposed at
  `POST /api/companion/v1/recommendations/interpret`. It returns only redacted
  catalog fields and deterministic Explore results. GPT-OSS remains an optional
  future parser behind that validator; the running server does not invoke it.
- Fresh GPT-OSS 20B calls for the three key recommendation forms were all exact
  and schema-valid in 1.711–2.027 seconds at roughly 60–62 tokens/second, with
  Ollama reporting the 12 GB model entirely on the RX 7800 XT GPU.
- YuE2 Studio's signed, resumable model manager installed only the Q8 backbone,
  F32 VAE, and required companion (4,481,290,000 bytes). Independent SHA-256
  checks matched all three catalog pins. A local RX 7800 XT/Vulkan 1-second
  instrumental completed in 17.643 seconds and produced a 0.998-second,
  483,522-byte 48 kHz stereo FLAC. FFmpeg measured -29.0 dB mean and -14.1 dB
  peak, proving the smoke artifact was not silent. Longer-run stability and
  human audio quality remain unproven.
- `sirena`, `sirena start`, `sirena status`, and `sirena stop` now route through
  one reviewed manager. Stop acts only on the exact listener validated by the
  project marker, process start time, and sole port ownership; unmanaged or
  foreign listeners are reported and never terminated. This process control
  does not grant or modify Codex sandbox/network authority.
- Final primary verification after review fixes: 83 backend tests and 72
  frontend tests passed; the production frontend build passed; Windows launcher
  safety tests passed; Alembic reported no new upgrade operations; and
  `git diff --check` found no whitespace errors (only expected CRLF notices).
- The live server was restarted with the new code. Health revision 2, Telegram
  long polling, one approved chat, the 09:00 scheduler, and audio uploads all
  report ready with no current Telegram error. A live read-only five-star
  interpretation matched 26 online catalog tracks and returned a redacted
  deterministic recommendation.
