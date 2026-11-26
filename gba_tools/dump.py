"""Version-one string dump records and their JSONL/TSV wire formats."""

from __future__ import annotations

import csv
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Iterable, Iterator, TextIO

from .charmap import Charmap, PREFERENCES
from .image import Image, ROM_BASE, ROM_LIMIT
from .strings import ASCII_RUN, PROFILES, Scanner, StringHit

VERSION = 1
MAX_PAYLOAD = 0xFFFF
MAX_TEXT = 262144
MAX_NAME = 4096
_MAX_U32 = 0xFFFFFFFF
FIELDS = ("schema_version", "artifact_sha256", "artifact_size", "container", "profile",
          "charmap_sha256", "preference", "offset", "address", "section", "symbol",
          "encoding", "byte_length", "terminator", "payload_hex", "text", "origin")
_NUMBERS = {"schema_version": (VERSION, VERSION), "artifact_size": (1, _MAX_U32),
            "offset": (0, _MAX_U32), "address": (ROM_BASE, ROM_LIMIT - 1),
            "byte_length": (1, MAX_PAYLOAD), "terminator": (0, 255)}
_NULLABLE = {"charmap_sha256", "preference", "section", "symbol"}
_SHA = re.compile(r"[0-9a-f]{64}")
_UPPER_BYTES = re.compile(r"[0-9A-F]+")
_TEXT_TOKEN = re.compile(
    r"[^\\{}\x00-\x1f\x7f\ud800-\udfff]+|\\(?:x[0-9A-F]{2}|[!-wy-~])|\{[A-Za-z_][A-Za-z0-9_]*\}"
)
_BAD_NAME = re.compile(r"[\x00-\x1f\x7f\ud800-\udfff]")
_DECIMAL = re.compile(r"0|[1-9][0-9]{0,9}")


def _ascii_text(payload: bytes) -> str:
    return (payload.decode("ascii").replace("\\", "\\\\").replace("\t", r"\t")
            .replace("\r", r"\r").replace("\n", r"\n"))


def _text_tokens(text: str) -> bool:
    position = 0
    for token in _TEXT_TOKEN.finditer(text):
        if token.start() != position:
            return False
        position = token.end()
    return position == len(text)


def validate_record(row: object) -> bytes:
    """Check v1 shape and cross-field constraints, returning the raw payload."""
    if not isinstance(row, dict) or set(row) != set(FIELDS):
        raise ValueError("expected exactly the v1 string-record fields")
    for field, (low, high) in _NUMBERS.items():
        value = row[field]
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{field} must be an integer in [{low}, {high}]")
    for field in FIELDS:
        if field not in _NUMBERS and not isinstance(row[field], str) and not (field in _NULLABLE and row[field] is None):
            raise ValueError(f"{field} must be a string" + (" or null" if field in _NULLABLE else ""))
    if not _SHA.fullmatch(row["artifact_sha256"]):
        raise ValueError("artifact_sha256 must be 64 lowercase hexadecimal digits")
    if row["profile"] not in PROFILES or row["container"] not in ("rom", "elf"):
        raise ValueError("invalid profile or container")
    if row["origin"] not in ("scan", "suffix-pointer", "pointer"):
        raise ValueError("invalid origin")
    for field in ("section", "symbol"):
        name = row[field]
        if name is not None and (not 1 <= len(name) <= MAX_NAME or _BAD_NAME.search(name)):
            raise ValueError(f"invalid {field} name")
    if row["container"] == "rom" and (row["address"] != ROM_BASE + row["offset"]
                                     or row["section"] is not None or row["symbol"] is not None):
        raise ValueError("raw ROM address must be 0x08000000 + offset, with null section and symbol")
    if row["offset"] + row["byte_length"] >= row["artifact_size"]:
        raise ValueError("payload or terminator lies outside the artifact")
    if row["address"] + row["byte_length"] >= ROM_LIMIT:
        raise ValueError("payload or terminator lies outside the first ROM window")
    if len(row["payload_hex"]) != 2 * row["byte_length"] or not _UPPER_BYTES.fullmatch(row["payload_hex"]):
        raise ValueError("payload_hex must contain exactly byte_length bytes in uppercase hexadecimal")
    payload = bytes.fromhex(row["payload_hex"])
    text = row["text"]
    if not 1 <= len(text) <= MAX_TEXT:
        raise ValueError(f"text must contain 1 to {MAX_TEXT} characters")
    if row["encoding"] == "ascii":
        if row["charmap_sha256"] is not None or row["preference"] is not None:
            raise ValueError("ASCII records must have null charmap provenance")
        if not ASCII_RUN.fullmatch(payload) or row["terminator"] in payload or text != _ascii_text(payload):
            raise ValueError("invalid ASCII payload, terminator or rendered text")
    elif row["encoding"] == "pokemon":
        digest = row["charmap_sha256"]
        if digest is None or not _SHA.fullmatch(digest) or row["preference"] not in PREFERENCES:
            raise ValueError("Pokémon records require a charmap SHA-256 and alias preference")
        if not _text_tokens(text):
            raise ValueError("invalid Pokémon text token or escape")
    else:
        raise ValueError("encoding must be ascii or pokemon")
    if row["origin"] == "suffix-pointer" and row["encoding"] != "ascii":
        raise ValueError("suffix-pointer origin is only defined for ASCII")
    return payload


def string_records(scanner: Scanner, hits: Iterable[StringHit]) -> Iterator[dict]:
    """Render version-one records from extracted hits and their exact inputs."""
    image = scanner.image
    digest = sha256(image.data).hexdigest()
    for hit in hits:
        result = hit.record(image)
        payload = image.data[hit.offset:hit.offset + hit.byte_length]
        codec = scanner.charmap if hit.encoding == "pokemon" else None
        result.update(
            schema_version=VERSION, artifact_sha256=digest, artifact_size=len(image.data),
            container="elf" if image.is_elf else "rom", profile=scanner.profile,
            charmap_sha256=codec.source_sha256 if codec else None,
            preference=codec.preference if codec else None,
            payload_hex=payload.hex().upper(),
            text=hit.text if codec else _ascii_text(payload),
            section=result["section"] or None, symbol=result["symbol"] or None,
        )
        validate_record(result)
        yield {field: result[field] for field in FIELDS}


def write_records(records: Iterable[dict], format: str, stream: TextIO) -> None:
    if format == "jsonl":
        for row in records:
            print(json.dumps(row, ensure_ascii=False, separators=(",", ":")), file=stream)
    elif format == "tsv":
        writer = csv.DictWriter(stream, FIELDS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)
    else:
        raise ValueError(f"unsupported dump format: {format}")


def _unique_json_dict(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for field, value in pairs:
        if field in result:
            raise ValueError(f"duplicate JSON member: {field}")
        result[field] = value
    return result


def _read_records(stream: TextIO, format: str) -> Iterator[tuple[int, object]]:
    if format == "jsonl":
        for n, line in enumerate(stream, 1):
            try:
                yield n, json.loads(line, object_pairs_hook=_unique_json_dict)
            except ValueError as exc:
                raise ValueError(f"line {n}: {exc}") from exc
    elif format == "tsv":
        previous_limit = csv.field_size_limit(MAX_TEXT)
        reader = csv.reader(stream, delimiter="\t", strict=True)
        try:
            if next(reader, None) != list(FIELDS):
                raise ValueError("line 1: expected the exact v1 TSV column header")
            for cells in reader:
                n = reader.line_num
                if len(cells) != len(FIELDS):
                    raise ValueError(f"line {n}: incorrect TSV column count")
                row: dict[str, str | int | None] = {}
                for field, cell in zip(FIELDS, cells):
                    if field in _NUMBERS:
                        if not _DECIMAL.fullmatch(cell):
                            raise ValueError(f"line {n}: {field} must be a decimal integer")
                        row[field] = int(cell)
                    else:
                        row[field] = None if not cell and field in _NULLABLE else cell
                yield n, row
        except csv.Error as exc:
            raise ValueError(f"line {reader.line_num}: {exc}") from exc
        finally:
            csv.field_size_limit(previous_limit)
    else:
        raise ValueError(f"unsupported dump format: {format}")


def validate_dump(stream: TextIO, format: str, *, artifact: Image | None = None,
                  charmap_path: Path | None = None) -> int:
    """Validate a stream, optionally checking byte and charmap evidence."""
    artifact_digest = sha256(artifact.data).hexdigest() if artifact is not None else None
    map_bytes = charmap_path.read_bytes() if charmap_path is not None else None
    map_digest = sha256(map_bytes).hexdigest() if map_bytes is not None else None
    codecs: dict[str, Charmap] = {}
    count = 0
    for line, row in _read_records(stream, format):
        try:
            payload = validate_record(row)
            if artifact is not None:
                container = "elf" if artifact.is_elf else "rom"
                if (artifact_digest != row["artifact_sha256"] or len(artifact.data) != row["artifact_size"]
                        or container != row["container"]):
                    raise ValueError("artifact SHA-256, size or container does not match")
                pos = row["offset"]
                stop = pos + row["byte_length"]
                ctx = artifact.context(pos)
                if (ctx["address"] != row["address"] or (ctx["section"] or None) != row["section"]
                        or (ctx["symbol"] or None) != row["symbol"]):
                    raise ValueError("artifact location, section or symbol does not match")
                region = artifact.region_at_offset(pos)
                if (region is None or stop >= region.end or artifact.data[pos:stop] != payload
                        or artifact.data[stop] != row["terminator"]):
                    raise ValueError("artifact payload or terminator does not match")
            if map_bytes is not None and row["encoding"] == "pokemon":
                if map_digest != row["charmap_sha256"]:
                    raise ValueError("charmap SHA-256 does not match")
                preference = row["preference"]
                if preference not in codecs:
                    codecs[preference] = Charmap.parse(map_bytes.decode("utf-8"), preference, str(charmap_path))
                decoded = codecs[preference].decode(payload + bytes((row["terminator"],)),
                                                    terminators=(row["terminator"],))
                if decoded.text != row["text"] or decoded.byte_length != len(payload) or decoded.terminator is None:
                    raise ValueError("charmap rendering, length or terminator does not match")
            count += 1
        except ValueError as exc:
            raise ValueError(f"line {line}: {exc}") from exc
    return count
