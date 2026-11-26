# gba-tools

Inspect and compare unobfuscated Game Boy Advance ROMs and ROM-linked ELF32 ARM images. `gba-strings` finds both ASCII C strings (labels, diagnostics, paths) and text encoded by a supplied Pokémon-style `charmap.txt`. The other commands follow those hits to pointers and symbols, compare builds, or apply explicit edits to a new ROM copy.

## Install and run

Python 3.10 or later, with no runtime dependencies. From this checkout:

```sh
python3 -m gba_tools --help      # use in place without installing anything
python3 -m unittest discover
python3 -m pip install .        # optional; installs the gba-* scripts
```

Every command has `--help`. After installation, `gba-strings --help` and `python3 -m gba_tools strings --help` show the same options. Without installing, prefix the command name (without `gba-`) with `python3 -m gba_tools`.

## Examples

Set these paths to local files from unobfuscated builds. `BASELINE_ELF` is only needed for the comparison.

```sh
ROM=./game.gba
ELF=./game.elf
CHARMAP=./charmap.txt
BASELINE_ELF=./old.elf
PROFILE=auto

gba-strings "$ROM" --charmap "$CHARMAP" --profile "$PROFILE" --count
gba-strings "$ELF" --mode ascii --profile "$PROFILE" --format tsv --limit 20
gba-strings "$ROM" --mode pokemon --charmap "$CHARMAP" --start 0x08300000 --end 0x08400000 --format jsonl --limit 20 > strings.jsonl
gba-text validate strings.jsonl --artifact "$ROM" --charmap "$CHARMAP"

gba-text decode "$ROM" 0x083ADF91 --length 32 --charmap "$CHARMAP"
gba-text encode 'Hello\p{PLAYER}!' --charmap "$CHARMAP" --append FF
gba-text dump --charmap "$CHARMAP" --aliases-only --format json --limit 10

gba-tables "$ELF" --charmap "$CHARMAP" --profile "$PROFILE" --min-entries 4 --json --limit 3
gba-refs "$ELF" 0x084433CC --data-only --json
gba-refs "$ELF" --strings --mode ascii --match 'Debug' --limit 10
gba-syms "$ELF" --sections --format json
gba-syms "$ELF" --symbols --match gText_ --limit 10
gba-diff "$BASELINE_ELF" "$ELF" --left-profile gcc --right-profile clang --charmap "$CHARMAP"
gba-info "$ROM"
```

Example locations are illustrative. Numeric locations accept decimal or `0x`-prefixed hexadecimal. Values in `0x08000000`–`0x09FFFFFF` denote ROM addresses (the full 32 MiB first Game Pak window); other values denote file offsets. For a raw ROM, address = `0x08000000` + offset. ELF file offsets are not ROM offsets: use the reported address or the mapped section. `--start` is inclusive, `--end` exclusive. JSON and TSV use integer offsets and addresses; human output displays hexadecimal. `--limit` limits rows printed, not work already needed to discover them; `--count` ignores the row limit.

Use [STRING_FORMAT.md](docs/STRING_FORMAT.md) for the versioned JSONL/TSV schema, control bytes and validation. ASCII diagnostics are not game-text evidence; release builds may drop non-fatal asserts.

## Charmap and text controls

Supply `--charmap path/to/charmap.txt` or `--target-tree path/to/source`. Without either, the toolkit checks the working directory and its ancestors, then the input artifact's directory and its ancestors. Use `--left-charmap` and `--right-charmap` if the maps differ. `--mode both` falls back to ASCII if no map is discovered; `--mode pokemon` and `gba-text` require one.

The parser accepts preproc declarations with single-quoted UTF-8 characters or escape tokens, named constants, `@` comments outside quotes, and one or more hexadecimal bytes. It preserves every alias for each byte sequence. The codec matches the longest available token; the leading bytes of a token may also be a complete shorter token. The same bytes can signify Latin and Japanese characters, several controls, or both a literal and a control operand. `--prefer latin` (default) favors non-kana glyphs; `--prefer japanese` favors kana; `first` and `last` use declaration order among inline aliases. When the supplied map declares recognizable `{JPN}`/`{ENG}` controls, they switch the preference within a stream initially decoded as `latin` or `japanese`. This is not language detection.

The display format retains layout escapes (`\n`, `\p`, `\l`), names constants as `{CONSTANT}`, and displays unknown bytes as `\xNN`. Longer explicit control aliases win; otherwise common Gen III control families consume their operands where the charmap declares the command. Audio constants (`MUS_…`, `SE_…`) remain encodable but are not interpreted as inline tokens in maps with audio commands. `gba-text encode` takes this display notation, including grouped `{CONST1 CONST2}` aliases. By default it appends nothing; use `--append FF` if wanted. `decode` defaults to stopping at `FF` at a token boundary (`--no-stop` to decode the entire range). `gba-strings` and `gba-tables` default to `00` for ASCII and `FF` for Pokémon text; override either with repeatable `--ascii-terminator` and `--text-terminator` flags. Min/max lengths are payload bytes, excluding the terminator.

## Profiles and limitations

Profiles change candidate discovery, not the decoder:

| Profile | Scanning policy |
| --- | --- |
| `agbcc` | Treat ordinary data as primary, do not infer merged C-string suffixes or scan mapped code pools by default. |
| `gcc` | Expect four-byte starts in an explicit `.str1.4` section; allow pointer-backed suffixes even at unaligned text offsets. Inspect ARM mapping-symbol data pools for pointer words. |
| `clang` | Accept packed byte-aligned strings, including `.str1.1`, and look for suffix pointers and mapped pools. |
| `auto` | Use ELF comments or merge-section metadata when available. Otherwise use generic byte-aligned strings and pointer-backed suffixes; it does not guess a compiler from a raw ROM. |

An ELF link may fold input string sections into ordinary `.rodata`; a stripped image may have no compiler metadata or mapping symbols. The raw scanner does not require these. ELF scanning normally concentrates on file-backed ROM data sections; `--include-code` widens it. `--suffixes` / `--no-suffixes` override profile defaults. An observed interior pointer provides evidence for a suffix, not proof that it was merged by a particular toolchain. No disassembler or relocation analysis is used.

A printable span is not necessarily text: tile graphics, compressed data and Thumb opcodes can also produce convincing bytes. Likewise, a run of three aligned words into decodable strings can be a literal pool or part of a larger struct rather than an array. Treat hits as leads; tighten length/section/range filters and corroborate them with symbols or known references. Heuristic charmap detection needs a run of plausible glyphs, can trim leading zeros or miss control-first and short text, and does not relocate text or disassemble event scripts. `gba-text decode` is the exact-location tool. `gba-refs` matches literal little-endian pointer values; it does not reconstruct computed references. `gba-diff` compares distinct NFC-normalized text (layout/whitespace collapsed) and ordered table text, not placement or binary equivalence. Extraction counts can differ across compilers, modes, and even raw/ELF views of the same build.

## Patch a copy

```sh
gba-patch "$ROM" ./patched.gba --byte 0x080000A0 51 --word 0x200 0x12345678 --dry-run
gba-patch "$ROM" ./patched.gba --bytes 0x200 '01 23 45 67' --range 0x240 0x248 FF
```

Patch options can repeat; they apply in the order given. `--word` writes a 32-bit little-endian integer; `--range START END BYTE` fills `[START, END)`. No writes can extend the input. A real run requires a distinct, non-existing output file and never overwrites the source. If any patch touches the first `0xC0` bytes, the helper recomputes the cartridge header complement at `0xBD` from `0xA0`–`0xBC` after all edits. It does not repair game-internal checksums or validate patched code.

## Library use

```python
from pathlib import Path
from gba_tools.charmap import Charmap
from gba_tools.image import Image
from gba_tools.patch import Patch, patch_file, rom_offset

codec = Charmap.load(Path("charmap.txt"))
image = Image.read(Path("game.elf"))
start = image.resolve(0x083A0000, address=True)
region = image.region_at_offset(start)
text = codec.decode(image.data, start, min(start + 64, region.end), (0xFF,))
print(text.text, image.context(start))

payload = codec.encode(r"Hello\p{PLAYER}!") + b"\xFF"
patch_file(Path("game.gba"), Path("copy.gba"), [Patch(rom_offset(0x083A0000), payload)], dry_run=True)
```

Before replacing actual text, verify that the encoded bytes fit the existing storage and that the addresses refer to the same build. `apply_patches` is the pure in-memory variant. `Scanner.extract`, `Scanner.at`, `pointer_tables`, and `references` are importable without going through the CLI.

## Proof matrix

[Local proof and measured output](proof/REPORT.md) covers an Emerald AGBCC ROM, a fufufu modern GCC test ELF, the unobfuscated fufufu clang ROM/ELF, a full modern GCC Moemon Expansion ROM, and an RFU diagnostic branch ROM. Reproduce on your own local artifacts with `sh proof/run-proof.sh`. Neither ROMs nor ELFs nor game charmaps are shipped in this repository.

## Related

[fufufu’s O-MVLL build guide](https://github.com/ploppoke/pokeemerald-fufufu/blob/main/OBFUSCATION.md) covers build-side obfuscation in selected C translation units only. It does not protect whole-ROM text, and string keys are not secrets. `gba-tools` is the ROM dumping and inspection companion; the current dumpers target unobfuscated ROMs.
