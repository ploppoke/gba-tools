"""Apply explicit byte, little-endian word and fill patches to a ROM copy."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .image import ROM_BASE, ROM_LIMIT

HEADER_SIZE = 0xC0
HEADER_COMPLEMENT = 0xBD


@dataclass(frozen=True, slots=True)
class Patch:
    offset: int
    data: bytes
    repeat: int = 1

    @classmethod
    def word(cls, offset: int, value: int) -> Patch:
        if not 0 <= value <= 0xFFFFFFFF:
            raise ValueError("word must fit in 32 unsigned bits")
        return cls(offset, value.to_bytes(4, "little"))

    @classmethod
    def fill(cls, start: int, end: int, value: int) -> Patch:
        if not 0 <= value <= 0xFF:
            raise ValueError("fill value must fit in one byte")
        return cls(start, bytes((value,)), end - start)

    @property
    def length(self) -> int:
        return len(self.data) * self.repeat


def rom_offset(value: int) -> int:
    return value - ROM_BASE if ROM_BASE <= value < ROM_LIMIT else value


def header_complement(rom: bytes | bytearray) -> int:
    if len(rom) < HEADER_SIZE:
        raise ValueError("ROM is too short to contain a GBA header")
    return (-sum(rom[0xA0:HEADER_COMPLEMENT]) - 0x19) & 0xFF


def apply_patches(rom: bytes, patches: Iterable[Patch]) -> tuple[bytearray, bool]:
    if rom.startswith(b"\x7fELF"):
        raise ValueError("gba-patch takes a raw ROM, not an ELF")
    patches = tuple(patches)
    if not patches:
        raise ValueError("at least one patch is required")
    touches_header = False
    for patch in patches:
        if not patch.data or patch.repeat <= 0:
            raise ValueError("empty or reversed patch range")
        if not 0 <= patch.offset or patch.offset + patch.length > len(rom):
            raise ValueError(f"patch at file offset {patch.offset:#x} ({patch.length} bytes) is outside the ROM")
        touches_header |= patch.offset < HEADER_SIZE
    if touches_header and len(rom) < HEADER_SIZE:
        raise ValueError("ROM is too short to contain a GBA header")
    result = bytearray(rom)
    for patch in patches:
        result[patch.offset:patch.offset + patch.length] = (
            patch.data if patch.repeat == 1 else patch.data * patch.repeat
        )
    if touches_header:
        result[HEADER_COMPLEMENT] = header_complement(result)
    return result, touches_header


def patch_file(source: Path, destination: Path, patches: Iterable[Patch], *,
               dry_run: bool = False) -> tuple[int, int | None]:
    if source.resolve() == destination.resolve() or (destination.exists() and source.samefile(destination)):
        raise ValueError("the output must not be the input ROM")
    result, header_fixed = apply_patches(source.read_bytes(), patches)
    if not dry_run:
        with destination.open("xb") as out:
            out.write(result)
    return len(result), result[HEADER_COMPLEMENT] if header_fixed else None
