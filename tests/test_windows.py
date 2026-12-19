"""The parts of the Windows scripts that run anywhere."""
import os
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "mt5" / "scripts"


class Launcher(unittest.TestCase):
    def test_newest_copy_of_the_plugin(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"HOME": home, "USERPROFILE": home}):
            os.environ.pop("MT5_AUTOTRADE_DIR", None)

            def copy(folder, version):
                root = Path(home, folder)
                (root / "scripts").mkdir(parents=True)
                (root / ".claude-plugin").mkdir()
                (root / "scripts" / "mt5_windows.py").write_text("")
                (root / ".claude-plugin" / "plugin.json").write_text('{"version": "%s"}' % version)
                return str(root)

            newest = runpy.run_path(str(SCRIPTS / "launcher.py"))["newest"]
            self.assertIsNone(newest())
            cache = ".claude/plugins/cache/bonkoungou/mt5/"
            copy(cache + "0.9.0", "0.9.0")
            new = copy(cache + "0.10.0", "0.10.0")
            self.assertEqual(os.path.normpath(newest()), os.path.normpath(new))
            dev = copy("dev", "0.10.0")
            Path(home, ".mt5-autotrade").mkdir()
            Path(home, ".mt5-autotrade", "plugin-root").write_text(dev + "\n")
            self.assertEqual(newest(), dev, "on a tie, the folder Claude Code last used")


if __name__ == "__main__":
    sys.exit(unittest.main())
