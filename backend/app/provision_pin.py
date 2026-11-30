"""Interactive local helper for provisioning the opt-in Sirena LAN PIN."""

from __future__ import annotations

import getpass
import re

from .config import PROJECT_DIR
from .lan_security import hash_pin, validate_pin


_PIN_LINE = re.compile(r"^\s*(?:SIRENA|AMADEUS)_LAN_PIN_HASH\s*=", re.IGNORECASE)


def _write_pin_hash(encoded_hash: str) -> None:
    env_path = PROJECT_DIR / ".env"
    existing = env_path.read_text(encoding="utf-8") if env_path.exists() else ""
    lines = existing.splitlines()
    replacement = f"SIRENA_LAN_PIN_HASH={encoded_hash}"
    updated = False
    output: list[str] = []
    for line in lines:
        if _PIN_LINE.match(line):
            if not updated:
                output.append(replacement)
                updated = True
        else:
            output.append(line)
    if not updated:
        output.append(replacement)
    env_path.write_text("\n".join(output) + "\n", encoding="utf-8")


def main() -> int:
    first = getpass.getpass("New Sirena LAN PIN (4-64 digits): ")
    second = getpass.getpass("Confirm Sirena LAN PIN: ")
    if first != second:
        print("PINs did not match; nothing was changed.")
        return 1
    try:
        validate_pin(first)
    except ValueError as error:
        print(f"Invalid PIN: {error}. Nothing was changed.")
        return 1
    _write_pin_hash(hash_pin(first))
    print("LAN PIN verifier stored in the project .env. Start with .\\Start-Sirena.cmd -Lan when you choose to enable LAN access.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
