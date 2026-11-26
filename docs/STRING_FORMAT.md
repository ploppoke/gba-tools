# Game strings and dumps (v1)

Gen III game text is usually a charmap-encoded byte array, sometimes reached through a pointer table. It is not an ASCII C string. ASCII paths, logs, and assert diagnostics are a separate class of hit; release builds may omit non-fatal asserts without removing game text.

## Bytes and notation

A charmap is UTF-8, one `key = HH [HH ...]` declaration per line. Keys are single-quoted glyphs (e.g. `'é'`, `'\''`, `'\\'`), quoted escapes (`'\p'`), or identifiers (`PKMN`). Each `HH` is two hexadecimal digits; adjacent pairs are also accepted. An unquoted `@` starts a comment. A key cannot be redeclared; different keys may alias the same bytes. Use the charmap from the exact build, not one from a similarly named game.

| Mode | Payload | Default terminator |
| --- | --- | --- |
| `ascii` | `20`–`7E`, tab `09`, LF `0A`, CR `0D`; dump text escapes backslash, tab, LF and CR as `\\`, `\t`, `\n`, `\r` | `00` |
| `pokemon` | Longest charmap token wins; `\xNN` gives a raw byte, `{NAME}` a named constant. Escaped braces `\{` and `\}` are literal. | `FF` |

`FA`, `FB`, and `FE` normally render as `\l` (scroll), `\p` (paragraph), and `\n` (newline), when so declared. A terminator ends the record only at a token boundary. An `FF` inside a recognized control's operands is not EOS. `00` can be a space or a control operand in Pokémon text. Neither trailing alignment bytes nor padding after EOS are in the record; a heuristic scan can also trim leading `00`. Decode an exact location to retain those leading bytes.

### Gen III controls

Opcodes below are the conventional bytes of the named commands. The codec uses operand widths only when the relevant command is declared in the map; a longer declared token such as `{TALL_PLUS}` takes precedence.

| Prefix | Bytes after the prefix | Examples |
| --- | ---: | --- |
| `FC 01`–`03` | 1 | `COLOR`, `HIGHLIGHT`, `SHADOW` |
| `FC 04`, `FC 1C` | 3 | `COLOR_HIGHLIGHT_SHADOW`, `TEXT_COLORS` |
| `FC 05`, `06`, `08`, `0C`–`0E`, `11`–`14`, `19`–`1B` | 1 | palette/font, pause, shift, spacing, speaker (`19`), accent/background |
| `FC 0B`, `FC 10` | 2 | `PLAY_BGM`, `PLAY_SE`; little-endian sound ID |
| `FC 15`, `FC 16` | 0 | `JPN`, `ENG`; change display preference when starting with `latin` or `japanese` |
| `FD` | 1 | `FD 01` can be `{PLAYER}` or a battle placeholder alias; declared two-byte names take precedence over `{STRING}\xNN` |

Operand bytes without a longer named form render as `\xNN`. Unknown bytes render the same way; the decoder does not infer the arity of unknown opcodes. `gba-text decode --json` reports `truncated: true` for an incomplete known token/control at the end of the range, and `terminator: null` when none was consumed. A dump record requires a complete terminated payload. Audio constants (`MUS_…`/`SE_…`) remain encodable but aren't matched as inline tokens in maps with audio commands.

Alias preference is deterministic: `latin` favors non-kana glyphs, `japanese` prefers kana, and `first`/`last` select by declaration order. `01` can be `À`, `あ`, or a named operand in the same map. No renderer or script context is inferred. Re-encoding text can retain the bytes without recovering the original alias spelling. Use `payload_hex` plus `terminator` for exact bytes, not rendered text alone: the original boundaries, context-dependent meaning, and padding cannot be recovered from display text.

## Record and validation

Each JSONL line is one UTF-8 object conforming to [`string-record-v1.schema.json`](string-record-v1.schema.json). TSV uses the same fields in the order listed below, with an exact header, tab separation, standard CSV double-quote escaping, decimal integers, and empty fields for null. JSON uses `null`. No unknown or duplicate fields are allowed. Human output and the JSON array from `--format json` are not v1 dumps.

| Fields in TSV column order | Meaning and bounds |
| --- | --- |
| `schema_version` | `1` |
| `artifact_sha256`, `artifact_size`, `container`, `profile` | Exact image SHA-256 (64 lowercase hex), file size in bytes (positive uint32), `rom`/`elf`, effective scanner profile |
| `charmap_sha256`, `preference` | Exact charmap SHA-256 and initial alias preference; both null for ASCII |
| `offset`, `address`, `section`, `symbol` | UInt32 file offset, first ROM-window address `0x08000000`–`0x09FFFFFF`, optional section/symbol (up to 4,096 characters each). Raw ROM has `address = 0x08000000 + offset` and null names; ELF file offsets are not ROM offsets. |
| `encoding`, `byte_length`, `terminator` | `ascii`/`pokemon`, 1–65,535 payload bytes excluding EOS, one byte `0`–`255` (custom terminators allowed) |
| `payload_hex`, `text`, `origin` | Two uppercase hex digits per payload byte; escaped text (up to 262,144 characters); `scan`, `pointer`, or ASCII `suffix-pointer` |

```sh
gba-strings "$ROM" --mode pokemon --charmap "$CHARMAP" --format jsonl > strings.jsonl
gba-text validate strings.jsonl --artifact "$ROM" --charmap "$CHARMAP"
```

Use `--format tsv` with a `.tsv` filename for the same record layout. Validation checks structure, lengths, and bounds; `--artifact` also checks provenance, mapping, payload and EOS, while `--charmap` checks the hash and replays Pokémon rendering. Invalid records report a line number and exit nonzero. Validation does not prove a candidate is in-game text.

## Regression excerpts

The [proof report](../proof/REPORT.md) gives commands and fingerprints. The [tests](../tests/test_game_strings.py) cover real short excerpts from AGBCC (`FD 02` and `FC 08 3C`), GCC (`FC 10 11 00` and `FD 20`), and clang (`53 54` as `{PKMN}`, plus the shared `FD 01`/`FB` tail). Separate synthetic cases exercise `FC 04`, `FC 19`, `FC 1C`, language switching, truncation and raw operand bytes.
