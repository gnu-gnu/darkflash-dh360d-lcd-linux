# darkflash-dh360d-lcd-linux

Linux daemon for the **darkFlash DH360D** AIO pump-head LCD.

The vendor only ships a Windows utility, so on Linux the panel sits there
blank. This fills it in: CPU temperature, CPU load, RAM use and pump RPM,
updated once a second.

![status](https://img.shields.io/badge/status-working-brightgreen)
![license](https://img.shields.io/badge/license-MIT-blue)

## Why the screen is blank on Linux

It is not a driver problem, and it is not "no Linux support" in the usual
sense. The panel enumerates as a plain USB CDC-ACM serial device
(`1f3a:0008`, WCH) and the in-tree `cdc_acm` driver binds it immediately.
`/dev/ttyACM0` is there from the first boot.

The panel simply **has no sensors and never transmits**. It is a write-only
display. Something on the host has to push numbers into it every second or it
shows nothing at all. On Windows that something is the darkFlash utility. On
Linux, nothing was doing it.

So the fix is not a driver — it is a small daemon that reads `hwmon` and
writes frames to the serial port.

## Install

The daemon requires Python 3 and `pyserial`. It reads Linux `hwmon` and
`/proc` directly. The installer uses systemd and udev. For pump RPM, the
kernel also needs a driver for your motherboard's fan controller.

```sh
sudo apt install python3-serial      # Debian/Ubuntu
git clone https://github.com/gnu-gnu/darkflash-dh360d-lcd-linux
cd darkflash-dh360d-lcd-linux
sudo ./install.sh
```

The installer keeps your existing `/etc/default/dh360d` on upgrades.

| path | purpose |
|---|---|
| `/usr/local/bin/dh360d-daemon` | the daemon |
| `/etc/systemd/system/dh360d.service` | starts it at boot |
| `/etc/default/dh360d` | configuration |
| `/etc/udev/rules.d/99-darkflash-lcd.rules` | stable `/dev/darkflash_lcd` symlink |
| `/etc/modules-load.d/nct6775.conf` | load the Nuvoton driver on boot when an `nct67*` device is detected |

Run `--list-fans` and match the pump to the header it is plugged into.
If the header is missing, check [fan drivers](#fan-drivers) below.

```sh
dh360d-daemon --list-fans
sudoedit /etc/default/dh360d        # e.g. DH360D_FAN=fan2
sudo systemctl restart dh360d
```

Restart the service after an upgrade even if your settings are unchanged.
Uninstall with `sudo ./uninstall.sh` to keep your fan settings for later.

## Configuration

`/etc/default/dh360d`:

| variable | default | meaning |
|---|---|---|
| `DH360D_FAN` | *(unset)* | Pump RPM source. Use a name like `fan2` on `nct67*` or `it86*`, or an absolute `fan*_input` path. Unset reports 0. |
| `DH360D_INTERVAL` | `1.0` | seconds between frames |
| `DH360D_PORT` | `/dev/darkflash_lcd` | serial port; falls back to `/dev/ttyACM0` |

## Sensor setup

CPU temperature and pump RPM come from separate devices. Choose the fan
driver by the motherboard's Super-I/O chip, regardless of CPU brand.

| Reading | Device | Preferred input |
|---|---|---|
| Intel CPU temperature | `coretemp` | `Package id 0` |
| AMD CPU temperature | [`k10temp`](https://docs.kernel.org/hwmon/k10temp.html) | `Tctl` (the cooling control temperature, which can differ from `Tdie`) |
| Pump RPM | Nuvoton `nct67*` or ITE `it86*` | The fan you select with `DH360D_FAN` |

If the CPU label is missing, the daemon uses the first temperature input on
that chip. It discovers both sensors at startup. After loading a driver,
restart the service with `sudo systemctl restart dh360d`.

### Fan drivers

Check the sensor names and fan inputs that Linux currently exposes.

```sh
cat /sys/class/hwmon/hwmon*/name
dh360d-daemon --list-fans
```

**Nuvoton NCT67xx.** My ASUS WS X299 SAGE/10G only exposed its seven fan
inputs after `sudo modprobe nct6775`. The installer tries this if neither
`nct67*` nor `it86*` is visible. It adds the boot configuration only if
`nct67*` appears and preserves any existing file.

**ITE IT86xx.** If `it86*` is already visible, the installer skips the
Nuvoton probe. If your ITE chip is missing, check whether your kernel's
[`it87` driver](https://docs.kernel.org/hwmon/it87.html) supports the exact
chip. On a supported board, try
`sudo modprobe it87` and repeat the checks above. The IT8689E setup in
[PR #2](https://github.com/gnu-gnu/darkflash-dh360d-lcd-linux/pull/2)
used an `it87` DKMS module. The installer leaves `it87` installation and
boot loading to you.

If you upgraded an ITE board from an older release, check
`/etc/modules-load.d/nct6775.conf`. The old installer added it on every
board. The new installer leaves existing files in place.

**Other controllers.** Use the full `fan*_input` path from `--list-fans` if
the controller does not match either prefix or if you need to select a
specific device. A short name selects the first matching controller.
Paths containing `hwmonN` can change after a reboot.

### Do not autodetect the pump as "the fastest fan"

Tempting, and wrong. Under load a radiator fan can spin up past the pump, and
the display would silently start reporting the wrong thing mid-benchmark.
`DH360D_FAN` is pinned explicitly for that reason.

Also worth knowing: in my own build the pump is wired to the **CPU_FAN**
header, not the pump header, because the pump header made the BIOS complain
about a missing CPU fan at every boot. That is my setup, not a general rule —
but it does mean "the pump is on the pump header" is not a safe assumption.
Check the header against your board's firmware readings. On my machine the
pump runs steadily around 2000–3500 rpm.

## The protocol

Full details and the reverse-engineering trail are in
[PROTOCOL.md](PROTOCOL.md). Short version:

```
115200 8N1, one 7-byte frame per second

74 03 [temp] [cpu] [rpm_hi] [rpm_lo] [ram]
```

Two traps worth repeating here:

**Every field is sent `XOR 2`.** Send raw values and the display shows each
number with bit 1 flipped. That reads as an inconsistent ±2 error — 25 shows
as 27 but 50 shows as 48 — which sends you hunting for a calibration offset
that does not exist. In binary it is one flipped bit and ten out of ten
observations fit.

**RPM comes before RAM**, not after. The other public DH360D project
documents the opposite order. Get it wrong and temperature and CPU still look
perfect, because they sit right behind the header — only the tail corrupts,
with garbled glyphs in the RAM cell and a fan reading that jumps between
5127, 807 and 3487 while you hold the input constant.

That project also states the LCD ignores incoming RPM and shows its own
sensor. Not on this unit — whatever you send is displayed verbatim.

## Troubleshooting

**Screen blank.** Usually the port moved, not a crashed daemon.

```sh
systemctl status dh360d
sudo systemctl stop dh360d
sudo /usr/local/bin/dh360d-daemon -v     # prints sources and every frame
sudo systemctl start dh360d
```

The manual `-v` command runs outside systemd. To test the pump too, pass
your fan setting explicitly, e.g. `sudo env DH360D_FAN=fan2 dh360d-daemon -v`.

**RPM shows 0.** Run `dh360d-daemon --list-fans`. If the pump is missing,
check the [fan driver](#fan-drivers). Otherwise, verify `DH360D_FAN` in
`/etc/default/dh360d` and restart the service. An unset value sends 0.

**Numbers off by 2.** Something is sending raw values without the `XOR 2`
compensation.

**Only RAM and fan look wrong.** Field order — see above.

## Compatibility

### Sensor configurations

| Motherboard | CPU temperature | Pump RPM | Tested by |
|---|---|---|---|
| ASUS WS X299 SAGE/10G | Intel Core i9-10900X, `coretemp` | Nuvoton NCT6796D, `nct6775` | Maintainer |
| Gigabyte B550 AORUS ELITE AX V2 | AMD Ryzen, `k10temp` | ITE IT8689E, `it87` DKMS | [ranovak608 in PR #2](https://github.com/gnu-gnu/darkflash-dh360d-lcd-linux/pull/2) |

### Original protocol test environment

I measured the frame layout and `XOR 2` behavior on the following system.
Other LCD variants may use a different protocol.

| | |
|---|---|
| Cooler | darkFlash DH360D |
| LCD device | USB `1f3a:0008`, WCH CDC-ACM, `cdc_acm` driver |
| Motherboard | ASUS WS X299 SAGE/10G (BIOS 4801) |
| Super-I/O | Nuvoton NCT6796D (`nct6775` driver, manually loaded) |
| CPU | Intel Core i9-10900X, 20 threads |
| RAM | 128 GB |
| OS | Ubuntu 24.04.4 LTS |
| Kernel | 6.8.0-137-generic |
| Python | 3.12.3 |
| pyserial | 3.5 |
| systemd | 255 |
| Pump header | wired to **CPU_FAN**, reads as `nct6796/fan2` |

Kernel support for the sensor chip and the pump header assignment vary by
motherboard. Check both before copying the fan setting from this example.

### Other models

Other darkFlash coolers use entirely different hardware — the DN360D is a HID
device (`5131:2007`), not serial — so this will not work there. If you have a
different model that also enumerates as `1f3a:0008`, `tools/probe.py` will
tell you quickly whether the layout matches. Reports welcome, especially if
the field order turns out to differ again.

**WAVE DV360S MAX:** A user reported successful Linux operation on their particular darkFlash WAVE DV360S MAX unit in [issue #1](https://github.com/gnu-gnu/darkflash-dh360d-lcd-linux/issues/1). This is a separate implementation, not confirmation that this daemon supports the MAX. This project's confirmed DH360D unit uses USB `1f3a:0008`, CDC-ACM serial transport, and 7-byte status frames; the reported MAX unit uses USB `1800:3008`, HID transport with CRT/DRA framing, and a 480×480 display.

The reporter found this project's explanation of the host-side daemon approach helpful and shared a working Linux setup for their MAX unit. They also plan to publish their MAX-specific implementation. See the issue for details of the reported setup.

## Running the tests

GitHub Actions runs the regression suite on pull requests and pushes to
`main`. To run the same checks on Linux, use Python 3, `dash` and standard
Linux command-line tools from the repository root.

```sh
dash -n install.sh
dash -n uninstall.sh
python3 -m unittest discover -s tests -v
```

Run as a regular user. The tests use temporary directories for installation
and sensor files, with stand-ins for system services, module loading and
`pyserial`. They check the LCD frame bytes without a connected cooler.
Actual driver loading, service startup and the physical display still need
hardware testing.

## Related projects

- [bijang5353/darkflash-dh360d-linux](https://github.com/bijang5353/darkflash-dh360d-linux) — same `1f3a:0008` device; the starting point for the frame structure, though the field order differs from what we measured
- [clarkse/dh360d](https://github.com/clarkse/dh360d) — CH340 (`1a86:7523`) variant with `[CMD][LEN][DATA]` framing
- [dipeshdulal/darkflash-dn360d-led-driver](https://github.com/dipeshdulal/darkflash-dn360d-led-driver) — DN360D, USB HID, unrelated protocol

## License

MIT
