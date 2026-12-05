#!/usr/bin/env bash
# OpenRGB from the distribution's own packages (they bring the udev rules that let a user reach
# the USB devices), and i2c-dev loaded at boot, for the motherboard's SMBus. Root through pkexec:
# Plasma asks for the password.
set -euo pipefail

if command -v dnf >/dev/null; then pkg="dnf install -y openrgb"
elif command -v apt-get >/dev/null; then pkg="apt-get install -y openrgb"
elif command -v pacman >/dev/null; then pkg="pacman -S --noconfirm openrgb"
elif command -v zypper >/dev/null; then pkg="zypper --non-interactive install OpenRGB"
else echo "no known package manager: install OpenRGB by hand" >&2; exit 1
fi

pkexec bash -c "$pkg && echo i2c-dev > /etc/modules-load.d/i2c-dev.conf && modprobe i2c-dev"
