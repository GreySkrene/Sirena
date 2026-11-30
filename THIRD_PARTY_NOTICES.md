# Third-party notices

Sirena's own source code is licensed under the PolyForm Noncommercial License
1.0.0 in [LICENSE](LICENSE). Dependencies and bundled components remain under
their own terms.

## imageio-ffmpeg

Sirena pins `imageio-ffmpeg` 0.8.2 in
[`backend/requirements.lock`](backend/requirements.lock). The Python wrapper
is distributed under the BSD 2-Clause License. Its source, license, and
release information are available from the
[imageio-ffmpeg project](https://github.com/imageio/imageio-ffmpeg).

## FFmpeg executable supplied by imageio-ffmpeg

The `imageio-ffmpeg` Windows wheel used by Sirena includes a separately built
FFmpeg executable. The pinned wheel's `ffmpeg -L` identifies it as
`9.0.2-essentials_build-www.gyan.dev`, built with `--enable-gpl` and
`--enable-version3`; it is therefore GPL version 3 or later. The binary's
builder identifies itself as [Gyan Dev](https://www.gyan.dev/ffmpeg/builds/).
Sirena invokes that executable as a separate subprocess only when it needs to
prepare a temporary MP3 delivery copy for Telegram; Sirena does not link
FFmpeg into its Python process.

This architectural separation does not remove obligations that apply when the
FFmpeg executable is redistributed. Anyone distributing Sirena together with
that executable must preserve applicable GPL notices, provide the
corresponding source (or a valid written offer) for the exact FFmpeg build as
required by GPLv3-or-later, and satisfy the licenses of its bundled libraries.
Use the wheel publisher's
[release information](https://github.com/imageio/imageio-ffmpeg/releases) and
the binary builder's published build/source information to identify the exact
binary and corresponding source for a particular distribution.

Users may instead configure an administrator-provided FFmpeg binary with
`SIRENA_TELEGRAM_AUDIO_FFMPEG_PATH`; that binary remains subject to its own
license and notices.
