"""File-format checks for the standalone bootstrap (no dependency installation)."""
import importlib.util
import io
from pathlib import Path
import stat
import unittest
import zipfile


def bootstrap():
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("r3_assemble", root / "artifacts/w06/assembly/assemble.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestArchive(unittest.TestCase):
    def test_invalid_zip_members_rejected(self):
        module = bootstrap()
        for paths in (["../outside"], ["/outside"], ["a\\b"], ["A", "a"], ["a", "a/b"], ["C:/file"]):
            with self.subTest(paths=paths), io.BytesIO() as mem:
                with zipfile.ZipFile(mem, "w") as z:
                    for name in paths:
                        z.writestr(name, b"")
                with zipfile.ZipFile(mem) as z, self.assertRaises(ValueError):
                    module.members(z)

    def test_symlink_rejected(self):
        module = bootstrap()
        with io.BytesIO() as mem:
            with zipfile.ZipFile(mem, "w") as z:
                entry = zipfile.ZipInfo("link")
                entry.external_attr = (stat.S_IFLNK | 0o777) << 16
                z.writestr(entry, "elsewhere")
            with zipfile.ZipFile(mem) as z, self.assertRaises(ValueError):
                module.members(z)


class TestInitializedSample(unittest.TestCase):
    def test_only_committed_course_sample_is_ready(self):
        import sqlite3
        import subprocess
        import sys
        import tempfile
        from contextlib import closing

        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location("r3_delivery", root/"tools/w06_delivery.py")
        delivery = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(delivery)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            database = home/"sample.sqlite"
            with self.assertRaisesRegex(ValueError, "W06_SAMPLE_INIT_REQUIRED"):
                delivery.initialized_sample(home)
            self.assertFalse(database.exists())
            subprocess.run([sys.executable, "-B", str(root/"tools/product.py"), "init", "--home", str(home)],
                           cwd=root, check=True, capture_output=True)
            self.assertEqual(delivery.initialized_sample(home)["status"], "verified")
            with closing(sqlite3.connect(database)) as writer:
                # A second reader sees the committed manifest until the writer commits.
                writer.execute("UPDATE metadata SET value='null' WHERE key='fictional'")
                self.assertEqual(delivery.initialized_sample(home)["status"], "verified")
                writer.commit()
            with self.assertRaisesRegex(ValueError, "W06_SAMPLE_INIT_INCOMPLETE"):
                delivery.initialized_sample(home)
            subprocess.run([sys.executable, "-B", str(root/"tools/product.py"), "init", "--home", str(home)],
                           cwd=root, check=True, capture_output=True)
            with closing(sqlite3.connect(database)) as writer:
                writer.execute("UPDATE stores SET name='changed fixture'")
                writer.commit()
            with self.assertRaisesRegex(ValueError, "W06_SAMPLE_INIT_INCOMPLETE"):
                delivery.initialized_sample(home)
