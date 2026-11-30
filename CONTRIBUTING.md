# Contributing to Sirena

Sirena welcomes noncommercial contributions that improve the local music
browser, player, catalog, and companion workflows.

Before opening a pull request:

- Keep configured media roots read-only. Do not add, rename, retag, move, or
  delete a user's source audio.
- Do not commit `.env` files, API tokens, pairing codes, private catalog
  exports, Telegram downloads, or non-public music.
- Keep personal 1–5 ratings distinct from Type 0–5 classifications.
- Run `./Test-Sirena.cmd` from PowerShell and describe the verification in the
  pull request.
- Add focused tests for behavior changes, especially catalog identity,
  streaming ranges, playlist membership, and source-media non-mutation.

By contributing, you agree that your contribution is made under the
[PolyForm Noncommercial License 1.0.0](LICENSE) and retain the required
copyright notices. Contributions must not include material that you lack the
right to share.
