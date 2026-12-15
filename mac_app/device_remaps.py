"""macOS's per-device Modifier Keys remaps (System Settings > Keyboard > Keyboard Shortcuts >
Modifier Keys), undone for keys going to a PC.

A remap is applied below the event tap: a mouse whose Control is set to Command posts Command, and
nothing in the event says it was Control. That is what the remap is for on this Mac (a mouse macro's
Control-C copies here), but a PC is then sent the Windows key where the macro pressed Control. Each
key event does carry the HID service that sent it (field 87, its registry ID, as `hidutil list`
prints it); with the remaps macOS saved for that device, the modifier the device itself sent can be
told, and named on the wire to a PC instead (bridge.QuartzEventTranslator, `hid_source`).

Read off the event-tap thread: the services and remaps are loaded in the background, at start and
again (at most every REFRESH_SECONDS) when a key comes from a service not yet known."""

import logging
import plistlib
import re
import subprocess
import threading
import time
from typing import Callable, Dict, Optional, Tuple

LOGGER = logging.getLogger("Beamer")

# CGEventField 87: the registry ID of the IOHIDService that posted the event. Not in Apple's
# headers; mouse utilities read it for the same reason.
SENDER_FIELD = 87
REFRESH_SECONDS = 10.0
MAPPING_KEY = re.compile(r"^com\.apple\.keyboard\.modifiermapping\.(\d+)-(\d+)-\d+$")

# Keyboard-page usages of the modifiers (HID usage table page 7) and their Mac keycodes.
_USAGE_KEYCODES = {
    0xE0: 0x3B,  # left control
    0xE1: 0x38,  # left shift
    0xE2: 0x3A,  # left option
    0xE3: 0x37,  # left command
    0xE4: 0x3E,  # right control
    0xE5: 0x3C,  # right shift
    0xE6: 0x3D,  # right option
    0xE7: 0x36,  # right command
}
_KEYBOARD_PAGE = 7


def _keycode(value) -> Optional[int]:
    if type(value) is not int or value >> 32 != _KEYBOARD_PAGE:
        return None
    return _USAGE_KEYCODES.get(value & 0xFFFFFFFF)


def inverse_remaps(preferences: dict) -> Dict[Tuple[int, int], Dict[int, int]]:
    """{(vendor, product): {keycode posted: keycode the device sent}} from the global preferences'
    modifier mappings. A key two others are mapped to cannot be told apart, so it is left out, as
    is anything off the modifier usages (Fn, caps lock) and a key mapped to itself."""
    found: Dict[Tuple[int, int], Dict[int, int]] = {}
    for key, pairs in (preferences or {}).items():
        match = MAPPING_KEY.match(str(key))
        if match is None or not isinstance(pairs, list):
            continue
        sources: Dict[int, list] = {}
        for pair in pairs:
            if not isinstance(pair, dict):
                continue
            source = _keycode(pair.get("HIDKeyboardModifierMappingSrc"))
            posted = _keycode(pair.get("HIDKeyboardModifierMappingDst"))
            if source is None or posted is None or source == posted:
                continue
            sources.setdefault(posted, []).append(source)
        # The device's own key of the posted kind, left as itself, posts the same code: it is read as
        # the remapped one, which is what a mouse whose Control was made Command presses.
        mapped = {posted: found_sources[0] for posted, found_sources in sources.items() if len(found_sources) == 1}
        if mapped:
            found[(int(match.group(1)), int(match.group(2)))] = mapped
    return found


def parse_services(listing: str) -> Dict[int, Tuple[int, int]]:
    """{registry ID: (vendor, product)} from `hidutil list`'s services table."""
    services = {}
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) < 6 or not fields[0].startswith("0x"):
            continue
        try:
            vendor, product, registry = int(fields[0], 16), int(fields[1], 16), int(fields[5], 16)
        except ValueError:
            continue
        services[registry] = (vendor, product)
    return services


def _read_preferences() -> dict:
    exported = subprocess.run(["/usr/bin/defaults", "-currentHost", "export", "-g", "-"],
                              capture_output=True, timeout=10, check=True).stdout
    return plistlib.loads(exported)


def _read_services() -> str:
    return subprocess.run(["/usr/bin/hidutil", "list"], capture_output=True, text=True, timeout=10,
                          check=True).stdout


class DeviceRemaps:
    def __init__(self, read_preferences: Callable[[], dict] = _read_preferences,
                 read_services: Callable[[], str] = _read_services, clock=time.monotonic, spawn=None):
        self._read_preferences = read_preferences
        self._read_services = read_services
        self._clock = clock
        self._spawn = spawn or (lambda target: threading.Thread(target=target, name="Beamer-device-remaps",
                                                                 daemon=True).start())
        self._lock = threading.Lock()
        self._services: Dict[int, Tuple[int, int]] = {}
        self._remaps: Dict[Tuple[int, int], Dict[int, int]] = {}
        self._loading = False
        self._loaded_at: Optional[float] = None
        self._told = set()

    def start(self) -> None:
        self._refresh()

    def source(self, sender, keycode: int) -> Optional[int]:
        """The keycode `sender` (an event's SENDER_FIELD) sent where macOS posted `keycode`, or None
        when its device has no remap for it. Never blocks: an unknown sender asks for a reload."""
        if type(sender) is not int or sender <= 0:
            return None
        with self._lock:
            device = self._services.get(sender)
            remaps = self._remaps.get(device) if device is not None else None
        if device is None:
            self._refresh()
            return None
        if sender not in self._told:
            self._told.add(sender)
            LOGGER.info("Modifier keys arrive from HID service 0x%x, device %04x:%04x%s", sender, device[0],
                        device[1], " (remapped in macOS)" if remaps else "")
        source = (remaps or {}).get(keycode)
        if source is not None and (device, keycode) not in self._told:
            self._told.add((device, keycode))
            LOGGER.info("Modifier keycode 0x%02x from device %04x:%04x is macOS's remap of 0x%02x; "
                        "PCs are sent the key the device pressed", keycode, device[0], device[1], source)
        return source

    def _refresh(self) -> None:
        with self._lock:
            if self._loading or (self._loaded_at is not None
                                 and self._clock() - self._loaded_at < REFRESH_SECONDS):
                return
            self._loading = True
        self._spawn(self._load)

    def _load(self) -> None:
        try:
            services = parse_services(self._read_services())
            remaps = inverse_remaps(self._read_preferences())
        except Exception:
            LOGGER.exception("Could not read the keyboards' modifier remaps")
            services, remaps = None, None
        with self._lock:
            if services is not None:
                self._services, self._remaps = services, remaps
                if remaps:
                    LOGGER.info("Modifier remaps undone for PCs: %s", ", ".join(
                        f"{vendor:04x}:{product:04x}" for vendor, product in sorted(remaps)))
            self._loaded_at = self._clock()
            self._loading = False
