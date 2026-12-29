"""Exercise the daemon with fixture sensors and no serial hardware."""

from contextlib import redirect_stdout
import glob
import io
import os
from pathlib import Path
import runpy
import sys
import tempfile
import types
import unittest
from unittest.mock import patch


DAEMON = Path(__file__).resolve().parents[1] / "dh360d-daemon"


class DaemonTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def chip(self, name, **inputs):
        device = self.root / f"hwmon{len(list(self.root.iterdir()))}"
        device.mkdir()
        for key, value in dict(name=name, **inputs).items():
            (device / key).write_text(f"{value}\n")
        return device

    def load(self, fan="", cli=False):
        # Discovery runs at import time. Redirect only sysfs enumeration and
        # let the daemon read the fixture files through its normal code paths.
        real_glob = glob.glob

        def fixture_glob(pattern):
            return real_glob(pattern.replace("/sys/class/hwmon/", str(self.root) + "/"))

        args = [str(DAEMON), "--list-fans"] if cli else [str(DAEMON)]
        with patch.dict(os.environ, {"DH360D_FAN": str(fan)}, clear=True), \
                patch.dict(sys.modules, {"serial": types.ModuleType("serial")}), \
                patch.object(sys, "argv", args), patch.object(glob, "glob", fixture_glob):
            return runpy.run_path(str(DAEMON), run_name="__main__" if cli else "dh360d")

    def list_fans(self):
        output = io.StringIO()
        with redirect_stdout(output):
            self.load(cli=True)
        return output.getvalue()

    def test_list_no_fans(self):
        output = self.list_fans()
        for hint in ("no fan inputs", "nct6775", "it87"):
            self.assertIn(hint, output)

    def check_fan_listing(self, name):
        device = self.chip(name, fan2_input=2650)
        output = self.list_fans()
        self.assertIn(str(device / "fan2_input"), output)
        self.assertIn(name, output)
        self.assertIn("2650 rpm", output)

    def test_list_ite(self):
        self.check_fan_listing("it8689")

    def test_list_nuvoton(self):
        self.check_fan_listing("nct6796")

    def test_intel_package_and_pinned_fan(self):
        self.chip("coretemp", temp1_label="Core 0", temp1_input=41000,
                  temp2_label="Package id 0", temp2_input=51000)
        self.chip("nct6796", fan1_input=3800, fan2_input=2700)
        daemon = self.load("fan2")
        self.assertEqual(daemon["read_temp"](), 51)
        self.assertEqual(daemon["read_fan_rpm"](), 2700)

    def test_amd_tctl_and_ite(self):
        self.chip("nvme", temp1_input=39000)
        self.chip("k10temp", temp1_label="Tdie", temp1_input=55000,
                  temp2_label="Tctl", temp2_input=65000)
        self.chip("it8689", fan2_input=2500)
        daemon = self.load("fan2")
        self.assertEqual(daemon["read_temp"](), 65)
        self.assertEqual(daemon["read_fan_rpm"](), 2500)

    def test_unlabeled_temperature(self):
        self.chip("k10temp", temp1_input=61000)
        self.assertEqual(self.load()["read_temp"](), 61)

    def test_unset_fan(self):
        self.chip("it8689", fan1_input=3400)
        self.assertEqual(self.load()["read_fan_rpm"](), 0)

    def test_absolute_path_on_other_controller(self):
        device = self.chip("other", fan3_input=3100)
        self.assertEqual(self.load(device / "fan3_input")["read_fan_rpm"](), 3100)

    def test_missing_sensors(self):
        daemon = self.load("fan2")
        self.assertEqual(daemon["read_temp"](), 0)
        self.assertEqual(daemon["read_fan_rpm"](), 0)

    def test_invalid_or_removed_inputs(self):
        self.chip("coretemp", temp1_input="invalid")
        device = self.chip("nct6796", fan2_input=2700)
        daemon = self.load("fan2")
        (device / "fan2_input").unlink()
        self.assertEqual(daemon["read_temp"](), 0)
        self.assertEqual(daemon["read_fan_rpm"](), 0)

    def test_lcd_wire_format(self):
        # 2700 RPM = 0x0a8c. XOR 2 applies once to the 16-bit field.
        build = self.load()["build_frame"]
        self.assertEqual(build(51, 25, 2700, 80), bytes.fromhex("74 03 31 1b 0a 8e 52"))
        self.assertEqual(build(0, 0, 0, 0), bytes.fromhex("74 03 02 02 00 02 02"))
