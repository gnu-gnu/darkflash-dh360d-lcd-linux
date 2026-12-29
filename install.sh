#!/bin/sh
# Install the dh360d LCD daemon and its systemd/udev glue.
set -eu

if [ "$(id -u)" -ne 0 ]; then
    echo "run as root: sudo ./install.sh" >&2
    exit 1
fi

SRC=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

if ! python3 -c 'import serial' 2>/dev/null; then
    echo "missing dependency: pyserial" >&2
    echo "  Debian/Ubuntu: sudo apt install python3-serial" >&2
    echo "  Fedora:        sudo dnf install python3-pyserial" >&2
    echo "  Arch:          sudo pacman -S python-pyserial" >&2
    exit 1
fi

install -m 755 "$SRC/dh360d-daemon"                 /usr/local/bin/dh360d-daemon
install -m 644 "$SRC/systemd/dh360d.service"        /etc/systemd/system/dh360d.service
install -m 644 "$SRC/udev/99-darkflash-lcd.rules"   /etc/udev/rules.d/99-darkflash-lcd.rules

# Never clobber an existing config - DH360D_FAN is per-machine.
if [ -e /etc/default/dh360d ]; then
    echo "keeping existing /etc/default/dh360d"
else
    install -m 644 "$SRC/systemd/dh360d.default" /etc/default/dh360d
fi

# The motherboard determines the fan driver, independently of the CPU.
has_hwmon() {
    grep -qs "^$1" /sys/class/hwmon/hwmon*/name
}

# Keep probing for boards that do not autoload nct6775 (e.g. ASUS X299).
if ! has_hwmon nct67 && ! has_hwmon it86; then
    modprobe nct6775 2>/dev/null || true
fi

if has_hwmon nct67; then
    conf=/etc/modules-load.d/nct6775.conf
    if [ -e "$conf" ] || [ -L "$conf" ]; then
        echo "keeping existing $conf"
    else
        install -m 644 "$SRC/modules-load/nct6775.conf" "$conf"
    fi
elif has_hwmon it86; then
    echo "Detected ITE it86xx. Keeping the existing fan driver setup."
else
    echo "No nct67xx or it86xx sensor detected. Check --list-fans for absolute paths."
    echo "For ITE it86xx, check it87 support for your board and kernel (see README)."
fi

udevadm control --reload-rules
udevadm trigger --subsystem-match=tty

systemctl daemon-reload
systemctl enable --now dh360d

echo
systemctl --no-pager --lines=0 status dh360d || true
echo
echo "Installed. Now pick your pump fan:"
echo "    dh360d-daemon --list-fans"
echo "    sudoedit /etc/default/dh360d      # set DH360D_FAN"
echo "    sudo systemctl restart dh360d"
