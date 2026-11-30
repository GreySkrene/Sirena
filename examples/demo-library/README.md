# Sirena demo library

This compact demo library contains three full-song, mono 16 kHz, 16-bit PCM
WAV derivatives for showcasing Sirena. Configure `examples/demo-library` as a
library root and scan it; Sirena imports the `Test - Examples` folder as a
source playlist.

The personal ratings in `manifest.json` are illustrative. Sirena currently
does not seed personal ratings from folder names or this manifest, so apply the
5-star and 4-star ratings manually after import. The unrated example should be
left without a personal rating.

The derivatives were created without modifying the source audio. Their
embedded metadata contains only the public title and artist (`GreySkrene`), and
the manifest contains no source-library paths or private identifiers.

Copyright GreySkrene. The WAV recordings and `manifest.json` are licensed
under [CC BY-NC 4.0](LICENSE.md): you may share and adapt them for
noncommercial purposes with attribution to GreySkrene, a link to the license,
and an indication of changes. This license applies only to this demo material,
not to Sirena's source code or to music that users import themselves.
