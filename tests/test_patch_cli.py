from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

from gba_tools.cli import main
from gba_tools.image import ROM_BASE
from gba_tools.patch import Patch, apply_patches, header_complement, patch_file
from tests.test_image import fixture_elf


class PatchTests(unittest.TestCase):
    def test_order_word_range_and_header(self):
        rom = bytes(0x200)
        patched, fixed = apply_patches(rom, [Patch(0xA0, b"T"), Patch.word(0xC0, 0x01234567),
                                            Patch.fill(0xC3, 0xC5, 0xAA)])
        self.assertTrue(fixed)
        self.assertEqual(patched[0xC0:0xC5], bytes.fromhex("674523aaaa"))
        self.assertEqual(patched[0xBD], (-ord("T") - 0x19) & 0xFF)
        self.assertEqual(patched[0xBD], header_complement(patched))
        self.assertEqual(rom, bytes(len(patched)))
        for patch in (Patch(-1, b"x"), Patch(0x200, b"x"), Patch.fill(0xD0, 0xC0, 0)):
            with self.assertRaises(ValueError):
                apply_patches(rom, [patch])

    def test_dry_run_and_copy_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, dest = Path(tmp) / "in.gba", Path(tmp) / "out.gba"
            source.write_bytes(bytes(0x200))
            arguments = ["patch", str(source), str(dest), "--byte", hex(ROM_BASE + 0xA0), "58",
                         "--word", "0xc0", "0x11223344", "--range", "0xc1", "0xc3", "aa"]
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main(arguments + ["--dry-run"]), 0)
            self.assertIn("would write", out.getvalue())
            self.assertFalse(dest.exists())
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(arguments), 0)
            self.assertEqual(source.read_bytes(), bytes(0x200))
            self.assertEqual(dest.read_bytes()[0xC0:0xC4], bytes.fromhex("44aaaa11"))
            with self.assertRaises(FileExistsError):
                patch_file(source, dest, [Patch(0xA0, b"X")])
            with self.assertRaises(ValueError):
                patch_file(source, source, [Patch(0xA0, b"X")], dry_run=True)


class CliTests(unittest.TestCase):
    def test_usage_for_every_command(self):
        for command in ("strings", "text", "tables", "refs", "syms", "diff", "info", "patch"):
            with self.subTest(command=command), redirect_stdout(io.StringIO()) as out:
                with self.assertRaises(SystemExit) as result:
                    main([command, "--help"])
                self.assertEqual(result.exception.code, 0)
                self.assertIn("usage:", out.getvalue())

    def test_json_and_invalid_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "build.elf"
            path.write_bytes(fixture_elf())
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main(["syms", str(path), "--sections", "--json", "--match", "rodata"]), 0)
            self.assertEqual(json.loads(out.getvalue())[0]["name"], ".rodata.str1.4")
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main(["strings", str(path), "--mode", "ascii", "--json", "--limit", "1"]), 0)
            self.assertEqual(json.loads(out.getvalue())[0]["text"], "SuperSuffix")
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                main(["strings", str(path), "--min-length", "10", "--max-length", "5"])
            self.assertEqual(error.exception.code, 2)
