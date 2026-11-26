"""Command-line interfaces; extraction and patching logic live in library modules."""

from __future__ import annotations

import argparse
from collections import Counter
import csv
from dataclasses import asdict
from itertools import islice
import json
from pathlib import Path
import sys
from typing import Callable, Iterable, Sequence

from .analysis import compare, pointer_tables, references
from .charmap import Charmap, PREFERENCES, discover
from .dump import MAX_PAYLOAD, string_records, validate_dump, write_records
from .image import Image, ROM_BASE, ROM_LIMIT
from .patch import HEADER_COMPLEMENT, Patch, header_complement, patch_file, rom_offset
from .strings import PROFILES, ScanOptions, Scanner


def _integer(text: str) -> int:
    try:
        return int(text, 16 if text.lower().startswith("0x") else 10)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected a decimal or 0x-prefixed integer: {text!r}") from exc


def _hex_byte(text: str) -> int:
    try:
        value = int(text, 16)
        if not 0 <= value <= 255:
            raise ValueError
        return value
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected a hexadecimal byte: {text!r}") from exc


def _nonnegative(text: str) -> int:
    value = _integer(text)
    if value < 0:
        raise argparse.ArgumentTypeError("must not be negative")
    return value


def _map_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--charmap", type=Path, help="explicit charmap.txt to use")
    parser.add_argument("--target-tree", type=Path, help="use charmap.txt in this source tree")
    parser.add_argument("--prefer", choices=PREFERENCES, default="latin", help="decode alias preference (default: latin)")


def _scan_args(parser: argparse.ArgumentParser) -> None:
    _map_args(parser)
    parser.add_argument("--profile", choices=PROFILES, default="auto")
    parser.add_argument("--mode", choices=("ascii", "pokemon", "both"), default="both")
    parser.add_argument("--min-length", type=_nonnegative, default=5, help="minimum payload bytes (default: 5)")
    parser.add_argument("--max-length", type=_nonnegative, default=512, help="maximum payload bytes (default: 512)")
    parser.add_argument("--ascii-terminator", type=_hex_byte, action="append", help="ASCII end byte, repeatable (default: 00)")
    parser.add_argument("--text-terminator", type=_hex_byte, action="append", help="charmap end byte, repeatable (default: FF)")
    parser.add_argument("--include-code", action="store_true", help="scan executable ELF sections as well as data")
    parser.add_argument("--suffixes", action=argparse.BooleanOptionalAction, default=None,
                        help="recover ASCII suffix starts from aligned pointers (profile default if omitted)")


def _range_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--start", type=_nonnegative, help="inclusive file offset or ROM address")
    parser.add_argument("--end", type=_nonnegative, help="exclusive file offset or ROM address")


def _output_args(parser: argparse.ArgumentParser, formats: tuple[str, ...], *, count: bool = False) -> None:
    parser.add_argument("--format", choices=formats, default=formats[0])
    if len(formats) > 1 and "json" in formats:
        parser.add_argument("--json", dest="format", action="store_const", const="json", help="alias for --format json")
    parser.add_argument("--limit", type=_nonnegative, help="only print the first N rows")
    if count:
        parser.add_argument("--count", action="store_true", help="print counts instead of rows")


def _load_map(args: argparse.Namespace, target: Path | None = None, *, required: bool = False,
              override: Path | None = None) -> Charmap | None:
    path = discover(override or args.charmap, args.target_tree, (target,) if target is not None else ())
    if path is None:
        if required:
            raise ValueError("no charmap.txt found; use --charmap or --target-tree")
        return None
    return Charmap.load(path, args.prefer)


def _location(image: Image, value: int, *, end: bool = False) -> int:
    if ROM_BASE <= value < ROM_LIMIT or end and value == ROM_LIMIT:
        if end and image.region_at_address(value - 1) is not None:
            return image.resolve(value - 1, address=True) + 1
        return image.resolve(value, address=True)
    if end and value == len(image.data):
        return value
    return image.resolve(value)


def _scanner(args: argparse.Namespace, path: Path, *, profile: str | None = None,
             map_path: Path | None = None) -> Scanner:
    image = Image.read(path)
    charmap = (_load_map(args, path, required=args.mode == "pokemon", override=map_path)
               if args.mode != "ascii" else None)
    start, end = getattr(args, "start", None), getattr(args, "end", None)
    options = ScanOptions(profile=profile or args.profile, mode=args.mode, min_length=args.min_length,
                          max_length=args.max_length, ascii_terminators=tuple(args.ascii_terminator or [0]),
                          text_terminators=tuple(args.text_terminator or [0xFF]), include_code=args.include_code,
                          suffixes=args.suffixes, start=_location(image, start) if start is not None else 0,
                          end=_location(image, end, end=True) if end is not None else None)
    return Scanner(image, charmap, options)


def _json(value: object) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _hex(value: int | None, width: int = 0) -> str:
    return "-" if value is None else f"0x{value:0{width}X}"


def _escaped(text: str) -> str:
    return text.replace("\n", r"\n").replace("\t", r"\t").replace("\r", r"\r")


def _context(record: dict) -> str:
    return " ".join(part for part in (_hex(record["offset"], 8), _hex(record["address"], 8),
                                      record.get("section"), record.get("symbol")) if part)


def _rows(records: Iterable[dict], fmt: str, fields: tuple[str, ...], human: Callable[[dict], None],
          limit: int | None) -> None:
    records = islice(records, limit)
    if fmt == "json":
        # Keep large scans streamable, preserving valid JSON array output.
        print("[", end="")
        separator = "\n"
        for record in records:
            print(separator + "  " + json.dumps(record, ensure_ascii=False), end="")
            separator = ",\n"
        print("\n]" if separator == ",\n" else "]")
    elif fmt in ("tsv", "csv"):
        writer = csv.DictWriter(sys.stdout, fields, delimiter="\t" if fmt == "tsv" else ",", lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)
    else:
        for record in records:
            human(record)


def _count(args: argparse.Namespace, counts: dict) -> None:
    if args.format == "json":
        _json(counts)
    else:
        for key, value in counts.items():
            print(f"{key}: {value}")


def _strings_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("input", type=Path)
    _scan_args(parser)
    _range_args(parser)
    parser.add_argument("--match", help="only show hits containing this exact substring")
    _output_args(parser, ("human", "json", "jsonl", "tsv"), count=True)


def _strings(args: argparse.Namespace) -> None:
    canonical = args.format in ("jsonl", "tsv")
    if canonical:
        if args.count:
            raise ValueError("--count is not a string dump; use --format human or json")
        if args.max_length > MAX_PAYLOAD:
            raise ValueError(f"version-one records support --max-length up to {MAX_PAYLOAD}")
    scan = _scanner(args, args.input)
    hits = (hit for hit in scan.extract() if args.match is None or args.match in hit.text)
    if args.count:
        counts = Counter(hit.encoding for hit in hits)
        _count(args, {"profile": scan.profile, "total": sum(counts.values()),
                      "ascii": counts["ascii"], "pokemon": counts["pokemon"]})
    elif canonical:
        write_records(string_records(scan, islice(hits, args.limit)), args.format, sys.stdout)
    else:
        _rows((hit.record(scan.image) for hit in hits), args.format,
              ("offset", "address", "section", "symbol", "encoding", "text", "byte_length", "terminator", "origin"),
              lambda row: print(f"{_context(row)} [{row['encoding']}] {_escaped(row['text'])}"), args.limit)


def _text_parser(parser: argparse.ArgumentParser) -> None:
    subs = parser.add_subparsers(dest="action", required=True)
    decode = subs.add_parser("decode", help="decode a file range or ROM address")
    decode.add_argument("input", type=Path)
    decode.add_argument("location", type=_nonnegative, help="file offset or ROM address")
    end = decode.add_mutually_exclusive_group()
    end.add_argument("--length", type=_nonnegative, help="number of bytes to examine (default: up to 512)")
    end.add_argument("--end", type=_nonnegative, help="exclusive file offset or ROM address")
    term = decode.add_mutually_exclusive_group()
    term.add_argument("--terminator", type=_hex_byte, action="append", help="end byte, repeatable (default: FF)")
    term.add_argument("--no-stop", action="store_true", help="decode everything in the range")
    decode.add_argument("--json", action="store_true")
    encode = subs.add_parser("encode", help="encode text into hexadecimal bytes")
    encode.add_argument("text")
    encode.add_argument("--append", type=_hex_byte, action="append", default=[], help="append a raw byte, repeatable")
    encode.add_argument("--json", action="store_true")
    dump = subs.add_parser("dump", help="list mappings and duplicate byte aliases")
    dump.add_argument("--aliases-only", action="store_true")
    _output_args(dump, ("human", "json", "tsv"))
    for cmd in (decode, encode, dump):
        _map_args(cmd)
    validate = subs.add_parser("validate", help="validate a versioned JSONL or TSV string dump")
    validate.add_argument("dump", type=Path, help="dump file or '-' for standard input")
    validate.add_argument("--format", choices=("jsonl", "tsv"), help="infer from .tsv, otherwise JSONL")
    validate.add_argument("--artifact", type=Path, help="check against the exact original ROM or ELF")
    validate.add_argument("--charmap", type=Path, help="check Pokémon rendering against the original charmap")


def _text(args: argparse.Namespace) -> None:
    if args.action == "validate":
        fmt = args.format or ("tsv" if args.dump.suffix.lower() == ".tsv" else "jsonl")
        artifact = Image.read(args.artifact) if args.artifact is not None else None
        if args.dump == Path("-"):
            count = validate_dump(sys.stdin, fmt, artifact=artifact, charmap_path=args.charmap)
        else:
            with args.dump.open(encoding="utf-8", newline="") as stream:
                count = validate_dump(stream, fmt, artifact=artifact, charmap_path=args.charmap)
        print(f"valid v1 records: {count}")
        return
    charmap = _load_map(args, getattr(args, "input", None), required=True)
    assert charmap is not None
    if args.action == "decode":
        image = Image.read(args.input)
        start = _location(image, args.location)
        region = image.region_at_offset(start)
        boundary = region.end if region is not None else len(image.data)
        if args.end is not None:
            end = _location(image, args.end, end=True)
        elif args.length is not None:
            end = start + args.length
        else:
            end = min(boundary, start + 512)
        if not start <= end <= boundary:
            raise ValueError("decode range crosses the end of the input or ELF section")
        terms = () if args.no_stop else tuple(args.terminator or [0xFF])
        result = charmap.decode(image.data, start, end, terms)
        if args.json:
            _json({**image.context(start), **asdict(result)})
        else:
            print(result.text)
    elif args.action == "encode":
        payload = charmap.encode(args.text) + bytes(args.append)
        result = payload.hex(" ").upper()
        if args.json:
            _json({"hex": result, "byte_length": len(payload)})
        else:
            print(result)
    else:
        rows = ({"hex": data.hex(" ").upper(), "aliases": [entry.token for entry in entries],
                 "ambiguous": len(entries) > 1, "decoded": charmap.decode(data).text}
                for data, entries in charmap.aliases.items() if not args.aliases_only or len(entries) > 1)
        _rows(rows, args.format, ("hex", "aliases", "ambiguous", "decoded"),
              lambda row: print(f"{row['hex']}\t{' | '.join(row['aliases'])}\t→ {row['decoded']}"), args.limit)


def _tables_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("input", type=Path)
    _scan_args(parser)
    _range_args(parser)
    parser.add_argument("--min-entries", type=_nonnegative, default=3)
    parser.add_argument("--match", help="only show tables containing this exact text substring")
    _output_args(parser, ("human", "json"), count=True)


def _tables(args: argparse.Namespace) -> None:
    scan = _scanner(args, args.input)
    tables = (table for table in pointer_tables(scan, args.min_entries) if args.match is None or
              any(args.match in entry.target.text for entry in table.entries))
    if args.count:
        _count(args, {"profile": scan.profile, "tables": sum(1 for _ in tables)})
    else:
        def human(row: dict) -> None:
            print(f"{_context(row)} ({row['count']} entries)")
            for index, entry in enumerate(row["entries"]):
                print(f"  {index:4} {_hex(entry['address'], 8)} → {_hex(entry['pointer'], 8)}  {_escaped(entry['target']['text'])}")

        _rows((table.record(scan.image) for table in tables), args.format, (), human, args.limit)


def _refs_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("input", type=Path)
    parser.add_argument("target", nargs="*", type=_nonnegative, help="ROM addresses or file offsets to look up")
    parser.add_argument("--strings", action="store_true", help="also use addresses of extracted strings as targets")
    parser.add_argument("--match", help="with --strings, select strings containing this substring")
    parser.add_argument("--unaligned", action="store_true", help="also check unaligned pointer locations")
    parser.add_argument("--data-only", action="store_true", help="exclude ELF instructions; retain ARM $d literal pools")
    _scan_args(parser)
    _output_args(parser, ("human", "json", "tsv"), count=True)


def _refs(args: argparse.Namespace) -> None:
    if not args.target and not args.strings:
        raise ValueError("provide a target address/offset or --strings")
    scan = _scanner(args, args.input) if args.strings else None
    image = scan.image if scan else Image.read(args.input)
    targets = {}
    for target in args.target:
        if ROM_BASE <= target < ROM_LIMIT:
            targets[target] = None
        else:
            offset = image.resolve(target)
            region = image.region_at_offset(offset)
            if region is None or region.address is None:
                raise ValueError(f"offset {offset:#x} has no ROM address")
            targets[region.at(offset)] = None
    if scan:
        for hit in scan.extract():
            if args.match is None or args.match in hit.text:
                region = image.region_at_offset(hit.offset)
                targets[region.at(hit.offset)] = hit.text
    refs = references(image, targets, unaligned=args.unaligned, data_only=args.data_only)
    if args.count:
        _count(args, {"targets": len(targets), "references": sum(1 for _ in refs)})
    else:
        _rows(({**ref.record(image), "text": targets[ref.target]} for ref in refs), args.format,
              ("offset", "address", "section", "symbol", "target", "text"),
              lambda row: print(f"{_context(row)} → {_hex(row['target'], 8)}"
                                + (f"  {_escaped(row['text'])}" if row["text"] else "")), args.limit)


def _syms_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("input", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--sections", action="store_true", help="show sections only")
    group.add_argument("--symbols", action="store_true", help="show symbols only")
    parser.add_argument("--match", help="only show section/symbol names containing this substring")
    _output_args(parser, ("csv", "json"))


def _syms(args: argparse.Namespace) -> None:
    image = Image.read(args.input)
    if not image.is_elf:
        raise ValueError("gba-syms requires an ELF input")
    fields = ("kind", "name", "type", "address", "size", "section", "index", "offset", "flags", "alignment",
              "link", "info", "entry_size", "binding", "visibility")

    def rows() -> Iterable[dict]:
        if not args.symbols:
            for section in image.sections:
                row = asdict(section)
                yield {"kind": "section", "section": section.name, **row}
        if not args.sections:
            for symbol in image.symbols():
                row = asdict(symbol)
                index = row.pop("section")
                section = image.sections[index].name if index < len(image.sections) else None
                yield {"kind": "symbol", "address": row.pop("value"), "section": section, "index": index, **row}

    _rows((row for row in rows() if args.match is None or args.match in row["name"]), args.format,
          fields, lambda _: None, args.limit)


def _diff_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("left", type=Path)
    parser.add_argument("right", type=Path)
    _scan_args(parser)
    parser.add_argument("--left-charmap", type=Path)
    parser.add_argument("--right-charmap", type=Path)
    parser.add_argument("--left-profile", choices=PROFILES)
    parser.add_argument("--right-profile", choices=PROFILES)
    parser.add_argument("--kind", choices=("strings", "tables", "both"), default="both")
    parser.add_argument("--samples", type=_nonnegative, default=3)
    parser.add_argument("--entry-samples", type=_nonnegative, default=4, help="entries previewed per table sample")
    parser.add_argument("--min-entries", type=_nonnegative, default=3)
    parser.add_argument("--json", action="store_true")


def _diff(args: argparse.Namespace) -> None:
    left = _scanner(args, args.left, profile=args.left_profile, map_path=args.left_charmap)
    right = _scanner(args, args.right, profile=args.right_profile, map_path=args.right_charmap)
    report = compare(left, right, kind=args.kind, samples=args.samples, min_entries=args.min_entries)
    if "tables" in report:
        for key in ("removed_samples", "added_samples", "common_samples"):
            report["tables"][key] = [{"count": len(table), "entries": table[:args.entry_samples]}
                                     for table in report["tables"][key]]
    if args.json:
        _json(report)
    else:
        for kind, data in report.items():
            print(f"{kind}: {data['left_hits']} → {data['right_hits']} hits; "
                  f"{data['left_distinct']} → {data['right_distinct']} distinct; "
                  f"−{data['removed_count']} +{data['added_count']} ={data['common_count']}")
            for category in ("removed", "added", "common"):
                for sample in data[f"{category}_samples"]:
                    print(f"  {category}: {json.dumps(sample, ensure_ascii=False)}")


def _info_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("input", type=Path)
    parser.add_argument("--json", action="store_true")


def _info(args: argparse.Namespace) -> None:
    image = Image.read(args.input)
    data = image.data
    result = {"format": "ELF" if image.is_elf else "ROM", "file_size": len(data)}
    if image.is_elf:
        result["rom_sections"] = [{"name": r.section.name, "offset": _hex(r.offset),
                                   "address": _hex(r.address), "size": r.end - r.offset}
                                  for r in image.rom_regions]
    else:
        def header_field(start: int, end: int) -> str:
            return data[start:end].rstrip(b"\0 ").decode("ascii", "replace")

        complement = header_complement(data)
        result.update(title=header_field(0xA0, 0xAC), game_code=header_field(0xAC, 0xB0),
                      maker_code=header_field(0xB0, 0xB2), version=data[0xBC],
                      header_complement=data[HEADER_COMPLEMENT], header_complement_valid=complement == data[HEADER_COMPLEMENT])
    if args.json:
        _json(result)
    else:
        for key, value in result.items():
            if key == "rom_sections":
                print("ROM sections:")
                for row in value:
                    print(f"  {row['name']} {row['offset']} {row['address']} {row['size']} bytes")
            else:
                print(f"{key}: {value}")


class _PatchAction(argparse.Action):
    def __call__(self, parser: argparse.ArgumentParser, namespace: argparse.Namespace,
                 values: list[str], option_string: str | None = None) -> None:
        try:
            location = _nonnegative(values[0])
            offset = rom_offset(location)
            if option_string == "--word":
                patch = Patch.word(offset, _nonnegative(values[1]))
            elif option_string == "--range":
                end = _nonnegative(values[1])
                end = ROM_LIMIT - ROM_BASE if end == ROM_LIMIT else rom_offset(end)
                patch = Patch.fill(offset, end, _hex_byte(values[2]))
            elif option_string == "--byte":
                patch = Patch(offset, bytes((_hex_byte(values[1]),)))
            else:
                patch = Patch(offset, bytes.fromhex(values[1]))
        except (ValueError, argparse.ArgumentTypeError) as exc:
            raise argparse.ArgumentError(self, str(exc)) from exc
        patches = getattr(namespace, self.dest, None) or []
        patches.append(patch)
        setattr(namespace, self.dest, patches)


def _patch_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path, help="a new ROM file (never overwrites an existing file)")
    parser.add_argument("--byte", nargs=2, metavar=("AT", "HEX"), action=_PatchAction, dest="patches")
    parser.add_argument("--bytes", nargs=2, metavar=("AT", "HEX_BYTES"), action=_PatchAction, dest="patches")
    parser.add_argument("--word", nargs=2, metavar=("AT", "VALUE"), action=_PatchAction, dest="patches",
                        help="write a little-endian 32-bit word")
    parser.add_argument("--range", nargs=3, metavar=("START", "END", "HEX"), action=_PatchAction, dest="patches",
                        help="fill [START, END) with one byte; locations are offsets or ROM addresses")
    parser.add_argument("--dry-run", action="store_true", help="validate and show the plan without writing output")


def _patch(args: argparse.Namespace) -> None:
    patches = args.patches or []
    size, complement = patch_file(args.input, args.output, patches, dry_run=args.dry_run)
    for patch in patches:
        print(f"{patch.offset:#x}..{patch.offset + patch.length:#x}: {patch.length} byte(s)")
    if complement is not None:
        print(f"header complement: {complement:#04x}")
    action = "would write" if args.dry_run else "wrote"
    print(f"{action} {size} bytes to {args.output}")


_COMMANDS = {
    "strings": ("extract ASCII and charmap strings", _strings_parser, _strings),
    "text": ("decode/encode charmap text and inspect mappings", _text_parser, _text),
    "tables": ("find aligned pointer tables of text", _tables_parser, _tables),
    "refs": ("find 32-bit little-endian ROM address references", _refs_parser, _refs),
    "syms": ("read ELF32 ARM sections and symbols", _syms_parser, _syms),
    "diff": ("compare normalized strings and tables between inputs", _diff_parser, _diff),
    "info": ("summarize a ROM header or ELF ROM sections", _info_parser, _info),
    "patch": ("apply byte, word and range patches to a new ROM copy", _patch_parser, _patch),
}


def _execute(parser: argparse.ArgumentParser, argv: Sequence[str] | None) -> int:
    args = parser.parse_args(argv)
    try:
        args.run(args)
    except BrokenPipeError:
        return 1
    except (OSError, ValueError) as exc:
        parser.exit(2, f"{parser.prog}: error: {exc}\n")
    return 0


def _entry(command: str, argv: Sequence[str] | None = None) -> int:
    desc, configure, run = _COMMANDS[command]
    parser = argparse.ArgumentParser(prog=f"gba-{command}", description=desc)
    configure(parser)
    parser.set_defaults(run=run)
    return _execute(parser, argv)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m gba_tools", description="GBA ROM and ELF extraction toolkit")
    subs = parser.add_subparsers(dest="command", required=True)
    for name, (desc, configure, run) in _COMMANDS.items():
        sub = subs.add_parser(name, help=desc, description=desc)
        configure(sub)
        sub.set_defaults(run=run)
    return _execute(parser, argv)


def strings_main() -> int:
    return _entry("strings")


def text_main() -> int:
    return _entry("text")


def tables_main() -> int:
    return _entry("tables")


def refs_main() -> int:
    return _entry("refs")


def syms_main() -> int:
    return _entry("syms")


def diff_main() -> int:
    return _entry("diff")


def info_main() -> int:
    return _entry("info")


def patch_main() -> int:
    return _entry("patch")
