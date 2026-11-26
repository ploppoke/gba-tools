import tempfile
from pathlib import Path
import unittest

from gba_tools.charmap import Charmap, discover


MAP = r"""
@ independent fixture, not a game map
' ' = 00
'A' = A0
'あ' = A0
'B' = A1
'C' = A2
'D' = A3
'E' = A4
'F' = A5
'@' = 11 @ comment after quoted delimiter
'\'' = 12
'\\' = 13
'{' = 14
'}' = 15
'é' = 16
'œ' = 17 18
STRING = FD
JPN = FC 15
ENG = FC 16
MULTI = FC 50
MULTI_ALIAS = FC50
WIDE = FC 50 33
PAUSE = FC 08
'\p' = FB
'\l' = FA
'\n' = FE
'$' = FF
"""


class CharmapTests(unittest.TestCase):
    def test_longest_aliases_escapes_and_round_trip(self):
        codec = Charmap.parse(MAP)
        blob = bytes.fromhex("A0A1 A2 FB FA FE 1112 1314 1516 1718 FC5033 FC50 99 FF")
        converted = codec.decode(blob, terminators=(255,))
        self.assertEqual(converted.text, r"ABC\p\l\n@'\\\{\}éœ{WIDE}{MULTI}\x99")
        self.assertEqual(codec.encode(converted.text) + b"\xff", blob)
        self.assertEqual((converted.byte_length, converted.unknown, converted.terminator), (len(blob) - 1, 1, 255))
        self.assertEqual([m.token for m in codec.aliases[b"\xA0"]], ["A", "あ"])
        self.assertEqual(codec.encode("{MULTI_ALIAS WIDE}"), bytes.fromhex("FC50 FC5033"))
        self.assertEqual(Charmap.parse(MAP, "japanese").decode(b"\xA0").text, "あ")
        self.assertEqual(Charmap.parse(MAP, "last").decode(b"\xfc\x50").text, "{MULTI_ALIAS}")
        self.assertEqual(Charmap.parse(MAP, "first").decode(b"\xA0").text, "A")

    def test_terminator_only_at_token_boundaries(self):
        codec = Charmap.parse(MAP)
        payload = bytes.fromhex("A0 FC08 FF A1 FF")
        text = codec.decode(payload, terminators=(255,)).text
        self.assertEqual(text, r"A{PAUSE}\xFFB")
        self.assertEqual(codec.encode(text), payload[:-1])
        self.assertEqual(codec.decode(payload).text, text + "$")

    def test_placeholders_and_language_switches(self):
        codec = Charmap.parse(MAP)
        payload = bytes.fromhex("A0 FC15 A0 FD99 FC16 A0 FF")
        text = codec.decode(payload, terminators=(255,)).text
        self.assertEqual(text, r"A{JPN}あ{STRING}\x99{ENG}A")
        self.assertEqual(codec.encode(text), payload[:-1])

    def test_discovery_and_invalid_declarations(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            map_path = root / "charmap.txt"
            map_path.write_text(MAP, encoding="utf-8")
            self.assertEqual(discover(None, root), map_path)
            self.assertEqual(discover(map_path, root / "elsewhere"), map_path)
            self.assertEqual(Charmap.load(map_path).encode("ABC"), b"\xA0\xA1\xA2")
        for text in ("'x' = 1", "X = 003", "'x' 00", "X = 00\nX = 01"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                Charmap.parse(text)
        with self.assertRaisesRegex(ValueError, "unmapped"):
            Charmap.parse(MAP).encode("{NONSENSE}")
