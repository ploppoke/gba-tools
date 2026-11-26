#!/bin/sh
# From any cwd: sh proof/run-proof.sh. Reads local artifacts; only writes a temporary ROM copy.
set -eu
cd "$(dirname "$0")/.."

PYTHON=${PYTHON:-python3}
POKE_ROOT=${POKE_ROOT:-..}
EMERALD_TREE=${EMERALD_TREE:-$POKE_ROOT/emerald}
FUFUFU_TREE=${FUFUFU_TREE:-$POKE_ROOT/fufufu}
MOEMON_TREE=${MOEMON_TREE:-$POKE_ROOT/Moemon_Expansion}
RFU_TREE=${RFU_TREE:-$POKE_ROOT/fufufu-rfu-diag.EhfCeyEX}
AGBCC_ROM=${AGBCC_ROM:-$EMERALD_TREE/pokeemerald.gba}
GCC_ELF=${GCC_ELF:-$FUFUFU_TREE/pokegccref-test.elf}
CLANG_ROM=${CLANG_ROM:-$FUFUFU_TREE/build/omvll-merge.uMmfog/plain/pokeemerald.gba}
CLANG_ELF=${CLANG_ELF:-${CLANG_ROM%.gba}.elf}
MOEMON_ROM=${MOEMON_ROM:-$MOEMON_TREE/pokeemerald.gba}
RFU_ROM=${RFU_ROM:-$RFU_TREE/pokediag.gba}

command_print() {
    printf '$ python -m gba_tools'
    for arg do printf ' [%s]' "$arg"; done
    printf '\n'
    "$PYTHON" -m gba_tools "$@"
}
count() {
    label=$1; artifact=$2; tree=$3; profile=$4
    printf '\n== %s ==\n' "$label"
    command_print strings "$artifact" --target-tree "$tree" --profile "$profile" --count
}

count 'Emerald / AGBCC' "$AGBCC_ROM" "$EMERALD_TREE" agbcc
count 'fufufu GCC test ELF' "$GCC_ELF" "$FUFUFU_TREE" gcc
count 'fufufu clang plain' "$CLANG_ROM" "$FUFUFU_TREE" clang
count 'Moemon Expansion / GCC' "$MOEMON_ROM" "$MOEMON_TREE" gcc
count 'RFU diagnostic branch / clang' "$RFU_ROM" "$RFU_TREE" clang

printf '\n== Short charmap samples ==\n'
command_print text decode "$AGBCC_ROM" 0x082ee308 --target-tree "$EMERALD_TREE" --length 32
command_print strings "$AGBCC_ROM" --mode pokemon --profile agbcc --target-tree "$EMERALD_TREE" --start 0x5eb960 --end 0x5eb980 --limit 1
command_print text decode "$GCC_ELF" 0x08444050 --target-tree "$FUFUFU_TREE" --length 32
command_print strings "$GCC_ELF" --mode pokemon --profile gcc --target-tree "$FUFUFU_TREE" --start 0x39bfa2 --end 0x39bfd0 --limit 1
command_print strings "$CLANG_ROM" --mode pokemon --profile clang --target-tree "$FUFUFU_TREE" --start 0x3adf91 --end 0x3adfb0 --limit 1
command_print text decode "$CLANG_ROM" 0x083bca27 --target-tree "$FUFUFU_TREE" --length 32
command_print text decode "$CLANG_ROM" 0x083a54e6 --target-tree "$FUFUFU_TREE" --length 5
command_print text encode 'Round 1' --target-tree "$FUFUFU_TREE" --append FF

printf '\n== Separate ASCII checks ==\n'
command_print strings "$AGBCC_ROM" --mode ascii --profile agbcc --match 'pokemon emerald version' --start 0x100 --end 0x125 --limit 1
command_print strings "$GCC_ELF" --mode ascii --profile gcc --no-suffixes --match 'include/move.h' --limit 1

printf '\n== Pointer table and references in clang ELF ==\n'
command_print tables "$CLANG_ELF" --target-tree "$FUFUFU_TREE" --profile clang --start 0x084433cc --end 0x084433dc --limit 1
command_print refs "$CLANG_ELF" 0x084433cc --data-only --limit 3
command_print syms "$CLANG_ELF" --symbols --match gRoundsStringTable --limit 1

printf '\n== GCC test ELF vs clang plain ELF ==\n'
command_print diff "$GCC_ELF" "$CLANG_ELF" --target-tree "$FUFUFU_TREE" --left-profile gcc --right-profile clang --min-length 8 --max-length 48 --samples 1 --entry-samples 3

printf '\n== Patch to a new temporary ROM ==\n'
WORK=$(mktemp -d "${TMPDIR:-/tmp}/gba-tools-proof.XXXXXXXX")
trap 'rm -rf "$WORK"' EXIT HUP INT TERM
command_print patch "$CLANG_ROM" "$WORK/copy.gba" --byte 0x080000a0 51 --dry-run
test ! -e "$WORK/copy.gba"
command_print patch "$CLANG_ROM" "$WORK/copy.gba" --byte 0x080000a0 51
command_print info "$WORK/copy.gba"
