"""Check both reviewed downloads, including an import from the extracted ZIP alone."""
import io
import json
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parent
build = runpy.run_path(str(ROOT / ".github/scripts/release.py"))


class TestPackage(unittest.TestCase):
    def test_manifest_and_asset_identity(self):
        sources, assets, manifest = build["build_release"]()
        self.assertEqual(json.loads((ROOT / build["MANIFEST"]).read_bytes()), manifest)
        self.assertEqual(build["build_release"]()[1], assets)
        helper = assets["DandyRecruiterHelper.ahk"]
        self.assertNotIn(b"\n", helper.replace(b"\r\n", b""))
        with ZipFile(io.BytesIO(assets[build["ARCHIVE"]])) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.namelist(), sorted(build["PACKAGE_PATHS"].values()))
            self.assertEqual(archive.read("DandyRecruiterHelper/DandyRecruiterHelper.ahk"), helper)
            for source, name in build["PACKAGE_PATHS"].items():
                self.assertEqual(archive.read(name), sources[source])
                self.assertNotIn("private", name.split("/"))
                self.assertFalse(name.startswith("DandyGuildRelay/"))
                self.assertFalse(name.endswith((".ini", ".sqlite3", ".toc", ".lua")))

    def test_extracted_companion_loads_without_installed_sources(self):
        # No Tk window, vault access, network, hotkeys or game actions.
        check = """
from pathlib import Path
import runpy, sys
sys.path.insert(0, str(Path.cwd()))
from guild_relay_worker import formatter
from guild_tools import bot, guild_sync, relay_loop, settings
import guild_relay_app, guild_relay_spool
runpy.run_path('Guild Sync.pyw', run_name='smoke')
assert Path(formatter().__file__).resolve() == Path.cwd() / 'send_history.py'
assert bot.PRIVATE == Path.cwd() / 'guild-activity-bot' / 'private'
assert settings() == ('', '')
assert not bot.PRIVATE.exists()
"""
        with TemporaryDirectory() as temp:
            with ZipFile(io.BytesIO(build["build_release"]()[1][build["ARCHIVE"]])) as archive:
                archive.extractall(temp)
            subprocess.run([sys.executable, "-I", "-B", "-c", check],
                           cwd=Path(temp)/"DandyRecruiterHelper", check=True, timeout=30)
