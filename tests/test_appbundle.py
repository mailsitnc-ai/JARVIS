"""The little app bundle that makes the window JARVIS in the Dock rather than "Python"."""
import os
import plistlib
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ui import appbundle  # noqa: E402


class BundleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.app = self.tmp / "JARVIS.app"
        self.python = self.tmp / "realpython"
        self.python.write_text("#!/bin/sh\nexit 0\n")
        self.python.chmod(0o755)
        self.icns = self.tmp / "JARVIS.icns"
        self.icns.write_bytes(b"icns-ish")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def build(self):
        return appbundle.build(self.app, self.python, self.icns)

    def test_build_makes_a_launchable_shape(self):
        launcher = self.build()
        self.assertTrue(launcher.is_symlink())
        self.assertEqual(os.path.realpath(launcher), os.path.realpath(self.python))
        self.assertEqual(launcher.name, "JARVIS")
        self.assertTrue((self.app / "Contents/Resources/JARVIS.icns").is_file())
        self.assertEqual((self.app / "Contents/PkgInfo").read_text(), "APPL????")

    def test_the_plist_names_us(self):
        self.build()
        with open(self.app / "Contents/Info.plist", "rb") as handle:
            info = plistlib.load(handle)
        self.assertEqual(info["CFBundleName"], "JARVIS")
        self.assertEqual(info["CFBundleDisplayName"], "JARVIS")
        self.assertEqual(info["CFBundleExecutable"], "JARVIS")
        self.assertEqual(info["CFBundleIconFile"], "JARVIS")
        self.assertEqual(info["CFBundlePackageType"], "APPL")
        self.assertFalse(info["LSUIElement"])       # a Dock tile, not a background agent

    def test_rebuilding_replaces_our_own(self):
        self.build()
        (self.app / "Contents/MacOS/stale").write_text("x")
        self.build()
        self.assertFalse((self.app / "Contents/MacOS/stale").exists())

    def test_it_refuses_to_delete_something_it_did_not_make(self):
        (self.app / "Contents").mkdir(parents=True)
        (self.app / "Contents/precious.txt").write_text("someone else's app")
        with self.assertRaises(RuntimeError):
            self.build()
        self.assertTrue((self.app / "Contents/precious.txt").is_file())

    def test_the_stamp_is_the_same_every_run(self):
        """A stamp that moved between runs would rebuild the bundle on every summon."""
        first = appbundle.stamp_for(self.python, self.icns)
        self.assertEqual(first, appbundle.stamp_for(self.python, self.icns))
        self.build()
        self.assertEqual(appbundle.current(self.app), first)

    def test_a_different_python_invalidates_the_stamp(self):
        self.build()
        other = self.tmp / "otherpython"
        other.write_text("#!/bin/sh\n")
        self.assertNotEqual(appbundle.current(self.app), appbundle.stamp_for(other, self.icns))

    def test_current_is_empty_when_there_is_no_bundle(self):
        self.assertEqual(appbundle.current(self.app), {})

    def test_ours_needs_the_stamp(self):
        self.assertFalse(appbundle.ours(self.app))
        self.build()
        self.assertTrue(appbundle.ours(self.app))
        (self.app / "Contents/Resources" / appbundle.STAMP).unlink()
        self.assertFalse(appbundle.ours(self.app))

    def test_a_missing_icon_is_not_fatal(self):
        self.icns.unlink()
        launcher = self.build()
        self.assertTrue(launcher.is_symlink())
        self.assertFalse((self.app / "Contents/Resources/JARVIS.icns").exists())


class WhichInterpreterTests(unittest.TestCase):
    def test_it_never_points_at_our_own_launcher(self):
        """Asked from inside the window, it must resolve out of the bundle, not link to itself."""
        found = appbundle.interpreter()
        self.assertFalse(found.parent.name == "MacOS" and found.name == "JARVIS")
        self.assertTrue(found.is_absolute())

    def test_it_skips_the_framework_stub(self):
        """python.org's bin/python3.x re-execs Python.app, losing whatever bundle launched it."""
        inner = Path(sys.prefix) / "Resources/Python.app/Contents/MacOS/Python"
        if not inner.is_file():
            self.skipTest("not a framework build")
        self.assertEqual(appbundle.interpreter(), Path(os.path.realpath(inner)))


class OnlyOnMacTests(unittest.TestCase):
    def test_ensure_declines_elsewhere(self):
        was = appbundle.sys.platform
        try:
            appbundle.sys.platform = "win32"
            self.assertIsNone(appbundle.ensure())
        finally:
            appbundle.sys.platform = was

    def test_ensure_returns_a_launcher_on_mac(self):
        if sys.platform != "darwin":
            self.skipTest("macOS only")
        launcher = appbundle.ensure()
        self.assertIsNotNone(launcher)
        self.assertTrue(Path(launcher).is_symlink())
        self.assertEqual(appbundle.ensure(), launcher)      # and it is idempotent


if __name__ == "__main__":
    unittest.main()
