"""The name the app makes up for a guest, "Adjective Animal" (SERVICE_LOG.md §4.1)."""
from __future__ import annotations

import secrets

_ADJECTIVES = (
    "Kind", "Brave", "Sunny", "Gentle", "Bright", "Bold",
    "Calm", "Merry", "Swift", "Wise", "Warm", "Noble",
)
_ANIMALS = (
    "Otter", "Fox", "Heron", "Panda", "Robin", "Koala",
    "Wren", "Lynx", "Finch", "Hare", "Deer", "Crane",
)


def new_handle() -> str:
    """Picked with secrets.choice. Non-unique by design: a rare collision is fine."""
    return f"{secrets.choice(_ADJECTIVES)} {secrets.choice(_ANIMALS)}"


def made_up(name: str) -> bool:
    """Whether a name has the made-up shape, whoever holds it and however they came by it."""
    adjective, _, animal = name.partition(" ")
    return adjective in _ADJECTIVES and animal in _ANIMALS
