"""Regression tests for editing config from the menu and backup module."""
import importlib.util
import os
import runpy
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from modules.config_storage import update_config_file


ROOT = Path(__file__).resolve().parents[1]
CONFIG = '''# Custom configuration
THRESHOLDS = {"cpu_warn": 70, "ram_warn": 80, "disk_warn": 90, "extra": 91}
INBOX_FOLDER = "custom/incoming"  # important
STATS_LOG_FILE = "custom/statistics.csv"
HEARTBEAT_SECONDS = 10
REMINDER_MINUTES = 1
BACKUP_SOURCES = ["existing"]
BACKUP_DEST = "custom/backup"
BACKUP_KEEP = 8
CUSTOM_SETTING = {"enabled": True}
'''


class ConfigStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.path = self.directory / "config.py"
        self.path.write_bytes(CONFIG.encode())

    def test_selected_settings_leave_other_source_lines_intact(self):
        values = {"cpu_warn": 75, "ram_warn": 82, "disk_warn": 95, "extra": 91}
        update_config_file(self.path, {
            "THRESHOLDS": values, "HEARTBEAT_SECONDS": 30, "REMINDER_MINUTES": 2,
        })
        result = runpy.run_path(str(self.path))
        self.assertEqual(result["THRESHOLDS"], values)
        self.assertEqual(result["HEARTBEAT_SECONDS"], 30)
        self.assertEqual(result["REMINDER_MINUTES"], 2)
        for line in CONFIG.splitlines():
            if not line.startswith(("THRESHOLDS", "HEARTBEAT_SECONDS", "REMINDER_MINUTES")):
                self.assertIn(line, self.path.read_text().splitlines())

    def test_path_literals_round_trip(self):
        self.path.write_bytes('BACKUP_SOURCES = ["café"]  # keep me\n'.encode())
        sources = ['with "quotes"', "C:\\Users\\name\\", "資料/δ", "one\ntwo"]
        update_config_file(self.path, {"BACKUP_SOURCES": sources})
        self.assertEqual(runpy.run_path(str(self.path))["BACKUP_SOURCES"], sources)
        self.assertTrue(self.path.read_text().endswith("  # keep me\n"))

    def test_preserves_non_utf8_encoding_and_crlf(self):
        self.path.write_bytes(
            '# coding: cp1252\r\n# Réglages\r\nBACKUP_SOURCES = ["café"]  # keep\r\n'
            'BACKUP_KEEP = 5\r\n'.encode("cp1252")
        )
        update_config_file(self.path, {"BACKUP_SOURCES": ["資料"]})
        raw = self.path.read_bytes()
        self.assertTrue(raw.startswith("# coding: cp1252\r\n# Réglages\r\n".encode("cp1252")))
        self.assertTrue(raw.endswith(b"  # keep\r\nBACKUP_KEEP = 5\r\n"))
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
        self.assertEqual(runpy.run_path(str(self.path))["BACKUP_SOURCES"], ["資料"])

    def test_unchanged_value_does_not_rewrite_source(self):
        original = self.path.read_bytes()
        old_stat = self.path.stat()
        update_config_file(self.path, {"BACKUP_KEEP": 8})
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(self.path.stat().st_mtime_ns, old_stat.st_mtime_ns)

    def test_missing_and_ambiguous_assignments_are_rejected(self):
        for source in (
            "OTHER = 1\n",
            "BACKUP_KEEP = 1\nBACKUP_KEEP = 2\n",
            "BACKUP_KEEP = 1\nif True:\n    BACKUP_KEEP = 2\n",
            "BACKUP_KEEP = OTHER = 1\n",
        ):
            with self.subTest(source=source):
                self.path.write_bytes(source.encode())
                with self.assertRaises(ValueError):
                    update_config_file(self.path, {"BACKUP_KEEP": 5})
                self.assertEqual(self.path.read_bytes(), source.encode())

    def test_bad_source_is_not_overwritten(self):
        original = b"BACKUP_KEEP = (\n"
        self.path.write_bytes(original)
        with self.assertRaises(SyntaxError):
            update_config_file(self.path, {"BACKUP_KEEP": 5})
        self.assertEqual(self.path.read_bytes(), original)

    def test_failed_replace_leaves_original_and_cleans_up(self):
        original = self.path.read_bytes()
        with patch.object(Path, "replace", side_effect=OSError("simulated write failure")):
            with self.assertRaises(OSError):
                update_config_file(self.path, {"BACKUP_KEEP": 9})
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.directory.iterdir()), [self.path])

    def test_observed_external_change_is_not_overwritten(self):
        original = self.path.read_bytes()
        external = original + b"# external edit\n"
        from modules import config_storage
        original_copymode = config_storage.shutil.copymode

        def external_edit(source, destination):
            self.path.write_bytes(external)
            return original_copymode(source, destination)

        with patch.object(config_storage.shutil, "copymode", side_effect=external_edit):
            with self.assertRaisesRegex(OSError, "Config changed"):
                update_config_file(self.path, {"BACKUP_KEEP": 9})
        self.assertEqual(self.path.read_bytes(), external)
        self.assertEqual(list(self.directory.iterdir()), [self.path])


class MenuPersistenceTests(unittest.TestCase):
    """Use actual CLI entry points with UI-only stubs to avoid Rich in CI."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.path = self.directory / "config.py"
        self.path.write_bytes(CONFIG.encode())
        self.config = self.load_module("fixture_config", self.path)
        self.prompt = Mock()
        rich = types.ModuleType("rich")
        rich.box = types.SimpleNamespace()
        modules = {"rich": rich, "config": self.config}
        for name, attributes in {
            "rich.console": {"Console": Mock()},
            "rich.prompt": {"Prompt": self.prompt, "Confirm": Mock()},
            "rich.panel": {"Panel": Mock()},
            "rich.table": {"Table": Mock()},
        }.items():
            module = types.ModuleType(name)
            vars(module).update(attributes)
            modules[name] = module

        patcher = patch.dict(sys.modules, modules)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.menu = self.load_module("fixture_menu", ROOT / "menu.py")
        self.backup = self.load_module("fixture_backup", ROOT / "modules" / "backup.py")

        cwd = Path.cwd()
        unrelated = self.directory / "other"
        unrelated.mkdir()
        (unrelated / "config.py").write_text("# unrelated file\n")
        os.chdir(unrelated)
        self.addCleanup(os.chdir, cwd)
        self.unrelated = unrelated / "config.py"

    @staticmethod
    def load_module(name, path):
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_typical_menu_edit_preserves_paths_and_updates_live_settings(self):
        self.prompt.ask.side_effect = ["72", "81", "92", "20", "3"]
        self.menu._edit_config()
        config = runpy.run_path(str(self.path))
        self.assertEqual(config["THRESHOLDS"], {
            "cpu_warn": 72, "ram_warn": 81, "disk_warn": 92, "extra": 91,
        })
        for key in ("INBOX_FOLDER", "STATS_LOG_FILE", "BACKUP_DEST", "BACKUP_SOURCES", "CUSTOM_SETTING"):
            self.assertEqual(config[key], getattr(self.config, key))
        self.assertEqual(self.config.THRESHOLDS, config["THRESHOLDS"])
        self.assertEqual(self.config.HEARTBEAT_SECONDS, 20)
        self.assertEqual(self.config.REMINDER_MINUTES, 3)
        self.assertEqual(self.unrelated.read_text(), "# unrelated file\n")

    def test_add_backup_source_updates_existing_list_only_after_save(self):
        source = self.directory / "data space"
        source.mkdir()
        self.prompt.ask.return_value = f" {source} "
        original = self.path.read_bytes()
        self.assertIs(self.backup.BACKUP_SOURCES, self.config.BACKUP_SOURCES)
        with patch.object(self.backup, "update_config_file", side_effect=OSError("failed")):
            self.backup.add_source_interactive()
        self.assertEqual(self.config.BACKUP_SOURCES, ["existing"])
        self.assertEqual(self.path.read_bytes(), original)
        self.backup.add_source_interactive()
        self.assertEqual(self.backup.BACKUP_SOURCES, ["existing", str(source)])
        self.assertEqual(
            runpy.run_path(str(self.path))["BACKUP_SOURCES"], self.backup.BACKUP_SOURCES
        )
        self.assertEqual(self.unrelated.read_text(), "# unrelated file\n")

    def test_blank_backup_path_does_not_add_working_directory(self):
        self.prompt.ask.return_value = "   "
        original = self.path.read_bytes()
        self.backup.add_source_interactive()
        self.assertEqual(self.config.BACKUP_SOURCES, ["existing"])
        self.assertEqual(self.path.read_bytes(), original)

    def test_failed_menu_save_does_not_change_live_settings(self):
        self.prompt.ask.side_effect = ["72", "81", "92", "20", "3"]
        original = self.path.read_bytes()
        with patch.object(self.menu, "update_config_file", side_effect=OSError("failed")):
            self.menu._edit_config()
        self.assertEqual(self.config.THRESHOLDS["cpu_warn"], 70)
        self.assertEqual(self.config.HEARTBEAT_SECONDS, 10)
        self.assertEqual(self.config.REMINDER_MINUTES, 1)
        self.assertEqual(self.path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
