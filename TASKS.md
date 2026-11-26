# Tasks

## Harden game-string format and dump schema

- [x] Specify v1 record fields, provenance, widths, EOS and controls in [STRING_FORMAT.md](docs/STRING_FORMAT.md).
- [x] Emit canonical JSONL/TSV and reject malformed records with `gba-text validate`.
- [x] Round-trip short AGBCC, GCC and clang excerpts; cover unknown and truncated tokens, repeated controls, and scanner boundaries.

Remaining ambiguities:

- Field, battle and UI renderers can give the same `FD` bytes different meanings. The dump preserves bytes but does not select a renderer.
- A hack can add an undocumented `FC` opcode/arity or use `00` as both padding and an in-band space. Recover exact boundaries from source, symbols or pointers when available.
