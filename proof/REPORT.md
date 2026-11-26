# Local extraction proof

The proof matrix exercises the same toolkit on an Emerald AGBCC ROM, a fufufu Wonderful GCC test ELF, a plain fufufu clang ROM and matching ELF, a full Moemon Expansion devkitARM GCC ROM, and a clang RFU diagnostic ROM. No build artifacts were downloaded or copied into the repository. The write-path check modifies only a temporary ROM copy and checks the resulting GBA header complement.

Run from the toolkit checkout:

```sh
python3 -m unittest discover
POKE_ROOT=.. sh proof/run-proof.sh
```

The tests passed on Python 3.10 and 3.15. The script uses the adjacent checkout layout by default; `PYTHON`, `POKE_ROOT`, `EMERALD_TREE`, `FUFUFU_TREE`, `MOEMON_TREE`, `RFU_TREE`, `AGBCC_ROM`, `GCC_ELF`, `CLANG_ROM`, `CLANG_ELF`, `MOEMON_ROM`, and `RFU_ROM` can override it. Sample offsets and the selected table are tied to these specific builds.

## String scan counts

The commands below are equivalent to the count stage of the script. Each row uses the charmap from its own source tree and the default 5–512 payload-byte bounds.

```sh
GCC=../fufufu/pokegccref-test.elf
CLANG=../fufufu/build/omvll-merge.uMmfog/plain/pokeemerald
python3 -m gba_tools strings ../emerald/pokeemerald.gba --target-tree ../emerald --profile agbcc --count
python3 -m gba_tools strings "$GCC" --target-tree ../fufufu --profile gcc --count
python3 -m gba_tools strings "$CLANG.gba" --target-tree ../fufufu --profile clang --count
python3 -m gba_tools strings ../Moemon_Expansion/pokeemerald.gba --target-tree ../Moemon_Expansion --profile gcc --count
python3 -m gba_tools strings ../fufufu-rfu-diag.EhfCeyEX/pokediag.gba --target-tree ../fufufu-rfu-diag.EhfCeyEX --profile clang --count
```

| Local artifact | Profile | ASCII | Pokémon | Total |
| --- | --- | ---: | ---: | ---: |
| `emerald/pokeemerald.gba` | `agbcc` | 10,422 | 73,048 | 83,470 |
| `fufufu/pokegccref-test.elf` | `gcc` | 5,570 | 65,695 | 71,265 |
| `fufufu/build/omvll-merge.uMmfog/plain/pokeemerald.gba` | `clang` | 9,181 | 157,322 | 166,503 |
| `Moemon_Expansion/pokeemerald.gba` | `gcc` | 10,499 | 84,596 | 95,095 |
| `fufufu-rfu-diag.EhfCeyEX/pokediag.gba` | `clang` | 9,172 | 157,343 | 166,515 |

These are candidate counts, not a census of game dialogue. In particular, raw scans have no section flags or symbols to distinguish graphics, code or other binary data. The Emerald checkout has the AGBCC compiler and corresponding ELF/map. The fufufu test build has a `.toolchain-gcc` stamp; the clang build uses the unobfuscated `plain` artifact, not its O-MVLL sibling. The Moemon ROM is from `upgrade/rhh-1.16.2` (`7e236a12ec`, devkitARM GCC 16.1.0). The RFU image is from the clang diagnostic build.

<details>
<summary>Input SHA-256 fingerprints (paths relative to the source-tree parent)</summary>

```text
a9dec84dfe7f62ab2220bafaef7479da0929d066ece16a6885f6226db19085af  emerald/pokeemerald.gba
ce1cd23a9a0b750731b27f3233ed14eacb110a6cceac22a1b340a2a915435c04  fufufu/pokegccref-test.elf
6ac70bc26ced8ceedcd0d0adb6fdff1b71d8b8db078a560006e007b7eb76d9b4  fufufu/build/omvll-merge.uMmfog/plain/pokeemerald.gba
2c083dab421048a078dfbc981a726c86fb149d7e45205970baa78fed958cb771  fufufu/build/omvll-merge.uMmfog/plain/pokeemerald.elf
41fca4d5776352568888da85bdcf9a1aac9da47a78cf677e8a58f8933996266e  Moemon_Expansion/pokeemerald.gba
bdeb7360f640bb55af766e7e7b369a8ada58d6f62f233ba4fa178ffd7ca617dd  fufufu-rfu-diag.EhfCeyEX/pokediag.gba
```

</details>

## Game text across AGBCC, GCC and clang

```console
$ python3 -m gba_tools text decode ../emerald/pokeemerald.gba 0x082ee308 --target-tree ../emerald --length 32
{STR_VAR_1} has contacted you.{PAUSE}\x3C
$ python3 -m gba_tools strings ../emerald/pokeemerald.gba --mode pokemon --profile agbcc --target-tree ../emerald --start 0x5eb960 --end 0x5eb980 --limit 1
0x005EB960 0x085EB960 [pokemon] Continue BOX operations?
$ python3 -m gba_tools text decode "$GCC" 0x08444050 --target-tree ../fufufu --length 32
{PLAY_SE}\x11\x00{B_LINK_OPPONENT1_NAME} fled!
$ python3 -m gba_tools strings "$GCC" --mode pokemon --profile gcc --target-tree ../fufufu --start 0x39bfa2 --end 0x39bfd0 --limit 1
0x0039BFA2 0x0839AFA2 .rodata.compound_string sCompoundString_c415e50315dbb1ad [pokemon] Options ID: {STR_VAR_2}
$ python3 -m gba_tools strings "$CLANG.gba" --mode pokemon --profile clang --target-tree ../fufufu --start 0x3adf91 --end 0x3adfb0 --limit 1
0x003ADF91 0x083ADF91 [pokemon] Expansion Version
$ python3 -m gba_tools text decode "$CLANG.gba" 0x083bca27 --target-tree ../fufufu --length 32
{PKMN} Box Link
$ python3 -m gba_tools text decode "$CLANG.gba" 0x083a54e6 --target-tree ../fufufu --length 5
{PLAYER}.\p
$ python3 -m gba_tools text encode 'Round 1' --target-tree ../fufufu --append FF
CC E3 E9 E2 D8 00 A2 FF
```

`gba-text dump --target-tree ../fufufu --aliases-only --limit 3` shows, for example, `01` with aliases `À`, `あ`, `{NAME_MOM}`, and `{WHITE}`; Latin preference displays `À`. The parser loaded 1,094 declarations into 973 byte sequences, 98 of which have multiple declarations.

The same `FD 01 AD FB FF` tail appears at GCC ELF file offset `0x38A597` and clang ROM offset `0x3A54E6`. `{PLAYER}` is the chosen alias for `FD 01`, not a claim about the originating renderer. The short excerpts above exercise real data arrays and are covered by the [round-trip tests](../tests/test_game_strings.py).

The GCC sample with `{STR_VAR_2}` also survives a versioned dump round trip:

```console
$ python3 -m gba_tools strings "$GCC" --profile gcc --mode pokemon --target-tree ../fufufu --start 0x39bfa2 --end 0x39bfd0 --limit 1 --format jsonl |
> python3 -m gba_tools text validate - --artifact "$GCC" --charmap ../fufufu/charmap.txt
valid v1 records: 1
```

### Separate ASCII checks

These identify an ASCII build label and an include path, not game dialogue. A missing non-fatal assert diagnostic in a release build is not evidence that game text is hidden.

```console
$ python3 -m gba_tools strings ../emerald/pokeemerald.gba --mode ascii --profile agbcc --match 'pokemon emerald version' --start 0x100 --end 0x125 --limit 1
0x00000108 0x08000108 [ascii] pokemon emerald version
$ python3 -m gba_tools strings "$GCC" --mode ascii --profile gcc --no-suffixes --match 'include/move.h' --limit 1
0x003FCF48 0x083FBF48 .rodata [ascii] include/move.h
```

## One actual pointer table and its references

```console
$ python3 -m gba_tools tables "$CLANG.elf" --target-tree ../fufufu --profile clang --start 0x084433cc --end 0x084433dc --limit 1
0x004443CC 0x084433CC .rodata gRoundsStringTable (4 entries)
     0 0x084433CC → 0x083AAA2E  Round 1
     1 0x084433D0 → 0x083AAA36  Round 2
     2 0x084433D4 → 0x083AAA3E  Semifinal
     3 0x084433D8 → 0x083AAA48  Final
$ python3 -m gba_tools refs "$CLANG.elf" 0x084433cc --data-only --limit 3
0x00071728 0x08070728 .text BufferDomeRoundText → 0x084433CC
0x00071764 0x08070764 .text BufferDomeOpponentName → 0x084433CC
$ python3 -m gba_tools syms "$CLANG.elf" --symbols --match gRoundsStringTable --limit 1
kind,name,type,address,size,section,index,offset,flags,alignment,link,info,entry_size,binding,visibility
symbol,gRoundsStringTable,1,138687436,16,.rodata,8,,,,,,,1,0
```

The two literal references were found within ARM mapping-symbol data ranges in `.text`, even with instruction bytes excluded. The table's ELF file offset `0x4443CC` is distinct from the raw ROM offset `0x4433CC`. Not every other group of adjacent text pointers has a named array behind it; similar patterns can occur in pools or structs.

## GCC vs. clang ELF comparison

```console
$ python3 -m gba_tools diff "$GCC" "$CLANG.elf" --target-tree ../fufufu --left-profile gcc --right-profile clang --min-length 8 --max-length 48 --samples 1 --entry-samples 3
strings: 47742 → 110009 hits; 42932 → 105907 distinct; −7997 +70972 =34935
  removed: "ËÁÂ Œ"
  added: "Xpì Ô"
  common: "P ÈÀH"
tables: 1661 → 852 hits; 1494 → 784 distinct; −1187 +477 =307
  removed: {"count": 4, "entries": ["Â î Ê î", "î Ç î", "À î È î"]}
  added: {"count": 6, "entries": ["Â î Ê î", "î Ç î", "À î È î"]}
  common: {"count": 3, "entries": ["À ÀF", "À ÀV", "À Àl"]}
```

These are different build variants even though both inputs are ELFs: the GCC artifact is a test image, while the clang artifact is the plain game build. Differences are not compiler-only. The nonsensical samples above are real heuristic hits and illustrate why a candidate count should not be treated as a change count for game text.

## Patch proof (no in-place writes)

The script allocates `$WORK` with `mktemp -d`, asserts the dry run did not create the output, and removes the temporary copy when done. In the transcript the temporary directory is abbreviated.

```console
$ python3 -m gba_tools patch "$CLANG.gba" "$WORK/copy.gba" --byte 0x080000a0 51 --dry-run
0xa0..0xa1: 1 byte(s)
header complement: 0x71
would write 33554432 bytes to $WORK/copy.gba
$ python3 -m gba_tools patch "$CLANG.gba" "$WORK/copy.gba" --byte 0x080000a0 51
0xa0..0xa1: 1 byte(s)
header complement: 0x71
wrote 33554432 bytes to $WORK/copy.gba
$ python3 -m gba_tools info "$WORK/copy.gba"
format: ROM
file_size: 33554432
title: QOKEMON EMER
game_code: BPEE
maker_code: 01
version: 0
header_complement: 113
header_complement_valid: True
```
