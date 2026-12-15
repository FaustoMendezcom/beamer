"""A device's Modifier Keys remap in macOS stays on the Mac; a PC is sent the key the device pressed.

The case that asked for it: a gaming mouse whose Control macOS makes Command (so its Control-C macro
copies on the Mac) sent Windows its Ctrl+Alt+G macro as Win+Alt+G."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import device_remaps

MOUSE = (1241, 64589)
MOUSE_SERVICE = 0x1000012C6
KEYBOARD_SERVICE = 0x1000009CF
# As `defaults -currentHost export -g -` has them on the Mac that reported it.
PREFERENCES = {
    "com.apple.keyboard.modifiermapping.0-0-0": [
        {"HIDKeyboardModifierMappingDst": 30064771296, "HIDKeyboardModifierMappingSrc": 30064771296},
        {"HIDKeyboardModifierMappingDst": 30064771303, "HIDKeyboardModifierMappingSrc": 30064771303},
    ],
    "com.apple.keyboard.modifiermapping.1241-64589-0": [
        {"HIDKeyboardModifierMappingDst": 30064771303, "HIDKeyboardModifierMappingSrc": 30064771300},
        {"HIDKeyboardModifierMappingDst": 30064771299, "HIDKeyboardModifierMappingSrc": 30064771296},
    ],
    "AppleLanguages": ["en-US"],
}
LISTING = """Services:
VendorID ProductID LocationID UsagePage Usage RegistryID  Transport Class                    Product          UserClass
0x4d9    0xfc4d    0x143000   1         6     0x1000012c6 USB       AppleUserHIDEventService USB Gaming Mouse AppleUserHIDEventDriver 0
0xc45    0x8008    0x121000   1         6     0x1000009cf USB       AppleUserHIDEventService USB-Keyboard     AppleUserHIDEventDriver 0
"""


def loaded():
    remaps = device_remaps.DeviceRemaps(read_preferences=lambda: PREFERENCES, read_services=lambda: LISTING,
                                        spawn=lambda target: target())
    remaps.start()
    return remaps


class InverseRemapTests(unittest.TestCase):
    def test_the_mouse_command_keys_are_its_control_keys(self):
        self.assertEqual(device_remaps.inverse_remaps(PREFERENCES), {MOUSE: {0x37: 0x3B, 0x36: 0x3E}})

    def test_two_keys_made_one_cannot_be_told_apart(self):
        both = {"com.apple.keyboard.modifiermapping.1-2-0": [
            {"HIDKeyboardModifierMappingDst": 30064771299, "HIDKeyboardModifierMappingSrc": 30064771296},
            {"HIDKeyboardModifierMappingDst": 30064771299, "HIDKeyboardModifierMappingSrc": 30064771298},
        ]}
        self.assertEqual(device_remaps.inverse_remaps(both), {})

    def test_anything_off_the_modifier_usages_is_left_alone(self):
        fn = {"com.apple.keyboard.modifiermapping.1-2-0": [
            {"HIDKeyboardModifierMappingDst": 0xFF00000003, "HIDKeyboardModifierMappingSrc": 30064771296},
            {"HIDKeyboardModifierMappingDst": 30064771299, "HIDKeyboardModifierMappingSrc": 30064771129},
            "not a pair"]}
        self.assertEqual(device_remaps.inverse_remaps(fn), {})

    def test_services_are_read_from_hidutil_list(self):
        self.assertEqual(device_remaps.parse_services(LISTING),
                         {MOUSE_SERVICE: MOUSE, KEYBOARD_SERVICE: (0xC45, 0x8008)})


class SourceTests(unittest.TestCase):
    def test_only_the_remapped_device_says_what_it_pressed(self):
        remaps = loaded()
        self.assertEqual(remaps.source(MOUSE_SERVICE, 0x37), 0x3B)
        self.assertIsNone(remaps.source(MOUSE_SERVICE, 0x3A))
        self.assertIsNone(remaps.source(KEYBOARD_SERVICE, 0x37))
        self.assertIsNone(remaps.source(0, 0x37))

    def test_an_unknown_service_reloads_at_most_every_few_seconds(self):
        now = [100.0]
        reads = []
        remaps = device_remaps.DeviceRemaps(read_preferences=lambda: PREFERENCES,
                                            read_services=lambda: reads.append(1) or LISTING,
                                            clock=lambda: now[0], spawn=lambda target: target())
        remaps.start()
        self.assertIsNone(remaps.source(0x999, 0x37))
        self.assertEqual(len(reads), 1)
        now[0] += device_remaps.REFRESH_SECONDS + 1
        remaps.source(0x999, 0x37)
        self.assertEqual(len(reads), 2)

    def test_a_failed_read_keeps_what_was_known(self):
        calls = []

        def services():
            calls.append(1)
            if len(calls) > 1:
                raise OSError("hidutil went away")
            return LISTING
        now = [0.0]
        remaps = device_remaps.DeviceRemaps(read_preferences=lambda: PREFERENCES, read_services=services,
                                            clock=lambda: now[0], spawn=lambda target: target())
        remaps.start()
        now[0] += device_remaps.REFRESH_SECONDS + 1
        with self.assertLogs("Beamer", "ERROR"):
            remaps.source(0x999, 0x37)
        self.assertEqual(remaps.source(MOUSE_SERVICE, 0x37), 0x3B)


try:
    import Quartz  # noqa: F401
except ImportError:  # pragma: no cover - the bridge needs PyObjC
    Quartz = None


@unittest.skipIf(Quartz is None, "the bridge runs on macOS only")
class BridgeTests(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import bridge
        from bridge_fakes import FakeQuartz
        self.bridge = bridge
        self.quartz = FakeQuartz
        self.translator = bridge.QuartzEventTranslator(FakeQuartz)
        self.translator.device_remaps = loaded()

    def command(self, down, sender=MOUSE_SERVICE):
        return {self.quartz.kCGKeyboardEventKeycode: 0x37, device_remaps.SENDER_FIELD: sender,
                "flags": (self.quartz.kCGEventFlagMaskCommand | 0x0008) if down else 0}

    def messages(self, down, sender=MOUSE_SERVICE):
        return self.translator.key_result(self.quartz.kCGEventFlagsChanged, self.command(down, sender),
                                          None, {}).messages

    def test_the_mouse_command_carries_its_control(self):
        self.assertEqual(self.messages(True), [{"type": "keydown", "data": {"key": "cmd", "hid_source": "ctrl"}}])
        self.assertEqual(self.messages(False), [{"type": "keyup", "data": {"key": "cmd", "hid_source": "ctrl"}}])

    def test_the_keyboard_command_is_left_as_it_is(self):
        self.assertEqual(self.messages(True, KEYBOARD_SERVICE), [{"type": "keydown", "data": {"key": "cmd"}}])
        self.assertEqual(self.messages(False, KEYBOARD_SERVICE), [{"type": "keyup", "data": {"key": "cmd"}}])

    def test_a_pc_is_sent_control_and_a_mac_command(self):
        from types import SimpleNamespace
        controller = SimpleNamespace(_sent_names={}, _key_style=lambda: "positional",
                                     cfg=SimpleNamespace(key_map="positional"))
        message = self.messages(True)[0]
        pc = SimpleNamespace(peer_id="pc", peer_platform="windows", caps=())
        mac = SimpleNamespace(peer_id="mac", peer_platform="macos", caps=())
        for_peer = self.bridge.KVMController._for_peer
        self.assertEqual(for_peer(controller, message, pc), {"type": "keydown", "data": {"key": "ctrl"}})
        self.assertEqual(for_peer(controller, message, mac), {"type": "keydown", "data": {"key": "cmd"}})


if __name__ == "__main__":
    unittest.main()
