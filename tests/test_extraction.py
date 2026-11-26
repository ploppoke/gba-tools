import struct
import unittest

from gba_tools.analysis import compare, normalize, pointer_tables, references
from gba_tools.charmap import Charmap
from gba_tools.image import Image, ROM_BASE
from gba_tools.strings import Scanner, ScanOptions
from tests.test_charmap import MAP


def fixture_rom(last: bytes = b"Gamma") -> bytes:
    data = bytearray(0x160)
    struct.pack_into("<4I", data, 0x20, ROM_BASE + 0x100, ROM_BASE + 0x110,
                     ROM_BASE + 0x120, ROM_BASE + 0x150)
    struct.pack_into("<I", data, 0x45, ROM_BASE + 0x20)
    for offset, text in ((0x100, b"Alpha"), (0x110, b"Beta"), (0x120, last)):
        data[offset:offset + len(text)] = text
    payload = bytes.fromhex("A0 A1 A2 FB A3 A4 A5 FF")
    data[0x130:0x130 + len(payload)] = payload
    return bytes(data)


class ExtractionTests(unittest.TestCase):
    def setUp(self):
        self.codec = Charmap.parse(MAP)
        self.image = Image(fixture_rom())
        self.options = ScanOptions(min_length=4)
        self.scan = Scanner(self.image, self.codec, self.options)

    def test_ascii_and_charmap_hits_raw(self):
        hits = [(hit.offset, hit.encoding, hit.text) for hit in self.scan.extract()]
        self.assertIn((0x100, "ascii", "Alpha"), hits)
        self.assertIn((0x130, "pokemon", r"ABC\pDEF"), hits)
        alt = Scanner(Image(b"\x00ABCD~"), options=ScanOptions(min_length=4, max_length=4, ascii_terminators=(0x7E,)))
        self.assertEqual([hit.text for hit in alt.extract()], ["ABCD"])

    def test_pointer_tables_and_references(self):
        tables = list(pointer_tables(self.scan))
        self.assertEqual([(table.offset, len(table.entries)) for table in tables], [(0x20, 3)])
        self.assertEqual([entry.target.text for entry in tables[0].entries], ["Alpha", "Beta", "Gamma"])
        record = tables[0].record(self.image)
        self.assertEqual(record["address"], ROM_BASE + 0x20)
        self.assertEqual(record["entries"][2]["pointer"], ROM_BASE + 0x120)
        self.assertEqual([ref.offset for ref in references(self.image, [ROM_BASE + 0x100])], [0x20])
        self.assertEqual(list(references(self.image, [ROM_BASE + 0x20])), [])
        self.assertEqual([ref.offset for ref in references(self.image, [ROM_BASE + 0x20], unaligned=True)], [0x45])

    def test_diff_strings_and_tables(self):
        report = compare(self.scan, Scanner(Image(fixture_rom(b"Delta")), self.codec, self.options))
        self.assertEqual(report["strings"]["added_samples"], ["Delta"])
        self.assertEqual(report["strings"]["removed_samples"], ["Gamma"])
        self.assertEqual(report["tables"]["added_samples"], [("Alpha", "Beta", "Delta")])
        self.assertEqual(report["tables"]["common_count"], 0)
        self.assertEqual(normalize(" Cafe\u0301  two\\l lines "), "Café two lines")
