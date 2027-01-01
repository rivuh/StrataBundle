"""Installer decisions, without downloading anything."""
import argparse
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import install  # noqa: E402

NV = ("NVIDIA", "RTX", 8.0, "580.10")


class Install(unittest.TestCase):
    def check(self, cards, ram=31.3, model=None):
        with mock.patch.object(install, "gpus", lambda: cards), mock.patch.object(install, "ram_gb", lambda: ram), redirect_stdout(io.StringIO()) as out:
            try:
                install.check_pc(argparse.Namespace(model=model))
                return "ok"
            except SystemExit:
                return out.getvalue()

    def test_size_follows_ram(self):
        for ram, want in ((8, None), (15.4, "UD-IQ2_XS"), (19.5, "UD-Q2_K_XL"), (23.5, "UD-Q3_K_XL"), (31.3, "UD-Q3_K_XL"), (64, "UD-Q3_K_XL")):
            self.assertEqual(install.best_size(ram), want, ram)

    def test_pc_check(self):
        self.assertEqual(self.check([NV]), "ok")
        self.assertIn("no supported graphics card", self.check([]))
        self.assertIn("driver is 551", self.check([("NVIDIA", "RTX", 8.0, "551.2")]))
        self.assertIn("less than 8 GB", self.check([("NVIDIA", "GTX", 4.0, "580.1")]))
        self.assertIn("less than 16 GB of RAM", self.check([NV], ram=8))

    def test_finds_only_finished_installs(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "PolyStrata"
            (p / "terminal").mkdir(parents=True)
            with mock.patch.object(install, "default_home", lambda: Path(t)), mock.patch.object(install, "ROOT", Path(t) / "x" / "y"), \
                    mock.patch.object(Path, "home", lambda: Path(t) / "nobody"):
                a = argparse.Namespace(polystrata=None)
                self.assertIsNone(install.find_existing(a))
                f = p / "terminal" / ("run-qwen4-ud-q3_k_xl" + (".bat" if install.WIN else ".sh"))
                f.write_text("")
                self.assertEqual(install.find_existing(a), p)

    def test_refuses_a_foreign_folder(self):
        with tempfile.TemporaryDirectory() as t, redirect_stdout(io.StringIO()):
            (Path(t) / "PolyStrata").mkdir()
            with self.assertRaises(SystemExit):
                install.get_polystrata(Path(t))

    def test_unpack(self):
        import zipfile
        with tempfile.TemporaryDirectory() as t:
            z = Path(t) / "a.zip"
            with zipfile.ZipFile(z, "w") as f:
                f.writestr("PolyStrata-x/terminal/setup.py", "ok")
                f.writestr("PolyStrata-x/docs/bench-results/" + "n" * 200, "no")
            install.unpack(z, Path(t) / "out")
            self.assertEqual([p.name for p in (Path(t) / "out").rglob("*") if p.is_file()], ["setup.py"])
            with zipfile.ZipFile(z, "w") as f:
                f.writestr("x/../../evil", "no")
            with redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
                install.unpack(z, Path(t) / "out")

    def test_never_compiles_unasked(self):
        """The guard runs inside PolyStrata's setup; a stand-in setup with no ready-made engine must stop with code 77."""
        import subprocess
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "setup.py").write_text("def get_poly_prebuilt(g): return False\nget_poly_prebuilt_hip=get_poly_prebuilt\n"
                                              "def main():\n    get_poly_prebuilt(1)\n    print('COMPILING')\n")
            r = subprocess.run([sys.executable, "-c", install.GUARD, t, "--yes"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 77)
            self.assertNotIn("COMPILING", r.stdout)


if __name__ == "__main__":
    unittest.main()
