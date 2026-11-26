"""Read GBA ROMs and file-backed sections of ELF32 little-endian ARM images."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path
import struct
from typing import Iterator

ROM_BASE = 0x08000000
ROM_LIMIT = 0x0A000000
SHF_ALLOC, SHF_EXEC, SHF_MERGE, SHF_STRINGS = 2, 4, 16, 32
_SECTION = struct.Struct("<10I")
_PROGRAM = struct.Struct("<8I")
_SYMBOL = struct.Struct("<3IBBH")
_WORD = struct.Struct("<I")


@dataclass(frozen=True, slots=True)
class Section:
    index: int
    name: str
    type: int
    flags: int
    address: int
    offset: int
    size: int
    link: int
    info: int
    alignment: int
    entry_size: int

    @property
    def backed(self) -> bool:
        return self.type not in (0, 8) and self.size > 0  # SHT_NULL / SHT_NOBITS


@dataclass(frozen=True, slots=True)
class Symbol:
    name: str
    value: int
    size: int
    binding: int
    type: int
    visibility: int
    section: int

    @property
    def start(self) -> int:
        return self.value & ~1 if self.type == 2 else self.value  # Thumb bit


@dataclass(frozen=True, slots=True)
class Region:
    offset: int
    end: int
    address: int | None
    section: Section | None = None

    def at(self, offset: int) -> int | None:
        return self.address + offset - self.offset if self.address is not None else None


def _c_string(data: bytes, offset: int) -> str:
    if not 0 <= offset < len(data):
        raise ValueError("ELF string-table offset outside table")
    end = data.find(b"\0", offset)
    if end < 0:
        raise ValueError("unterminated ELF string-table entry")
    return data[offset:end].decode("utf-8", errors="replace")


def _fit(data: bytes, offset: int, count: int, stride: int, width: int) -> None:
    if count and (stride < width or offset + (count - 1) * stride + width > len(data)):
        raise ValueError("truncated or invalid ELF table")


class Image:
    def __init__(self, data: bytes):
        self.data = data
        self.is_elf = data.startswith(b"\x7fELF")
        self.sections: tuple[Section, ...] = ()
        self._loads: list[tuple[int, int, int]] = []
        self._symbols: tuple[Symbol, ...] | None = None
        self._objects: dict[int, tuple[list[int], list[Symbol], list[int]]] = {}
        self._mappings: dict[int, list[tuple[int, str]]] = {}
        self._indexed = False
        if self.is_elf:
            self._parse_elf()
            self.regions = tuple(sorted((Region(s.offset, s.offset + s.size,
                                               self._rom_address(s), s)
                                         for s in self.sections if s.backed), key=lambda r: r.offset))
        else:
            self.regions = (Region(0, len(data), ROM_BASE),)
        self._offsets = [r.offset for r in self.regions]
        self.rom_regions = tuple(r for r in self.regions if r.address is not None)
        self._by_address = tuple(sorted(self.rom_regions, key=lambda r: r.address or 0))
        self._addresses = [r.address for r in self._by_address]

    @classmethod
    def read(cls, path: Path) -> Image:
        return cls(path.read_bytes())

    def _parse_elf(self) -> None:
        data = self.data
        if len(data) < 52 or data[4:7] != b"\x01\x01\x01":
            raise ValueError("expected ELF32 little-endian version 1")
        (_, machine, version, _, poff, soff, _, ehsize, psize, pnum,
         ssize, snum, names_idx) = struct.unpack_from("<HHIIIIIHHHHHH", data, 16)
        if machine != 40 or version != 1 or ehsize < 52:
            raise ValueError("expected an ARM ELF header")
        if soff:
            _fit(data, soff, 1, ssize, _SECTION.size)
            null = _SECTION.unpack_from(data, soff)
            snum = snum or null[5]
            names_idx = null[6] if names_idx == 0xFFFF else names_idx
            pnum = null[7] if pnum == 0xFFFF else pnum
        if snum and not soff or pnum and not poff:
            raise ValueError("ELF table has no file offset")
        _fit(data, soff, snum, ssize, _SECTION.size)
        _fit(data, poff, pnum, psize, _PROGRAM.size)
        raw = [_SECTION.unpack_from(data, soff + i * ssize) for i in range(snum)]
        if snum and not 0 <= names_idx < snum:
            raise ValueError("invalid ELF section-name index")
        names = b""
        if names_idx:
            _, kind, _, _, off, count, *_ = raw[names_idx]
            if kind != 3 or off + count > len(data):
                raise ValueError("invalid ELF section-name table")
            names = data[off:off + count]
        parsed = []
        for index, (name, *fields) in enumerate(raw):
            section = Section(index, _c_string(names, name) if names else "", *fields)
            if section.backed and section.offset + section.size > len(data):
                raise ValueError(f"ELF section outside file: {section.name or index}")
            parsed.append(section)
        self.sections = tuple(parsed)
        for index in range(pnum):
            kind, off, _, physical, file_size, _, _, _ = _PROGRAM.unpack_from(data, poff + psize * index)
            if kind == 1 and file_size:
                if off + file_size > len(data):
                    raise ValueError("ELF load segment outside file")
                self._loads.append((off, off + file_size, physical))

    def _rom_address(self, section: Section) -> int | None:
        if not section.flags & SHF_ALLOC:
            return None
        if ROM_BASE <= section.address and section.address + section.size <= ROM_LIMIT:
            return section.address
        for start, end, physical in self._loads:
            if start <= section.offset and section.offset + section.size <= end:
                address = physical + section.offset - start
                if ROM_BASE <= address and address + section.size <= ROM_LIMIT:
                    return address
        return None

    def symbols(self) -> tuple[Symbol, ...]:
        if self._symbols is not None:
            return self._symbols
        entries = []
        for table in self.sections:
            if table.type not in (2, 11):  # SHT_SYMTAB / SHT_DYNSYM
                continue
            if not (0 < table.link < len(self.sections)) or self.sections[table.link].type != 3:
                raise ValueError("invalid ELF symbol string table")
            strings = self.sections[table.link]
            names = self.data[strings.offset:strings.offset + strings.size]
            if table.entry_size < _SYMBOL.size or table.size % table.entry_size:
                raise ValueError("invalid ELF symbol entry size")
            extended = next((s for s in self.sections if s.type == 18 and s.link == table.index), None)
            for index, off in enumerate(range(table.offset, table.offset + table.size, table.entry_size)):
                name, value, size, info, other, section = _SYMBOL.unpack_from(self.data, off)
                if section == 0xFFFF:
                    if extended is None or (index + 1) * _WORD.size > extended.size:
                        raise ValueError("missing extended ELF symbol section index")
                    section = _WORD.unpack_from(self.data, extended.offset + index * _WORD.size)[0]
                entries.append(Symbol(_c_string(names, name) if name else "", value, size,
                                      info >> 4, info & 15, other & 3, section))
        self._symbols = tuple(entries)
        return self._symbols

    def _index_symbols(self) -> None:
        if self._indexed:
            return
        objects: dict[int, list[Symbol]] = {}
        rom_sections = {r.section.index for r in self.rom_regions if r.section is not None}
        for sym in self.symbols():
            if not sym.name or sym.section not in rom_sections:
                continue
            name = sym.name
            if name[:2] in ("$a", "$t", "$d") and (len(name) == 2 or name[2] == "."):
                self._mappings.setdefault(sym.section, []).append((sym.start, name[1]))
            elif sym.type in (0, 1, 2) and not name.startswith("$"):
                objects.setdefault(sym.section, []).append(sym)
        for section, syms in objects.items():
            syms.sort(key=lambda s: (s.start, bool(s.size), s.binding, s.name))
            high = self.sections[section].address
            ends = []
            for sym in syms:
                high = max(high, sym.start + max(1, sym.size))
                ends.append(high)
            self._objects[section] = ([s.start for s in syms], syms, ends)
        for mappings in self._mappings.values():
            mappings.sort()
        self._indexed = True

    def containing_symbol(self, region: Region, offset: int) -> Symbol | None:
        if not region.section:
            return None
        self._index_symbols()
        items = self._objects.get(region.section.index)
        if items is None:
            return None
        starts, syms, ends = items
        address = region.section.address + offset - region.offset
        index = bisect_right(starts, address) - 1
        while index >= 0 and ends[index] > address:
            if address < starts[index] + max(1, syms[index].size):
                return syms[index]
            index -= 1
        return None

    def region_at_offset(self, offset: int) -> Region | None:
        index = bisect_right(self._offsets, offset) - 1
        if index >= 0 and offset < self.regions[index].end:
            return self.regions[index]
        return None

    def region_at_address(self, address: int) -> Region | None:
        index = bisect_right(self._addresses, address) - 1
        if index >= 0:
            region = self._by_address[index]
            if address - self._addresses[index] < region.end - region.offset:
                return region
        return None

    def resolve(self, value: int, *, address: bool = False) -> int:
        if address:
            region = self.region_at_address(value)
            if region is None:
                raise ValueError(f"ROM address 0x{value:08X} is not backed by the input")
            return region.offset + value - region.address
        if not 0 <= value < len(self.data):
            raise ValueError(f"file offset 0x{value:X} is outside the input")
        return value

    def context(self, offset: int) -> dict[str, int | str | None]:
        region = self.region_at_offset(offset)
        symbol = self.containing_symbol(region, offset) if region else None
        return {"offset": offset, "address": region.at(offset) if region else None,
                "section": region.section.name if region and region.section else None,
                "symbol": symbol.name if symbol else None}

    def data_regions(self, *, literal_pools: bool = False, code: bool = False) -> Iterator[Region]:
        for region in self.rom_regions:
            section = region.section
            if code or section is None or not section.flags & SHF_EXEC:
                yield region
            elif literal_pools:
                self._index_symbols()
                mappings = self._mappings.get(section.index, ())
                for index, (value, kind) in enumerate(mappings):
                    if kind != "d":
                        continue
                    start = max(region.offset, region.offset + value - section.address)
                    end = (region.offset + mappings[index + 1][0] - section.address
                           if index + 1 < len(mappings) else region.end)
                    end = min(end, region.end)
                    if start < end:
                        yield Region(start, end, region.at(start), section)


def aligned_words(data: bytes, regions: Iterator[Region]) -> Iterator[tuple[int, int]]:
    view = memoryview(data)
    for region in regions:
        start = region.offset + (-(region.address if region.address is not None else region.offset) % 4)
        end = start + (region.end - start) // 4 * 4
        if end <= start:
            continue
        for index, (word,) in enumerate(_WORD.iter_unpack(view[start:end])):
            yield start + index * 4, word
