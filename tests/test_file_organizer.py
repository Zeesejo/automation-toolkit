"""Use real temporary files, never a user's configured inbox."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from modules.file_organizer import organize_folder


class FileOrganizerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "inbox"
        self.root.mkdir()
        self.console = Mock()

    def organize(self):
        organize_folder(str(self.root), console=self.console)

    def test_existing_files_are_never_overwritten(self):
        docs = self.root / "Documents"
        docs.mkdir()
        (docs / "report.txt").write_bytes(b"first")
        (docs / "report (1).txt").write_bytes(b"second")
        (self.root / "report.txt").write_bytes(b"third")
        self.organize()
        self.assertEqual((docs / "report.txt").read_bytes(), b"first")
        self.assertEqual((docs / "report (1).txt").read_bytes(), b"second")
        self.assertEqual((docs / "report (2).txt").read_bytes(), b"third")
        self.assertFalse((self.root / "report.txt").exists())

    def test_normal_organization_and_repeat_run(self):
        (self.root / "PHOTO.JPG").write_bytes(b"image")
        (self.root / "unknown").write_bytes(b"unknown")
        (self.root / "folder").mkdir()
        self.organize()
        self.organize()
        self.assertEqual((self.root / "Images" / "PHOTO.JPG").read_bytes(), b"image")
        self.assertEqual((self.root / "Others" / "unknown").read_bytes(), b"unknown")
        self.assertTrue((self.root / "folder").is_dir())
        self.assertEqual(len(list((self.root / "Images").iterdir())), 1)

    def test_copy_failure_preserves_source_and_removes_partial_output(self):
        source = self.root / "report.txt"
        source.write_bytes(b"original")

        def partial_copy(_source, target):
            target.write(b"partial")
            raise OSError("simulated write failure")

        with patch("modules.file_organizer.shutil.copyfileobj", side_effect=partial_copy):
            self.organize()
        self.assertEqual(source.read_bytes(), b"original")
        self.assertEqual(list((self.root / "Documents").iterdir()), [])

    def test_same_named_directory_is_not_used_as_destination(self):
        docs = self.root / "Documents"
        docs.mkdir()
        (docs / "report.txt").mkdir()
        (self.root / "report.txt").write_bytes(b"report")
        self.organize()
        self.assertTrue((docs / "report.txt").is_dir())
        self.assertEqual((docs / "report (1).txt").read_bytes(), b"report")

    def test_failed_source_removal_keeps_both_complete_copies(self):
        source = self.root / "report.txt"
        source.write_bytes(b"original")
        original_unlink = Path.unlink

        def fail_source_removal(path, *args, **kwargs):
            if path == source:
                raise PermissionError("source is in use")
            return original_unlink(path, *args, **kwargs)

        with patch.object(Path, "unlink", fail_source_removal):
            self.organize()
        self.assertEqual(source.read_bytes(), b"original")
        self.assertEqual((self.root / "Documents" / "report.txt").read_bytes(), b"original")

    def test_source_links_and_linked_category_are_skipped(self):
        outside = self.root.parent / "outside"
        outside.mkdir()
        real = outside / "external.txt"
        real.write_bytes(b"external")
        source = self.root / "report.txt"
        source.write_bytes(b"keep inside")
        try:
            (self.root / "Documents").symlink_to(outside, target_is_directory=True)
            (self.root / "link.txt").symlink_to(real)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"Symbolic links unavailable: {exc}")
        self.organize()
        self.assertEqual(source.read_bytes(), b"keep inside")
        self.assertTrue((self.root / "link.txt").is_symlink())
        self.assertEqual(list(outside.iterdir()), [real])
        self.assertEqual(real.read_bytes(), b"external")

    def test_destination_created_after_name_check_is_preserved(self):
        source = self.root / "report.txt"
        source.write_bytes(b"new")
        destination = self.root / "Documents" / "report.txt"
        original_open = Path.open

        def race(path, mode="r", *args, **kwargs):
            if path == destination and mode == "xb":
                with original_open(path, "wb") as existing:
                    existing.write(b"other writer")
            return original_open(path, mode, *args, **kwargs)

        with patch.object(Path, "open", race):
            self.organize()
        self.assertEqual(destination.read_bytes(), b"other writer")
        self.assertEqual(destination.with_name("report (1).txt").read_bytes(), b"new")
        self.assertFalse(source.exists())


if __name__ == "__main__":
    unittest.main()
