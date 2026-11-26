import struct
import unittest

from gba_tools.analysis import references
from gba_tools.image import Image, ROM_BASE
from gba_tools.strings import Scanner, ScanOptions


def fixture_elf(merge_alignment: int = 4) -> bytes:
    """Synthetic linked ARM ELF with a function, a $d pool and merged text."""
    names = b"\0.text\0.rodata.str1." + str(merge_alignment).encode() + b"\0.symtab\0.strtab\0.shstrtab\0"
    strings = b"\0ThumbFunc\0$t\0$d\0ExampleString\0"
    payload = bytearray(0x480)
    payload[:16] = b"\x7fELF\x01\x01\x01" + bytes(9)
    struct.pack_into("<HHIIIIIHHHHHH", payload, 16, 2, 40, 1, ROM_BASE, 0, 0x300, 0,
                     52, 0, 0, 40, 6, 5)
    target = ROM_BASE + 0x100
    struct.pack_into("<I", payload, 0x104, target + 5)
    rodata = b"SuperSuffix\0" + (b"\0" * 3 if merge_alignment == 1 else b"\0" * 4) + b"Second\0"
    payload[0x120:0x120 + len(rodata)] = rodata
    payload[0x240:0x240 + len(strings)] = strings
    payload[0x280:0x280 + len(names)] = names
    syms = [(b"ThumbFunc", ROM_BASE | 1, 16, 0x12, 1), (b"$t", ROM_BASE, 0, 0, 1),
            (b"$d", ROM_BASE + 4, 0, 0, 1), (b"$t", ROM_BASE + 8, 0, 0, 1),
            (b"ExampleString", target, 12, 0x11, 2)]
    for index, (name, address, size, info, section) in enumerate(syms, 1):
        struct.pack_into("<3IBBH", payload, 0x180 + index * 16, strings.index(name), address,
                         size, info, 0, section)
    sections = [(b".text", 1, 6, ROM_BASE, 0x100, 16, 0, 0, 4, 0),
                (b".rodata", 1, 0x32, target, 0x120, len(rodata), 0, 0, merge_alignment, 1),
                (b".symtab", 2, 0, 0, 0x180, 16 * 6, 4, 1, 4, 16),
                (b".strtab", 3, 0, 0, 0x240, len(strings), 0, 0, 1, 0),
                (b".shstrtab", 3, 0, 0, 0x280, len(names), 0, 0, 1, 0)]
    for index, (name, *values) in enumerate(sections, 1):
        struct.pack_into("<10I", payload, 0x300 + index * 40, names.index(name), *values)
    return bytes(payload)


class ImageTests(unittest.TestCase):
    def test_elf_symbols_sections_pool_and_suffix(self):
        image = Image(fixture_elf())
        self.assertTrue(image.is_elf)
        self.assertEqual(image.sections[2].name, ".rodata.str1.4")
        self.assertEqual(image.resolve(ROM_BASE + 0x105, address=True), 0x125)
        self.assertEqual(image.context(0x125)["symbol"], "ExampleString")
        self.assertEqual(image.context(0x104)["symbol"], "ThumbFunc")
        self.assertEqual([ref.offset for ref in references(image, [ROM_BASE + 0x105], data_only=True)], [0x104])
        scan = Scanner(image)
        self.assertEqual(scan.profile, "gcc")
        self.assertEqual([(hit.text, hit.origin) for hit in scan.extract()],
                         [("SuperSuffix", "scan"), ("Suffix", "suffix-pointer"), ("Second", "scan")])
        agbcc = Scanner(image, options=ScanOptions(profile="agbcc"))
        self.assertNotIn("Suffix", [hit.text for hit in agbcc.extract()])

    def test_clang_pool_allows_byte_alignment(self):
        image = Image(fixture_elf(1))
        scan = Scanner(image)
        self.assertEqual(scan.profile, "clang")
        self.assertIn((0x12F, "Second"), [(hit.offset, hit.text) for hit in scan.extract()])

    def test_malformed_elf_is_not_treated_as_rom(self):
        for malformed in (b"\x7fELF", fixture_elf()[:0x380], b"\x7fELF\x02" + fixture_elf()[5:]):
            with self.subTest(size=len(malformed)), self.assertRaises(ValueError):
                Image(malformed)
        raw = Image(bytes(16))
        self.assertEqual(raw.resolve(ROM_BASE + 15, address=True), 15)
        with self.assertRaises(ValueError):
            raw.resolve(ROM_BASE + 16, address=True)
