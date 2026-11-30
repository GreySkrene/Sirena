# YuE2 and AMD/local-AI investigation — 2026-11-28

Status: active evidence log. No YuE2 model, runtime, or driver has been
installed. The separate GPT-OSS catalog-intent experiment is in progress.

## What YuE2 is

YuE2 is a 2026 open-weights music model from M-A-P and collaborators. Unlike a
single opaque text-to-waveform pass, it can first write an editable ABC melody
and chord plan, expand that plan into semantic tokens and acoustic latents, and
decode 48 kHz stereo audio. Its staged interface supports new songs, score reuse,
zero-shot covers after transcription, and score-based editing.

The distinction matters to Sirena: YuE2 is a creation tool, not the local model
needed to interpret requests such as “give me a five-star upbeat song.” Catalog
requests need a small text model constrained to Sirena's read-only query API.
Similarity based on how tracks actually sound needs a separate audio-embedding
index. YuE2 belongs in a standalone experimental generator workflow so its large
dependencies and model files do not destabilize the player/catalog.

## License and maturity

- The official repository's code, documentation, and agent skill are Apache 2.0.
- The model weights are CC BY-NC 4.0 plus an additional creator permission. The
  project says personal users and musicians may monetize generated outputs, while
  companies must discuss a commercial model license. Those model terms, rather
  than the repository badge alone, govern use of the weights.
- The official default remains Linux, Python 3.12, an NVIDIA BF16 GPU with 24 GB
  VRAM, and unquantized inference. AMD, Windows, low-memory, Apple, and Intel paths
  are explicitly experimental.
- The first-party hardware document says native Windows AMD acceptance is still
  pending. Its documented ROCm installation recipe is AMD on Linux.

Primary sources:

- https://github.com/multimodal-art-projection/YuE
- https://github.com/multimodal-art-projection/YuE/blob/main/docs/hardware.md
- https://arxiv.org/abs/2609.33757

## This PC — verified inventory

- Discrete GPU: AMD Radeon RX 7800 XT (`gfx1101`), 15.98 GB reported VRAM.
- Integrated GPU: AMD Radeon Graphics (`gfx1036`), shared memory reported as
  23.99 GB; this is not equivalent to dedicated VRAM.
- AMD ROCm/HIP 6.1 is installed and `hipInfo.exe` detects both devices.
- Vulkan 1.4 is installed. The discrete 7800 XT is enumerated first by the AMD
  proprietary Vulkan driver, followed by the integrated GPU.
- An AMD-bundled Ollama 0.32.15 executable is present and its local service is
  reachable. Its model inventory was empty before the approved GPT-OSS 20B
  download began.
- No `llama-cli`, `rocminfo`, NVIDIA runtime, or command-line FFmpeg is currently
  discoverable on `PATH`.

## Feasibility judgment

### YuE2 generation

Native first-party PyTorch on Windows AMD is not the responsible first trial:
the upstream project has not accepted that path, while its documented ROCm wheel
recipe targets Linux. The 16 GB 7800 XT is also below the official 24 GB baseline.

The most credible first experiment is the community YuE2 Studio/yue2.cpp Vulkan
path. That project provides a native Windows Vulkan runtime and quantized model
sets. It reports approximately real-time generation (3–4 minutes for a 3-minute
song) for 16 GB AMD cards, but labels AMD/Vulkan experimental and says NVIDIA is
the main tested path. That is promising evidence, not a result for this PC.

The current studio documentation makes the download decision tractable: a 16 GB
card qualifies for its 9.9 GB full-native set, while the Q8 “Quality” set is
5.1 GB and is described as near-lossless. The latter is the better first test: it
leaves substantially more VRAM headroom and can generate without the optional
SheetSage2 cover-transcription path. The runtime ships app-local Vulkan/C++
components, pins model revisions, verifies size and SHA-256, resumes interrupted
downloads, and keeps its library/models beside a portable executable. Those are
good isolation and reproducibility properties, though still community claims to
verify on this exact RX 7800 XT.

Source: https://github.com/timoncool/YuE2-Studio

### Local request interpretation and recommendations

The installed 7800 XT is more than sufficient for a small quantized instruction
model through Ollama or llama.cpp/Vulkan. Ollama's current official Windows GPU
matrix explicitly lists the RX 7800 XT for AMD acceleration, and its Vulkan path
is enabled by default when that backend is installed. That workload is far lighter
than YuE2. It should remain optional because deterministic parsing already handles
high-value requests such as rating floors, Types, known tags, collections, and
surprise.

Primary source: https://github.com/ollama/ollama/blob/main/docs/gpu.mdx

The safe architecture is:

1. Telegram sends approved-chat text to Sirena.
2. A deterministic command/parser handles known requests.
3. Only ambiguous requests reach a local model with a schema of allowed filters.
4. Sirena validates the returned filter object and runs the existing read-only
   companion/Explore query itself.
5. The model never sees filesystem paths, database credentials, direct SQL,
   Telegram secrets, or mutation tools.

## Ranked experiments

1. Verify the AMD Ollama installation and run one small quantized model against a
   fixed suite of catalog-intent prompts. Acceptance: valid schema, no invented
   filters, useful clarification for ambiguous prompts, and measured latency.
2. Add deterministic Telegram recommendations first and compare them with the
   model-assisted parser. Keep the model only if it materially improves recall.
3. Trial YuE2 Studio as an isolated portable install with its Vulkan runtime and
   the 5.1 GB Q8 Quality set. Generate a short instrumental first;
   record download size, peak VRAM/RAM, wall time, crashes, and audio quality.
4. Only after that succeeds, test a complete 2–3 minute song and compare one seed
   against the official pipeline or a hosted example. Do not integrate generation
   into Sirena until repeatability, licensing, storage, and failure isolation pass.
5. Evaluate an audio-embedding model separately on a small copied/derived sample
   set if semantic “sounds like” recommendations become a priority.

## Current conclusion

This machine is a credible YuE2 experiment target through quantized Vulkan, but
not yet a verified one. Local language-model search is much easier and likely to
work well on the 7800 XT; it should follow deterministic catalog commands and
remain a constrained intent adapter. YuE2 should remain a separate laboratory
workflow rather than part of the core Sirena server.

## Local portable-runtime verification — 2026-11-29

The current upstream release API identified YuE2 Studio `v5.0.0` and its
549,742,478-byte Windows x64 portable archive. The archive and published
`SHA256SUMS.txt` were downloaded into Sirena's ignored
`cache/experiments/yue2-studio` directory. The computed SHA-256 matched the
published value exactly:

`054b521bff77b2dc3b54afcf933b4724303f323bcd0bcbd7267cd7af52b727fe`

The extracted app is portable and contains an app-local `yue2.cpp` runtime at
commit `892b9b0` (2026-11-20). Its command-line help ran successfully. A deliberate
missing-model launch with `--device Vulkan0` proved that this exact binary can
load both `ggml-vulkan.dll` and the CPU fallback DLL on this Windows machine;
it then stopped at the expected missing GGUF error. No installer, driver, PATH,
registry, or source-media change was made.

This closes the runtime/backend question but not the model-quality question. A
real generation still needs the pinned Q8 backbone (3.55 GB), F32 VAE (506 MB),
and optionally the 134 MB decoder companion. SheetSage2 and MERT are not needed
for text-to-song generation; they account for most of the difference between
the generation-only download and the documented 5.1 GB Quality set. The next
acceptance step remains one short instrumental while recording wall time, VRAM,
silence/NaN failures, and output quality. The published executable itself is not
Authenticode-signed, so the matching release checksum and source pin are the
current provenance evidence.

## Portable model catalog and integration boundary - 2026-11-29

### Verified local state

The project-local portable Studio was started headlessly only to query its
loopback MCP endpoint, then queried with read-only `studio_status`,
`models_catalog`, and `models_status` calls. It reported Studio `5.0.0`,
portable mode, an app-local model root of
`cache/experiments/yue2-studio/portable/data/models/yue2-cpp`, and no installed
components. It also reported the RX 7800 XT (15.984375 GB VRAM), Vulkan present,
and `quality-q8` as the recommended profile. This verifies catalog detection and
the local runtime's model contract; it does **not** verify a render on this GPU.

Literal read-only commands and material results:

```powershell
& .\cache\experiments\yue2-studio\portable\resources\yue2-cpp\yue-server.exe --help
# Usage: yue-server.exe --model <gguf> --vae <gguf> [options]
# --device Vulkan0 is accepted; --companion <file> is optional.

curl.exe --fail --silent --show-error --location --max-time 20 --head `
  https://timoncool.github.io/YuE2-Studio/component-channel/timestamp.json
# HTTP/1.1 200 OK; content-length: 469

curl.exe --fail --silent --show-error --location --max-time 20 `
  https://timoncool.github.io/YuE2-Studio/component-channel/5.snapshot.json
# signed snapshot version 5; targets.json SHA-256
# 97554f13e269de17001a0d14763e9d357682b5af0a715c0ce8bf68c204f81225
```

The unversioned `snapshot.json` and direct `music-engine-catalog.json` returned
HTTP 404. That is consistent with the portable application's TUF-style metadata
configuration, which has `consistent_snapshot: true`; it is not evidence that a
model host is unavailable. The Studio's own signed-catalog path is therefore the
preferred provisioner rather than a new Sirena downloader.

`models_catalog` returned the following immutable pins for the smallest
text-to-song experiment. These are exact values observed from the installed
Studio, not inferred from filename strings:

| Role | File | Bytes | SHA-256 | Source pin |
| --- | --- | ---: | --- | --- |
| Required Q8 backbone | `YuE2-3B-Q8_0.gguf` | 3,810,232,064 | `41121ce97786d7795a325bcf123ca196956c03bb252c9e75384cfc1f2fc19e6b` | `Serveurperso/YuE2-GGUF@e630f2b8f6aedf8254c3186438633c1b5eeaf80a` |
| Required VAE | `YuE2-Vae-F32.gguf` | 530,497,344 | `93e49dfb1970e89ad64cacb17cf13b5d05f6bb30ef7ed3adae3050bcb728638a` | same |
| Optional companion | `nar_lora_joint_v9.safetensors` | 140,560,592 | `585f303da1d5252d228d1e8ac6d4c4d11d970df9297406935cc8bdafa49cfa7e` | `Mothersuperior/yue2-mothersuperior-realaudio-tokenizer-v4@e2e63d859f3af879baf1b4d4e9f22d1eeda6fde5` |

The two required files total 4,340,729,408 bytes (about 4.04 GiB). The Studio's
recommended `quality-q8` profile is 5,489,203,568 bytes (about 5.11 GiB), because
it also includes `SheetSage2-Q8_0.gguf` and `MERT-v2-FullSong-Q8_0.gguf` for cover
transcription. Neither is required for the proposed first **new instrumental**
render. `models_status` reported `download_pending: 5489203568` and every catalog
component `installed: false`.

### Current upstream evidence and confidence

Verified upstream documentation currently calls AMD/Intel Vulkan experimental,
but reports owner-made songs on an RX 7900 XT under Windows and RX 7900 XTX under
Ubuntu. It lists 4-10 GB disk for one set and estimates 3-4 minutes for a
three-minute song on AMD with 16 GB or more. The same document names NVIDIA as
the main tested path. The official YuE hardware guidance continues to mark native
Windows AMD acceptance as pending. None of those reports names an RX 7800 XT.

**Conclusion:** Vulkan loading and the catalog are proven locally; successful,
audibly useful generation on this GPU remains a hypothesis. The first confirming
test is one short instrumental, not a cover or a library import. A silent/NaN
result, driver reset, allocation failure, or unusable audio refutes practical
readiness for now.

Sources: [Studio README](https://github.com/timoncool/YuE2-Studio#readme),
[Studio MCP skill](https://raw.githubusercontent.com/timoncool/YuE2-Studio/main/docs/mcp-skill.md),
and [official YuE hardware guidance](https://github.com/multimodal-art-projection/YuE/blob/main/docs/hardware.md).

### Safe project-local provision/resume strategy

Do not add a second downloader to Sirena. The portable Studio already exposes
`models_catalog`, `models_download`, `models_cancel_download`, and `models_status`
over its loopback MCP endpoint (`http://127.0.0.1:8791/mcp`). Its catalog supplies
pinned URLs, byte counts, hashes, and `partial_bytes`; its model manager resumes
partial downloads and verifies hashes before recognizing a file. All files remain
under the ignored portable cache, not a media-library root, registry, driver, or
global Python environment.

The reviewed manual sequence is:

1. Start only the project-local `YuE2-Studio.exe --headless` process.
2. Call `studio_status`, then `models_catalog` and save its observed pins in the
   experiment record.
3. Explicitly call `models_download` for `quality-q8` (or the two-file custom
   generation-only selection if the Studio accepts that component list).
4. On interruption, call `models_status`; resume only through `models_download`.
   Never rename a `.part` file or accept a filename as proof of integrity.
5. Require `models_status.ready == true`, the expected component IDs, and exact
   hashes before any render. Record the selected backend and each artifact's size
   and hash. `models_cancel_download` is the only supported cancellation path.

### Managed provision and AMD smoke result — 2026-11-29

The reviewed sequence was executed through Studio's loopback MCP API, with no
raw model URL or second downloader:

```powershell
# Studio-owned resumable custom selection; Studio added only its required companion.
models_download -ids backbone-q8,vae-f32
# job 01a22973-d53f-76be-8714-d80f09a61c9a
# completed: 4,481,290,000 / 4,481,290,000 bytes; error: null

# Explicit post-install selection for local generation.
models_select -component_ids backbone-q8,vae-f32,companion-v9
```

`models_status` then reported `ready: true`, `engine_ready: true`, and exactly
`backbone-q8`, `vae-f32`, and `companion-v9` installed/selected. It did not
install SheetSage2 or MERT. Independent project-local SHA-256 verification
matched every signed-catalog pin above:

```text
YuE2-3B-Q8_0.gguf              3,810,232,064  41121CE97786D7795A325BCF123CA196956C03BB252C9E75384CFC1F2FC19E6B
YuE2-Vae-F32.gguf                530,497,344  93E49DFB1970E89AD64CACB17CF13B5D05F6BB30EF7ED3ADAE3050BCB728638A
nar_lora_joint_v9.safetensors    140,560,592  585F303DA1D5252D228D1E8AC6D4C4D11D970DF9297406935CC8BDAFA49CFA7E
```

The smallest accepted local request was a new 1-second instrumental, not a
cover or a source-media operation:

```text
job:       01128eea5a073e57
request:   local YuE2; empty lyrics; seed/lm_seed 1337; 1.0-second cap
result:    completed; 0.998-second FLAC; 483,522 bytes
artifact:  portable/data/media/01a2297b-7143-7799-ac07-f2c74d6fbea8.flac
SHA-256:   5457EDA746444F6AB232EE42E0E211282BFA9E164435E002B518E9DD08297184
timing:    17.643 seconds from Studio submission to completion
```

Studio identified `AMD Radeon RX 7800 XT`, 15.984375 GB VRAM, and Vulkan before
the run; the local engine process was `yue-server.exe`. Its `studio_system`
telemetry did not expose a per-GPU/VRAM-usage figure on this AMD path (`gpus` was
empty), so there is no defensible peak-VRAM measurement from this run. The
process reached 216 MB reported process memory and 47.1% CPU during the short
job, then completed successfully. This proves the minimum signed set can render
on this particular Windows RX 7800 XT setup. It does not establish practical
quality, stability, or three-minute performance; those remain separate,
time-bounded experiments.

An independent FFmpeg decode check confirmed the artifact is 48 kHz stereo
FLAC at 24-bit sample depth with a one-second duration. `volumedetect` measured
`mean_volume: -29.0 dB` and `max_volume: -14.1 dB`, so the render is not a
silent-file success. This objective check still does not substitute for a human
quality judgment on a longer musical sample.

No audio-library root, driver, registry, PATH, global environment, or system
setting was changed. The generated FLAC and all models remain beneath the
project-local ignored portable cache.

### Thinnest Sirena adapter contract

Keep generation outside the Sirena API and catalog for the first experiment.
The smallest useful boundary is a separately invoked, project-local
`tools/sirena-yue2` command that speaks only Studio's loopback MCP protocol:

| Command | Allowed effect | Required response |
| --- | --- | --- |
| `status` | Read Studio/model state | Studio version, portable root, backend, GPU, selected profile, readiness, pins |
| `provision --profile quality-q8` | Explicit model download only | Job/progress, bytes, pinned file hashes, cancellation state |
| `generate --request <json>` | One new, text-only instrumental/song job | Studio job ID, model/profile pin, seed, backend, timing, output artifact path and checksum |
| `wait --job <id>` / `cancel --job <id>` | Observe or cancel that job | State, error, output metadata; never a media-library path |

The JSON request should accept `title`, `style`, `lyrics` (empty for
instrumental), optional `seed`, and a conservative `duration_seconds`. It must
reject source-audio paths, cover/transcription fields, database URLs, and all
catalog mutation fields. The output is a new, derived artifact under a
project-owned experiment directory with a provenance manifest; importing it into
Sirena's logical catalog is a later, separately reviewed action. This keeps the
existing library roots read-only and lets the generation worker be removed
without altering the player or catalog schema.
