"""Heuristic scanners: ASCII C strings and preprocessed charmap text."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
import re
from typing import Iterator, Literal

from .charmap import Charmap
from .image import Image, Region, SHF_MERGE, SHF_STRINGS, aligned_words

Profile = Literal["auto", "agbcc", "gcc", "clang"]
PROFILES = ("auto", "agbcc", "gcc", "clang")
Mode = Literal["both", "ascii", "pokemon"]
_ASCII = rb"[\x09\x0a\x0d\x20-\x7e]+"
_ASCII_RUN = re.compile(_ASCII)
_ASCII_CORE = re.compile(rb"[A-Za-z0-9]")


def _byte_class(values: bytes) -> bytes:
    return b"[" + re.escape(bytes(sorted(set(values)))) + b"]" if values else rb"(?!)"


@dataclass(frozen=True, slots=True)
class StringHit:
    offset: int
    encoding: Literal["ascii", "pokemon"]
    text: str
    byte_length: int
    terminator: int
    origin: str = "scan"

    def record(self, image: Image) -> dict[str, int | str | None]:
        return {**image.context(self.offset), "encoding": self.encoding, "text": self.text,
                "byte_length": self.byte_length, "terminator": self.terminator, "origin": self.origin}


@dataclass(frozen=True, slots=True)
class ScanOptions:
    profile: Profile = "auto"
    mode: Mode = "both"
    min_length: int = 5
    max_length: int = 512
    ascii_terminators: tuple[int, ...] = (0,)
    text_terminators: tuple[int, ...] = (0xFF,)
    include_code: bool = False
    suffixes: bool | None = None
    start: int = 0
    end: int | None = None

    def __post_init__(self) -> None:
        if not 1 <= self.min_length <= self.max_length:
            raise ValueError("lengths must satisfy 1 <= minimum <= maximum")
        if self.start < 0 or (self.end is not None and self.end < self.start):
            raise ValueError("invalid scan range")
        for values in (self.ascii_terminators, self.text_terminators):
            if not values or any(not 0 <= byte <= 255 for byte in values):
                raise ValueError("terminators must be one or more byte values")


def detect_profile(image: Image) -> Profile:
    """Use explicit ELF evidence; a final linked or stripped build may be ambiguous."""
    strings = [s for s in image.sections if (s.flags & SHF_STRINGS or ".str1." in s.name)
               and s.name.startswith((".rodata", ".srodata"))]
    comments = b"\0".join(image.data[s.offset:s.offset + s.size]
                          for s in image.sections if s.backed and s.name == ".comment").lower()
    if b"clang" in comments:
        return "clang"
    if b"gcc" in comments:
        return "agbcc" if b"2.9" in comments else "gcc"
    if any(s.alignment >= 4 or s.name.endswith(".str1.4") for s in strings):
        return "gcc"
    if strings:
        return "clang"
    return "auto"


class Scanner:
    def __init__(self, image: Image, charmap: Charmap | None = None,
                 options: ScanOptions = ScanOptions()):
        self.image = image
        self.charmap = charmap
        self.options = options
        self.profile = detect_profile(image) if options.profile == "auto" else options.profile
        if options.mode == "pokemon" and charmap is None:
            raise ValueError("Pokémon scanning requires a charmap")
        if options.start > len(image.data) or (options.end is not None and options.end > len(image.data)):
            raise ValueError("scan range is outside the input")
        self.ascii = options.mode != "pokemon"
        self.pokemon = charmap is not None and options.mode != "ascii"
        if options.ascii_terminators == (0,):
            self._ascii_run = _ASCII_RUN
        else:
            printable = bytes(b for b in (9, 10, 13, *range(32, 127)) if b not in options.ascii_terminators)
            self._ascii_run = re.compile(_byte_class(printable) + b"+")
        if self.pokemon:
            plain = bytes(b for b in charmap.plain_bytes() if b not in options.text_terminators)
            self._plain_run = re.compile(_byte_class(plain) + b"+")
            self._alpha = re.compile(_byte_class(charmap.alphabet_bytes()))
            self._word_anchor = re.compile(_byte_class(charmap.alphabet_bytes()) + rb"{3}")
            self._text_end = re.compile(_byte_class(bytes(options.text_terminators)))
            self._token_leads = set(charmap.token_leads())

    def regions(self, *, word_scan: bool = False) -> Iterator[Region]:
        # For ELF modern profiles use ARM mapping symbols to include Thumb pools
        # without treating every instruction as part of a candidate pointer array.
        pools = word_scan and self.profile != "agbcc"
        for region in self.image.data_regions(literal_pools=pools, code=self.options.include_code):
            start = max(region.offset, self.options.start)
            end = min(region.end, self.options.end if self.options.end is not None else region.end)
            if start < end:
                yield Region(start, end, region.at(start), region.section)

    def _ascii_hit(self, start: int, end: int, origin: str) -> StringHit | None:
        data = self.image.data
        if (self.options.min_length <= end - start <= self.options.max_length
                and (origin == "scan" or _ASCII_CORE.search(data, start, end))):
            return StringHit(start, "ascii", data[start:end].decode("ascii"), end - start,
                             data[end], origin)
        return None

    def _text_hit(self, start: int, end: int, origin: str) -> StringHit | None:
        data = self.image.data
        cap = min(end, start + self.options.max_length + 1)
        stop = self._text_end.search(data, start + self.options.min_length, cap)
        if stop is None:
            return None
        # Raw EOS inside known control operands (or a multibyte glyph) is not
        # necessarily the end; the codec decides at token boundaries.
        evidence = min(3, self.options.min_length)
        cursor = start
        for _ in range(evidence):
            letter = self._alpha.search(data, cursor, stop.start())
            if letter is None:
                return None
            cursor = letter.end()
        decoded = self.charmap.decode(data, start, cap, self.options.text_terminators, strict=True)
        if decoded.terminator is None or decoded.byte_length < self.options.min_length:
            return None
        natural = [c for c in decoded.text if c.isalnum()]
        if decoded.glyphs < evidence or not natural:
            return None
        if origin == "scan" and len(set(natural)) == 1:
            return None
        return StringHit(start, "pokemon", decoded.text, decoded.byte_length, decoded.terminator, origin)

    def at(self, offset: int, *, origin: str = "pointer") -> StringHit | None:
        """Evaluate an exact start (e.g. a suffix pointed to by compiled code)."""
        region = self.image.region_at_offset(offset)
        if region is None or region.address is None:
            return None
        end = region.end
        data = self.image.data
        if self.ascii:
            match = self._ascii_run.match(data, offset, min(end, offset + self.options.max_length + 1))
            if match and match.end() < end and data[match.end()] in self.options.ascii_terminators:
                hit = self._ascii_hit(offset, match.end(), origin)
                if hit is not None:
                    return hit
        if self.pokemon:
            return self._text_hit(offset, end, origin)
        return None

    def _suffixes(self, ascii_hits: list[StringHit]) -> Iterator[StringHit]:
        if not ascii_hits:
            return
        offsets = [hit.offset for hit in ascii_hits]
        seen = set()
        for _, pointer in aligned_words(self.image.data, self.regions(word_scan=True)):
            region = self.image.region_at_address(pointer)
            if region is None:
                continue
            offset = region.offset + pointer - region.address
            index = bisect_right(offsets, offset) - 1
            if index < 0 or offset in seen:
                continue
            base = ascii_hits[index]
            end = base.offset + base.byte_length
            if base.offset < offset <= end - self.options.min_length:
                seen.add(offset)
                hit = self._ascii_hit(offset, end, "suffix-pointer")
                if hit is not None:
                    yield hit

    def extract(self) -> list[StringHit]:
        data = self.image.data
        ascii_hits: list[StringHit] = []
        pokemon_hits: list[StringHit] = []
        for region in self.regions():
            if self.ascii:
                alignment = 4 if (self.profile == "gcc" and region.section
                                  and region.section.name.endswith(".str1.4")) else 1
                for match in self._ascii_run.finditer(data, region.offset, region.end):
                    start, end = match.span()
                    if (end < region.end and data[end] in self.options.ascii_terminators
                            and region.at(start) % alignment == 0):
                        hit = self._ascii_hit(start, end, "scan")
                        if hit is not None:
                            ascii_hits.append(hit)
            if self.pokemon and not (region.section and (
                    region.section.flags & (SHF_MERGE | SHF_STRINGS) == (SHF_MERGE | SHF_STRINGS)
                    or ".str1." in region.section.name)):
                resume = region.offset
                for match in self._plain_run.finditer(data, region.offset, region.end):
                    start, end = match.span()
                    if start < resume or end >= region.end or end - start > self.options.max_length:
                        continue
                    if data[end] not in self.options.text_terminators and data[end] not in self._token_leads:
                        continue
                    if end - start < min(3, self.options.min_length):
                        continue
                    if self.options.min_length >= 5 and not self._word_anchor.search(data, start, end):
                        continue
                    # Ignore zero padding before a detected candidate. Exact
                    # starts (including leading spaces) are still accessible.
                    while start < end and data[start] == 0:
                        start += 1
                    hit = self._text_hit(start, region.end, "scan") if start < end else None
                    if hit is not None:
                        pokemon_hits.append(hit)
                        resume = start + hit.byte_length + 1
        suffixes = self.options.suffixes
        if suffixes is None:
            suffixes = self.profile != "agbcc"
        if suffixes:
            ascii_hits.extend(self._suffixes(ascii_hits.copy()))
        return sorted((*ascii_hits, *pokemon_hits), key=lambda hit: (hit.offset, hit.encoding))