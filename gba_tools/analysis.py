"""Pointer-table extraction, data references, and normalized comparisons."""

from __future__ import annotations

from dataclasses import dataclass
from heapq import nsmallest
from itertools import chain, groupby, islice
import re
import struct
import unicodedata
from typing import Iterable, Iterator

from .image import ROM_BASE, ROM_LIMIT, Image, aligned_words
from .strings import Scanner, StringHit

_WORD = struct.Struct("<I")
_LAYOUT = re.compile(r"(?<!\\)\\[nlp]")
_READABLE = re.compile(r"[^\W\d_]+(?:[ '\u2019-][^\W\d_]+)+[.!?]?", re.UNICODE)


@dataclass(frozen=True, slots=True)
class TableEntry:
    offset: int
    pointer: int
    target: StringHit


@dataclass(frozen=True, slots=True)
class Table:
    offset: int
    entries: tuple[TableEntry, ...]

    def record(self, image: Image) -> dict:
        context = image.context(self.offset)
        address = context["address"]
        return {**context, "count": len(self.entries), "entries": [
            {"offset": entry.offset, "address": address + entry.offset - self.offset,
             "pointer": entry.pointer, "target": entry.target.record(image)} for entry in self.entries
        ]}


def pointer_tables(scanner: Scanner, minimum: int = 3) -> Iterator[Table]:
    if minimum < 3:
        raise ValueError("a pointer table requires at least three entries")
    image = scanner.image
    cache: dict[int, StringHit | None] = {}

    def validate(run: Iterable[tuple[int, int]]) -> Iterator[Table]:
        entries: list[TableEntry] = []
        for offset, pointer in run:
            if pointer not in cache:
                region = image.region_at_address(pointer)
                target = region.offset + pointer - region.address if region else -1
                cache[pointer] = scanner.at(target) if region else None
            hit = cache[pointer]
            if hit is not None:
                entries.append(TableEntry(offset, pointer, hit))
            else:
                if len(entries) >= minimum:
                    yield Table(entries[0].offset, tuple(entries))
                entries.clear()
        if len(entries) >= minimum:
            yield Table(entries[0].offset, tuple(entries))

    for region in scanner.regions(word_scan=True):
        words = aligned_words(image.data, (region,))
        for potential, group in groupby(words, lambda row: ROM_BASE <= row[1] < ROM_LIMIT):
            if potential:
                head = list(islice(group, minimum))
                if len(head) == minimum:
                    yield from validate(chain(head, group))


@dataclass(frozen=True, slots=True)
class Reference:
    offset: int
    target: int

    def record(self, image: Image) -> dict:
        return {**image.context(self.offset), "target": self.target}


def references(image: Image, targets: Iterable[int], *, unaligned: bool = False,
               data_only: bool = False) -> Iterator[Reference]:
    targets = set(targets)
    if any(not ROM_BASE <= target < ROM_LIMIT for target in targets):
        raise ValueError("targets must be ROM-window addresses (0x08000000–0x09FFFFFF)")
    if not targets:
        return
    regions = image.data_regions(literal_pools=data_only, code=not data_only)
    if len(targets) == 1:
        # A literal byte search is much cheaper than unpacking every word.
        target = next(iter(targets))
        needle = _WORD.pack(target)
        for region in regions:
            pos = image.data.find(needle, region.offset, region.end)
            while pos != -1:
                if unaligned or region.at(pos) % 4 == 0:
                    yield Reference(pos, target)
                pos = image.data.find(needle, pos + 1, region.end)
    elif unaligned:
        for region in regions:
            for pos in range(region.offset, region.end - 3):
                word = _WORD.unpack_from(image.data, pos)[0]
                if word in targets:
                    yield Reference(pos, word)
    else:
        for pos, word in aligned_words(image.data, regions):
            if word in targets:
                yield Reference(pos, word)


def normalize(text: str) -> str:
    return " ".join(_LAYOUT.sub(" ", unicodedata.normalize("NFC", text)).split())


def compare(left: Scanner, right: Scanner, *, kind: str = "both", samples: int = 5,
            min_entries: int = 3) -> dict:
    if samples < 0:
        raise ValueError("sample count cannot be negative")
    result = {}

    def sample_key(item: str | tuple[str, ...]) -> tuple:
        texts = (item,) if isinstance(item, str) else item[:3]
        hits = sum(bool(_READABLE.fullmatch(text)) for text in texts)
        return -hits, sum(map(len, texts)), item

    def summary(a: list, b: list) -> dict:
        old, new = set(a), set(b)
        old.discard("")
        new.discard("")
        removed, added, common = old - new, new - old, old & new
        return {"left_hits": len(a), "right_hits": len(b), "left_distinct": len(old),
                "right_distinct": len(new), "removed_count": len(removed),
                "added_count": len(added), "common_count": len(common),
                "removed_samples": nsmallest(samples, removed, key=sample_key),
                "added_samples": nsmallest(samples, added, key=sample_key),
                "common_samples": nsmallest(samples, common, key=sample_key)}

    if kind in ("strings", "both"):
        result["strings"] = summary([normalize(hit.text) for hit in left.extract()],
                                    [normalize(hit.text) for hit in right.extract()])
    if kind in ("tables", "both"):
        result["tables"] = summary(
            [tuple(normalize(entry.target.text) for entry in table.entries)
             for table in pointer_tables(left, min_entries)],
            [tuple(normalize(entry.target.text) for entry in table.entries)
             for table in pointer_tables(right, min_entries)],
        )
    return result
