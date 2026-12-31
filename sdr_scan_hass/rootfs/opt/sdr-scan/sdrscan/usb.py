"""Сброс зависшего приёмника по USB: он отвечает на команды, но не присылает данные."""

from __future__ import annotations

import fcntl
import logging
import os
from pathlib import Path

log = logging.getLogger(__name__)

SYSFS, NODES = Path("/sys/bus/usb/devices"), Path("/dev/bus/usb")
IDS = {("0bda", "2832"), ("0bda", "2838")}
USBDEVFS_RESET = 0x5514


def _attribute(path: Path, name: str) -> str:
    try:
        return (path / name).read_text().strip()
    except OSError:
        return ""


def find_dongle(device: str) -> Path | None:
    """Файл устройства. Если приёмников несколько, нужный узнаём только по серийному номеру."""
    dongles = [p for p in sorted(SYSFS.glob("*"))
               if (_attribute(p, "idVendor"), _attribute(p, "idProduct")) in IDS]
    if len(dongles) > 1:
        dongles = [p for p in dongles if _attribute(p, "serial") == device]
    if len(dongles) != 1:
        return None
    bus, number = _attribute(dongles[0], "busnum"), _attribute(dongles[0], "devnum")
    return NODES / f"{int(bus):03d}" / f"{int(number):03d}" if bus.isdigit() and number.isdigit() else None


def reset_dongle(device: str) -> bool:
    node = find_dongle(device)
    if node is None:
        log.warning("сброс по USB невозможен: приёмник не найден или их несколько")
        return False
    try:
        descriptor = os.open(node, os.O_WRONLY)
        try:
            fcntl.ioctl(descriptor, USBDEVFS_RESET, 0)
        finally:
            os.close(descriptor)
    except OSError as e:
        log.warning("сброс приёмника по USB не удался: %s", e)
        return False
    log.info("приёмник сброшен по USB")
    return True
