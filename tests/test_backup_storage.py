"""Regression tests for real ZIPs in temporary directories."""

import tempfile
import unittest
import zipfile
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from modules.backup_storage import create_archive, prune_archives


class FrozenTime(datetime):
    @classmethod
    def now(cls):
        return cls(2026, 12, 25, 9, 0, 0)


class BackupStorageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.destination = self.root / "backups"
        self.source = self.root / "first" / "Documents"
        self.source.mkdir(parents=True)
        (self.source / "report.txt").write_bytes(b"first source")

    def assert_member(self, path, member, expected):
        with zipfile.ZipFile(path) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.read(member), expected)

    def test_same_name_and_time_never_overwrite_or_cross_prune(self):
        other = self.root / "second" / "Documents"
        other.mkdir(parents=True)
        (other / "report.txt").write_bytes(b"second source")
        with patch("modules.backup_storage.datetime", FrozenTime):
            first = create_archive(self.source, self.destination)
            second = create_archive(other, self.destination)
            (self.source / "report.txt").write_bytes(b"updated first")
            third = create_archive(self.source, self.destination)
        self.assertEqual(len({first, second, third}), 3)
        self.assert_member(first, "Documents/report.txt", b"first source")
        self.assert_member(second, "Documents/report.txt", b"second source")
        self.assert_member(third, "Documents/report.txt", b"updated first")
        legacy = self.destination / "Documents_20260101_000000.zip"
        legacy.write_bytes(b"legacy archive")
        removed = prune_archives(self.destination, self.source, 1, protected=third)
        self.assertEqual(removed, [first])
        self.assertTrue(second.exists())
        self.assertTrue(third.exists())
        self.assertEqual(legacy.read_bytes(), b"legacy archive")

    def test_failed_zip_write_preserves_previous_archive(self):
        previous = create_archive(self.source, self.destination)
        with patch("modules.backup_storage.zipfile.ZipFile.write", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                create_archive(self.source, self.destination)
        self.assertEqual([path.resolve() for path in self.destination.iterdir()], [previous])
        self.assert_member(previous, "Documents/report.txt", b"first source")

    def test_corrupt_archive_fails_verification_before_publication(self):
        with patch("modules.backup_storage.zipfile.ZipFile.testzip", return_value="bad.dat"):
            with self.assertRaisesRegex(OSError, "CRC check failed"):
                create_archive(self.source, self.destination)
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_destination_inside_source_is_rejected_before_creation(self):
        nested = self.source / "backups"
        for target in (self.source, nested):
            with self.assertRaisesRegex(ValueError, "outside"):
                create_archive(self.source, target)
        self.assertFalse(nested.exists())

    def test_empty_directory_and_single_file_round_trip(self):
        (self.source / "empty").mkdir()
        directory_archive = create_archive(self.source, self.destination)
        with zipfile.ZipFile(directory_archive) as archive:
            self.assertIn("Documents/empty/", archive.namelist())
        file_archive = create_archive(self.source / "report.txt", self.destination)
        self.assert_member(file_archive, "report.txt", b"first source")

    def test_invalid_retention_does_not_remove_existing_archive(self):
        previous = create_archive(self.source, self.destination)
        for value in (0, -1, True, 1.5):
            with self.subTest(value=value), self.assertRaises(ValueError):
                prune_archives(self.destination, self.source, value)
        self.assertTrue(previous.exists())

    def test_symbolic_links_are_not_included_or_used_as_sources(self):
        outside = self.root / "outside.txt"
        outside.write_bytes(b"should not be included")
        linked = self.source / "linked.txt"
        try:
            linked.symlink_to(outside)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"Symbolic links unavailable: {exc}")
        path = create_archive(self.source, self.destination)
        with zipfile.ZipFile(path) as archive:
            self.assertNotIn("Documents/linked.txt", archive.namelist())
        with self.assertRaisesRegex(ValueError, "symbolic link"):
            create_archive(linked, self.destination)
        self.assertEqual(outside.read_bytes(), b"should not be included")


if __name__ == "__main__":
    unittest.main()
