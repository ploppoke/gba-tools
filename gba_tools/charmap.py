"""Parse preproc-style UTF-8 charmaps and convert between bytes and display text."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re
from typing import Literal

Preference = Literal["latin", "japanese", "first", "last"]
PREFERENCES = ("latin", "japanese", "first", "last")
_DECL = re.compile(r"\s*(?:'(?P<literal>(?:\\.|[^'\\])+)'|(?P<name>[A-Za-z_][A-Za-z0-9_]*))\s*=\s*(?P<hex>(?:[0-9A-Fa-f]{2}\s*)+)")
_RAW = re.compile(r"\\x([0-9A-Fa-f]{2})")
# Preproc names for Gen III commands whose generic form consumes raw operands.
# Only activate these when the supplied map declares the corresponding FC command.
_CONTROL_WIDTH = {
    "COLOR": 1, "HIGHLIGHT": 1, "SHADOW": 1, "COLOR_HIGHLIGHT_SHADOW": 3,
    "PALETTE": 1, "FONT": 1, "PAUSE": 1, "PLAY_BGM": 2, "ESCAPE": 1,
    "SHIFT_RIGHT": 1, "SHIFT_DOWN": 1, "PLAY_SE": 2, "CLEAR": 1,
    "SKIP": 1, "CLEAR_TO": 1, "MIN_LETTER_SPACING": 1, "SPEAKER": 1,
    "ACCENT": 1, "BACKGROUND": 1, "TEXT_COLORS": 3,
}


@dataclass(frozen=True)
class Mapping:
    token: str
    data: bytes
    kind: Literal["glyph", "escape", "constant"]
    line: int

    @property
    def kana(self) -> bool:
        return self.kind == "glyph" and (
            self.token == "　" or any(
                0x3000 <= ord(c) <= 0x30FF or 0xFF01 <= ord(c) <= 0xFF9F
                for c in self.token
            )
        )


@dataclass(frozen=True)
class Decoded:
    text: str
    byte_length: int
    terminator: int | None
    glyphs: int
    unknown: int
    truncated: bool = False


def _uncomment(line: str) -> str:
    quoted = escaped = False
    for index, char in enumerate(line):
        if escaped:
            escaped = False
        elif quoted and char == "\\":
            escaped = True
        elif char == "'":
            quoted = not quoted
        elif not quoted and char == "@":
            return line[:index]
    return line


def _display_glyph(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")


class Charmap:
    """Mappings in declaration order; longest decoded/encoded token wins."""

    def __init__(self, mappings: list[Mapping], preference: Preference = "latin"):
        if preference not in PREFERENCES:
            raise ValueError(f"unknown charmap preference: {preference}")
        self.mappings = tuple(mappings)
        self.preference = preference
        self.source_sha256: str | None = None
        aliases: dict[bytes, list[Mapping]] = {}
        enc: dict[str, bytes] = {}
        widths: dict[bytes, int] = {}
        for entry in mappings:
            aliases.setdefault(entry.data, []).append(entry)
            token = _display_glyph(entry.token) if entry.kind == "glyph" else entry.token
            enc.setdefault(token, entry.data)
            if (len(entry.data) == 2 and entry.data[0] == 0xFC
                    and entry.kind == "constant"):
                width = _CONTROL_WIDTH.get(entry.token[1:-1])
                if width:
                    widths[entry.data] = width
            elif entry.data == b"\xFD" and entry.token in ("{STRING}", "{PLACEHOLDER_BEGIN}"):
                widths[entry.data] = 1
        uses_audio_operands = any(token in enc for token in ("{PLAY_BGM}", "{PLAY_SE}"))
        self.aliases = {data: tuple(entries) for data, entries in aliases.items()}
        self._enc = enc
        self._widths = widths
        self._switches = ({data: language for token, data, language in (
            ("{JPN}", b"\xFC\x15", "japanese"), ("{ENG}", b"\xFC\x16", "latin")
        ) if enc.get(token) == data} if preference in ("latin", "japanese") else {})
        self._languages: dict[str, dict[bytes, Mapping]] = {"latin": {}, "japanese": {}}
        self._single: dict[int, Mapping] = {}
        self._multi: dict[int, list[tuple[bytes, Mapping]]] = {}
        for data, entries in aliases.items():
            inline = [entry for entry in entries if not (
                uses_audio_operands and entry.kind == "constant"
                and entry.token.startswith(("{MUS_", "{SE_"))
            )]
            if not inline:
                continue
            winner = self._choose(inline)
            if self._switches and any(entry.kana for entry in inline):
                for language, glyphs in self._languages.items():
                    glyphs[data] = self._choose(inline, language)
            if len(data) == 1:
                self._single[data[0]] = winner
            else:
                self._multi.setdefault(data[0], []).append((data, winner))
        for entries in self._multi.values():
            entries.sort(key=lambda item: -len(item[0]))
        self._single_display = {
            byte: _display_glyph(entry.token) if entry.kind == "glyph" else entry.token
            for byte, entry in self._single.items()
        }
        self._single_by_language = {
            language: self._single | {data[0]: entry for data, entry in choices.items() if len(data) == 1}
            for language, choices in self._languages.items() if self._switches
        }
        starts: dict[str, list[str]] = {}
        for token in enc:
            starts.setdefault(token[0], []).append(token)
        self._enc_initials = {char: tuple(sorted(tokens, key=len, reverse=True))
                              for char, tokens in starts.items()}

    def _choose(self, entries: list[Mapping], preference: str | None = None) -> Mapping:
        preference = preference or self.preference
        if preference == "first":
            return entries[0]
        if preference == "last":
            return entries[-1]
        if preference == "japanese":
            return min(entries, key=lambda e: 0 if e.kana else 1 if e.kind != "constant" else 2)
        return min(entries, key=lambda e: 0 if e.kind != "constant" and not e.kana
                   else 1 if e.kind == "constant" else 2)

    @classmethod
    def parse(cls, text: str, preference: Preference = "latin", source: str = "charmap") -> Charmap:
        mappings = []
        tokens = set()
        for lineno, line in enumerate(text.lstrip("\ufeff").splitlines(), 1):
            cleaned = _uncomment(line).strip()
            if not cleaned:
                continue
            match = _DECL.fullmatch(cleaned)
            if not match:
                raise ValueError(f"{source}:{lineno}: expected a quoted glyph, escape or constant and hex bytes")
            literal, name, sequence = match.group("literal", "name", "hex")
            if name is not None:
                token, kind = "{" + name + "}", "constant"
            elif literal in (r"\'", r"\\", r'\"'):
                token, kind = literal[1:], "glyph"
            elif re.fullmatch(r"\\[!-~]", literal):
                if literal == r"\x":
                    raise ValueError(f"{source}:{lineno}: \\x is reserved for a raw byte")
                token, kind = literal, "escape"
            elif "\\" not in literal:
                token, kind = literal, "glyph"
            else:
                raise ValueError(f"{source}:{lineno}: invalid quoted escape")
            key = kind, token
            if key in tokens:
                raise ValueError(f"{source}:{lineno}: duplicate mapping for {token!r}")
            tokens.add(key)
            mappings.append(Mapping(token, bytes.fromhex(re.sub(r"\s", "", sequence)), kind, lineno))
        if not mappings:
            raise ValueError(f"{source}: no mappings")
        codec = cls(mappings, preference)
        codec.source_sha256 = sha256(text.encode("utf-8")).hexdigest()
        return codec

    @classmethod
    def load(cls, path: Path, preference: Preference = "latin") -> Charmap:
        return cls.parse(path.read_bytes().decode("utf-8"), preference, str(path))

    def plain_bytes(self) -> bytes:
        """Single-byte glyphs and layout escapes usable as scan anchors."""
        exclude_kana = self.preference == "latin" and any(
            entry.kind == "glyph" and not entry.kana and entry.token.isalnum()
            for entry in self._single.values()
        )
        return bytes(byte for byte, entry in self._single.items() if (
            entry.kind == "escape" or entry.kind == "glyph" and not (exclude_kana and entry.kana)
        ))

    def alphabet_bytes(self) -> bytes:
        """Alphanumeric anchor bytes, or glyph bytes for a symbol-only map."""
        plain = self.plain_bytes()
        return bytes(byte for byte in plain if self._single[byte].kind == "glyph"
                     and self._single[byte].token.isalnum()) or plain

    def token_leads(self) -> bytes:
        return bytes(self._multi.keys() | {
            byte for byte, entry in self._single.items() if entry.kind == "constant"
        })

    def decode(self, data: bytes, start: int = 0, end: int | None = None,
               terminators: tuple[int, ...] = (), *, strict: bool = False) -> Decoded:
        end = len(data) if end is None else end
        if not 0 <= start <= end <= len(data):
            raise ValueError("invalid decode range")
        parts = []
        language = self.preference
        single = self._single
        glyphs = unknown = 0
        truncated = False
        pos = start
        while pos < end:
            byte = data[pos]
            if byte in terminators:
                return Decoded("".join(parts), pos - start, byte, glyphs, unknown)
            span = None
            candidates = self._multi.get(byte, ())
            for sequence, entry in candidates:
                if data.startswith(sequence, pos, end):
                    span = sequence
                    break
            if span is None:
                entry = single.get(byte)
                if entry is None:
                    remaining = end - pos
                    truncated |= any(len(sequence) > remaining and sequence.startswith(data[pos:end])
                                     for sequence, _ in candidates)
                    if strict:
                        return Decoded("", pos - start, None, glyphs, unknown + 1, truncated)
                    parts.append(f"\\x{byte:02X}")
                    unknown += 1
                else:
                    parts.append(self._single_display[byte] if single is self._single else (
                        _display_glyph(entry.token) if entry.kind == "glyph" else entry.token
                    ))
                    glyphs += entry.kind == "glyph"
                pos += 1
                span = b"\xFD" if byte == 0xFD else None
            else:
                if single is not self._single:
                    entry = self._languages[language].get(span, entry)
                parts.append(entry.token if entry.kind != "glyph" else _display_glyph(entry.token))
                glyphs += entry.kind == "glyph"
                pos += len(span)
                switch = self._switches.get(span)
                if switch is not None and switch != language:
                    language = switch
                    single = self._single if switch == self.preference else self._single_by_language[switch]
            width = self._widths.get(span, 0) if span is not None else 0
            if width:
                operand = data[pos:min(pos + width, end)]
                truncated |= len(operand) < width
                parts.extend(f"\\x{value:02X}" for value in operand)
                pos += len(operand)
        return Decoded("".join(parts), pos - start, None, glyphs, unknown, truncated)

    def encode(self, text: str) -> bytes:
        out = bytearray()
        pos = 0
        while pos < len(text):
            raw = _RAW.match(text, pos)
            if raw:
                out.append(int(raw[1], 16))
                pos = raw.end()
                continue
            for token in self._enc_initials.get(text[pos], ()):
                if text.startswith(token, pos):
                    out.extend(self._enc[token])
                    pos += len(token)
                    break
            else:
                if text[pos] == "{":
                    end = text.find("}", pos + 1)
                    if end != -1:
                        # Also accept preproc's common {CONST1 CONST2} spelling.
                        names = text[pos + 1:end].split()
                        keys = ["{" + name + "}" for name in names]
                        if keys and all(key in self._enc for key in keys):
                            for key in keys:
                                out.extend(self._enc[key])
                            pos = end + 1
                            continue
                raise ValueError(f"unmapped text at character {pos}: {text[pos:pos + 24]!r}")
        return bytes(out)


def discover(explicit: Path | None, tree: Path | None, targets: tuple[Path, ...] = ()) -> Path | None:
    if explicit is not None:
        return explicit
    if tree is not None:
        return tree / "charmap.txt"
    cwd = Path.cwd()
    for directory in (cwd, *cwd.parents):
        candidate = directory / "charmap.txt"
        if candidate.is_file():
            return candidate
    for target in targets:
        parent = target.resolve().parent
        for directory in (parent, *parent.parents):
            candidate = directory / "charmap.txt"
            if candidate.is_file():
                return candidate
    return None
