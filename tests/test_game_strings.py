import random
from string import ascii_lowercase, ascii_uppercase
import unittest

from gba_tools.charmap import Charmap
from gba_tools.image import Image
from gba_tools.strings import Scanner, ScanOptions


GLYPHS = {
    **dict(zip(ascii_uppercase, range(0xBB, 0xD5))),
    **dict(zip(ascii_lowercase, range(0xD5, 0xEF))),
    " ": 0, "À": 1, "あ": 1, "!": 0xAB, ".": 0xAD,
}
GAME_MAP = "\n".join(f"'{glyph}' = {value:02X}" for glyph, value in GLYPHS.items()) + r"""
PK = 53
PKMN = 53 54
COLOR = FC 01
COLOR_HIGHLIGHT_SHADOW = FC 04
PAUSE = FC 08
PLAY_SE = FC 10
JPN = FC 15
ENG = FC 16
SPEAKER = FC 19
TEXT_COLORS = FC 1C
STRING = FD
PLAYER = FD 01
B_BUFF2 = FD 01
STR_VAR_1 = FD 02
B_LINK_OPPONENT1_NAME = FD 20
'\l' = FA
'\p' = FB
'\n' = FE
"""

# File offsets in the artifacts fingerprinted in proof/REPORT.md.
EXCERPTS = (
    ("Emerald AGBCC ROM", 0x2EE308, "FD02 00 DCD5E7 00 D7E3E2E8D5D7E8D9D8 00 EDE3E9AD FC083C FF",
     r"{STR_VAR_1} has contacted you.{PAUSE}\x3C"),
    ("fufufu GCC ELF", 0x445050, "FC101100 FD20 00 DAE0D9D8AB FF",
     r"{PLAY_SE}\x11\x00{B_LINK_OPPONENT1_NAME} fled!"),
    ("fufufu GCC ELF", 0x38A597, "FD01 AD FB FF", r"{PLAYER}.\p"),
    ("fufufu clang ROM", 0x3BCA27, "5354 00 BCE3EC 00 C6DDE2DF FF", "{PKMN} Box Link"),
    ("fufufu clang ROM", 0x3A54E6, "FD01 AD FB FF", r"{PLAYER}.\p"),
)


class GameStringTests(unittest.TestCase):
    def setUp(self):
        self.codec = Charmap.parse(GAME_MAP)

    def test_rom_excerpts(self):
        for source, offset, raw, text in EXCERPTS:
            with self.subTest(source=source, offset=hex(offset)):
                data = bytes.fromhex(raw)
                decoded = self.codec.decode(data, terminators=(0xFF,))
                self.assertEqual(decoded.text, text)
                self.assertEqual(decoded.byte_length, len(data) - 1)
                self.assertEqual(decoded.terminator, 0xFF)
                self.assertFalse(decoded.truncated)
                self.assertEqual(self.codec.encode(text) + b"\xFF", data)

    def test_switches_aliases_and_operand_widths(self):
        data = bytes.fromhex("01 FC15 01 FC16 01 FC01 FF FC04 010203 FC19 0A FC1C 0D0EFF FD01 FA FB FE FF")
        result = self.codec.decode(data, terminators=(0xFF,))
        self.assertEqual(result.text, r"À{JPN}あ{ENG}À{COLOR}\xFF{COLOR_HIGHLIGHT_SHADOW}\x01\x02\x03"
                         r"{SPEAKER}\x0A{TEXT_COLORS}\x0D\x0E\xFF{PLAYER}\l\p\n")
        self.assertEqual(self.codec.encode(result.text), data[:-1])
        self.assertEqual([m.token for m in self.codec.aliases[b"\xFD\x01"]], ["{PLAYER}", "{B_BUFF2}"])

    def test_truncation_does_not_read_beyond_requested_range(self):
        data = bytes.fromhex("FC04 FF 00 FF FD 01 FF")
        for end, truncated in [(0, False), (1, True), (2, True), (3, True), (4, True),
                               (5, False), (6, True), (7, False), (8, False)]:
            with self.subTest(end=end):
                result = self.codec.decode(data, end=end, terminators=(0xFF,))
                self.assertEqual(result.truncated, truncated)
                self.assertEqual(result.terminator, 0xFF if end == 8 else None)
                self.assertEqual(self.codec.encode(result.text), data[:result.byte_length])

    def test_repeated_controls_and_scanner_boundary(self):
        text = r"Foe{COLOR_HIGHLIGHT_SHADOW}\xFF\x00\xFF{COLOR_HIGHLIGHT_SHADOW}\xFF\x00\xFF run"
        payload = self.codec.encode(text)
        image = Image(b"\x99" + payload + b"\xFF\0\0")
        for max_length, end, expected in ((len(payload) - 1, len(payload) + 2, []),
                                           (len(payload), len(payload) + 1, []),
                                           (len(payload), len(payload) + 2, [(1, text)])):
            with self.subTest(max_length=max_length, end=end):
                options = ScanOptions(mode="pokemon", max_length=max_length, start=1, end=end)
                self.assertEqual([(hit.offset, hit.text) for hit in Scanner(image, self.codec, options).extract()], expected)

    def test_byte_round_trip_fuzz(self):
        random_bytes = random.Random(0xBA)
        for case in range(256):
            payload = bytes(random_bytes.randrange(256) for _ in range(case % 32))
            with self.subTest(case=case):
                result = self.codec.decode(payload)
                self.assertEqual(result.byte_length, len(payload))
                self.assertEqual(self.codec.encode(result.text), payload)
