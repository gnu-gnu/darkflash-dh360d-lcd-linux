"""Run the real shell scripts against disposable paths and stub system services."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[1]
STUBS = {
    "id": 'echo "${FAKE_UID:-0}"',
    "python3": 'exit "${SERIAL_STATUS:-0}"',
    "systemctl": 'echo "systemctl $*" >> calls',
    "udevadm": 'echo "udevadm $*" >> calls',
    "modprobe": """
echo "modprobe $*" >> calls
case "$PROBE" in
    fail) exit 1 ;;
    load)
        mkdir -p sys/class/hwmon/hwmon8
        echo nct6796 > sys/class/hwmon/hwmon8/name
        ;;
    empty) exit 0 ;;
esac
""",
}


class InstallerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.hwmon = self.root / "sys/class/hwmon"
        self.conf = self.root / "etc/modules-load.d/nct6775.conf"
        self.settings = self.root / "etc/default/dh360d"
        self.binary = self.root / "usr/local/bin/dh360d-daemon"
        self.service = self.root / "etc/systemd/system/dh360d.service"
        self.rule = self.root / "etc/udev/rules.d/99-darkflash-lcd.rules"
        self.log = self.root / "calls"
        for target in (self.conf, self.settings, self.binary, self.service, self.rule):
            target.parent.mkdir(parents=True, exist_ok=True)

        # Keep SRC relative to the script copies. All destination paths are
        # relative to the temporary working directory, even with spaces in TMPDIR.
        src = self.root / "src"
        src.mkdir()
        for name in ("modules-load", "dh360d-daemon", "systemd", "udev"):
            (src / name).symlink_to(REPO / name)
        for name in ("install.sh", "uninstall.sh"):
            script = (REPO / name).read_text()
            for prefix in ("/etc/", "/sys/class/", "/usr/local/"):
                script = script.replace(prefix, "." + prefix)
            (src / name).write_text(script)

        bindir = self.root / "bin"
        bindir.mkdir()
        for name, body in STUBS.items():
            command = bindir / name
            command.write_text("#!/bin/sh\nset -eu\n" + body + "\n")
            command.chmod(0o755)
        self.env = {"PATH": f"{bindir}:/usr/bin:/bin", "PROBE": "fail"}

    def devices(self, *names):
        for index, name in enumerate(names):
            chip = self.hwmon / f"hwmon{index}"
            chip.mkdir(parents=True)
            (chip / "name").write_text(name + "\n")

    def script(self, name, expected=0):
        result = subprocess.run(
            ["dash", "src/" + name], cwd=self.root, env=self.env,
            capture_output=True, text=True, timeout=10,
        )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, expected, output)
        return output

    def cycle(self, *, probe=False, nct=False):
        output = self.script("install.sh")
        calls = self.log.read_text().splitlines()
        probes = [line for line in calls if line.startswith("modprobe ")]
        self.assertEqual(probes, ["modprobe nct6775"] if probe else [])
        self.assertNotIn("pump RPM will read 0", output)
        self.assertIn("systemctl enable --now dh360d", calls)
        self.assertIn("udevadm control --reload-rules", calls)
        self.assertEqual(self.binary.read_bytes(), (REPO / "dh360d-daemon").read_bytes())
        self.assertTrue(os.access(self.binary, os.X_OK))
        self.assertTrue(self.service.is_file())
        self.assertTrue(self.rule.is_file())
        self.assertEqual(self.settings.read_bytes(), (REPO / "systemd/dh360d.default").read_bytes())
        if nct:
            self.assertEqual(self.conf.read_bytes(), (REPO / "modules-load/nct6775.conf").read_bytes())
        else:
            self.assertFalse(os.path.lexists(self.conf))

        custom = "DH360D_FAN=fan4\n"
        self.settings.write_text(custom)
        self.script("install.sh")
        self.assertEqual(self.settings.read_text(), custom)
        self.script("uninstall.sh")
        self.assertEqual(self.settings.read_text(), custom)
        for target in (self.binary, self.service, self.rule, self.conf):
            self.assertFalse(os.path.lexists(target), target)

    def test_intel_preloaded_nuvoton(self):
        self.devices("coretemp", "nct6796")
        self.cycle(nct=True)

    def test_intel_needs_nuvoton_probe(self):
        self.devices("coretemp", "nvme")
        self.env["PROBE"] = "load"
        self.cycle(probe=True, nct=True)

    def test_amd_ite(self):
        self.devices("k10temp", "it8689")
        self.cycle()

    def test_amd_nuvoton(self):
        self.devices("k10temp")
        self.env["PROBE"] = "load"
        self.cycle(probe=True, nct=True)

    def test_intel_ite(self):
        self.devices("coretemp", "it8628")
        self.cycle()

    def test_no_hwmon_and_probe_fails(self):
        self.cycle(probe=True)

    def test_probe_succeeds_without_sensor(self):
        self.devices("k10temp")
        self.env["PROBE"] = "empty"
        self.cycle(probe=True)

    def test_unrelated_devices(self):
        self.devices("asus", "nvme")
        self.cycle(probe=True)

    def check_custom_config(self, name):
        self.devices(name)
        self.conf.write_text("# local settings\nnct6775\n")
        for script in ("install.sh", "uninstall.sh"):
            self.script(script)
            self.assertEqual(self.conf.read_text(), "# local settings\nnct6775\n")

    def test_preserve_nuvoton_config(self):
        self.check_custom_config("nct6796")

    def test_preserve_existing_config_on_ite(self):
        self.check_custom_config("it8689")

    def test_preserve_dangling_symlink(self):
        self.devices("nct6796")
        self.conf.symlink_to("missing")
        for script in ("install.sh", "uninstall.sh"):
            self.script(script)
            self.assertEqual(os.readlink(self.conf), "missing")
            self.assertFalse(self.conf.exists())

    def test_requires_root(self):
        self.env["FAKE_UID"] = "1000"
        self.assertIn("run as root", self.script("install.sh", expected=1))
        self.assertFalse(self.binary.exists())
        self.assertFalse(self.log.exists())

    def test_requires_pyserial(self):
        self.env["SERIAL_STATUS"] = "1"
        self.assertIn("pyserial", self.script("install.sh", expected=1))
        self.assertFalse(self.binary.exists())
        self.assertFalse(self.log.exists())
