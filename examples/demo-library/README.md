# Sirena demo library

This compact demo library contains five full-song, stereo 48 kHz, 16-bit PCM
WAV files for showcasing Sirena. Configure `examples/demo-library` as a library
root and scan it; Sirena imports the `Test - Examples` folder as a source
playlist.

The personal ratings in `manifest.json` are illustrative. Sirena currently
does not seed personal ratings from folder names or this manifest, so apply the
5-star and 4-star ratings manually after import. The three unrated examples
should be left without a personal rating.

The repository copies were made without modifying the source-library audio.
Their embedded metadata contains only Suno creation details and public song
UUIDs; the manifest supplies the public titles, artist (`GreySkrene`), and Suno
links without including local source paths or private identifiers.

Copyright GreySkrene. The WAV recordings and `manifest.json` are licensed
under [CC BY-NC 4.0](LICENSE.md): you may share and adapt them for
noncommercial purposes with attribution to GreySkrene, a link to the license,
and an indication of changes. This license applies only to this demo material,
not to Sirena's source code or to music that users import themselves.
