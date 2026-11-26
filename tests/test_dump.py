from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
import io
import json
from pathlib import Path
import tempfile
import unittest

from gba_tools.charmap import Charmap
from gba_tools.cli import main
from gba_tools.dump import FIELDS, MAX_NAME, MAX_PAYLOAD, MAX_TEXT, string_records, validate_dump, write_records
from gba_tools.image import Image, ROM_BASE
from gba_tools.strings import ScanOptions, Scanner
from tests.test_charmap import MAP
from tests.test_extraction import fixture_rom


class DumpTests(unittest.TestCase):
    def setUp(self):
        self.image = Image(fixture_rom())
        scan = Scanner(self.image, Charmap.parse(MAP), ScanOptions(mode="pokemon", min_length=4))
        self.row, = string_records(scan, scan.extract())

    def serialize(self, rows, format):
        stream = io.StringIO()
        write_records(rows, format, stream)
        return stream.getvalue()

    def test_jsonl_and_tsv_validate(self):
        for format in ("jsonl", "tsv"):
            with self.subTest(format=format):
                serialized = self.serialize([self.row], format)
                self.assertEqual(validate_dump(io.StringIO(serialized), format, artifact=self.image), 1)
        self.assertEqual(self.row["payload_hex"], "A0A1A2FBA3A4A5")
        self.assertEqual(self.row["text"], r"ABC\pDEF")
        self.assertEqual(self.row["terminator"], 255)
        self.assertEqual(self.row["address"], ROM_BASE + self.row["offset"])

    def test_malformed_records(self):
        mutations = {
            "schema_version": True,
            "offset": len(self.image.data),
            "address": ROM_BASE,
            "byte_length": self.row["byte_length"] + 1,
            "terminator": 256,
            "payload_hex": self.row["payload_hex"].lower(),
            "text": r"ABC\xGG",
            "section": ".rodata",
            "charmap_sha256": None,
        }
        for field, value in mutations.items():
            row = self.row | {field: value}
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "line 1:"):
                validate_dump(io.StringIO(self.serialize([row], "jsonl")), "jsonl")
        duplicate = self.serialize([self.row], "jsonl").replace('"schema_version":1', '"schema_version":1,"schema_version":1')
        with self.assertRaisesRegex(ValueError, "duplicate JSON member"):
            validate_dump(io.StringIO(duplicate), "jsonl")
        with self.assertRaisesRegex(ValueError, "TSV column header"):
            validate_dump(io.StringIO("encoding\ttext\n"), "tsv")
        malformed_tsv = self.serialize([self.row], "tsv").replace("\n1\t", "\n01\t", 1)
        with self.assertRaisesRegex(ValueError, "decimal integer"):
            validate_dump(io.StringIO(malformed_tsv), "tsv")
        serialized = self.serialize([self.row | {"terminator": 0}], "jsonl")
        with self.assertRaisesRegex(ValueError, "artifact payload or terminator"):
            validate_dump(io.StringIO(serialized), "jsonl", artifact=self.image)

    def test_ascii_wire_escapes(self):
        scan = Scanner(Image(b"Line\n\\n\t\0"), options=ScanOptions(mode="ascii", profile="agbcc"))
        row, = string_records(scan, scan.extract())
        self.assertEqual(row["text"], r"Line\n\\n\t")
        self.assertEqual(row["payload_hex"], "4C696E650A5C6E09")
        self.assertIsNone(row["charmap_sha256"])

    def test_schema_widths_match_validator(self):
        schema_path = Path(__file__).resolve().parents[1] / "docs" / "string-record-v1.schema.json"
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        self.assertEqual(schema["required"], list(FIELDS))
        self.assertEqual(schema["properties"]["byte_length"]["maximum"], MAX_PAYLOAD)
        self.assertEqual(schema["properties"]["text"]["maxLength"], MAX_TEXT)
        self.assertEqual(schema["$defs"]["name"]["maxLength"], MAX_NAME)

    def test_cli_validates_exact_artifact_and_charmap(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            rom, table, dump = (directory / name for name in ("demo.gba", "charmap.txt", "dump.jsonl"))
            rom.write_bytes(self.image.data)
            map_bytes = b"\xef\xbb\xbf" + MAP.replace("\n", "\r\n").encode("utf-8")
            table.write_bytes(map_bytes)
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main(["strings", str(rom), "--charmap", str(table), "--mode", "pokemon",
                                       "--min-length", "4", "--format", "jsonl"]), 0)
            dump.write_text(out.getvalue(), encoding="utf-8")
            row = json.loads(out.getvalue())
            self.assertEqual(row["charmap_sha256"], sha256(map_bytes).hexdigest())
            command = ["text", "validate", str(dump), "--artifact", str(rom), "--charmap", str(table)]
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main(command), 0)
            self.assertEqual(out.getvalue(), "valid v1 records: 1\n")
            dump.write_text(self.serialize([row | {"text": "invalid"}], "jsonl"), encoding="utf-8")
            with redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as result:
                main(command)
            self.assertEqual(result.exception.code, 2)
            self.assertIn("charmap rendering", err.getvalue())
            table.write_bytes(map_bytes + b"\r\n")
            with redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
                main(command)
            self.assertIn("charmap SHA-256", err.getvalue())
