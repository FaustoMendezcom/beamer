"""Files between the Mac and its peers (WIRE.md section 10, files): clipboard_files_mac against a
fake pasteboard, so the suite leaves the machine's clipboard alone, and the Mac's wiring of
core.file_share -- the `files` capability, offers from either link, fetching when input arrives
here, and where an offer is sent and fetched from."""

import logging
import os
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import AppKit

import bridge
import clipboard_files_mac
import clipboard_mac
import kvm_bridge_app
import windows_input
from core import protocol

PEER = bytes(range(21, 37))
OTHER = bytes(range(41, 57))
OFFER = bytes(range(1, 17))


class FakeURL:
    def __init__(self, path):
        self._path = path

    def path(self):
        return self._path


class FakeBoard:
    def __init__(self, urls=None, count=5):
        self.urls = urls
        self.count = count
        self.written = None
        self.cleared = 0
        self.asked = None

    def changeCount(self):
        return self.count

    def readObjectsForClasses_options_(self, classes, options):
        self.asked = (classes, options)
        return self.urls

    def clearContents(self):
        self.cleared += 1
        self.count += 1
        return self.count

    def writeObjects_(self, objects):
        self.written = [str(url.path()) for url in objects]
        self.count += 1
        return True


class PasteboardFilesTests(unittest.TestCase):
    def use(self, board):
        fake = SimpleNamespace(
            NSPasteboard=SimpleNamespace(generalPasteboard=lambda: board), NSURL=AppKit.NSURL,
            NSPasteboardURLReadingFileURLsOnlyKey=AppKit.NSPasteboardURLReadingFileURLsOnlyKey)
        patcher = mock.patch.object(clipboard_files_mac, "AppKit", fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("_synced_count", "_written_count"):
            self.addCleanup(setattr, clipboard_mac, name, getattr(clipboard_mac, name))
        return board

    def test_finder_files_are_read_as_paths_and_only_file_urls_are_asked_for(self):
        board = self.use(FakeBoard([FakeURL("/Users/me/a.txt"), FakeURL("/Users/me/Photos")]))
        self.assertEqual(clipboard_files_mac.read_files(), ["/Users/me/a.txt", "/Users/me/Photos"])
        self.assertEqual(board.asked[1], {AppKit.NSPasteboardURLReadingFileURLsOnlyKey: True})

    def test_no_files_is_none(self):
        self.use(FakeBoard(None))
        self.assertIsNone(clipboard_files_mac.read_files())
        self.use(FakeBoard([]))
        self.assertIsNone(clipboard_files_mac.read_files())

    def test_received_files_replace_the_pasteboard_and_never_go_back_as_text(self):
        board = self.use(FakeBoard(count=10))
        count = clipboard_files_mac.write_files(["/tmp/in/a.txt", "/tmp/in/Photos"])
        self.assertEqual(board.cleared, 1)
        self.assertEqual(board.written, ["/tmp/in/a.txt", "/tmp/in/Photos"])
        self.assertEqual(count, board.count)
        self.assertEqual(clipboard_files_mac.sequence(), count)
        # The text and image sync counts them as written from the peer: nothing goes back.
        self.assertEqual(clipboard_mac._synced_count, count)
        self.assertEqual(clipboard_mac.write_stamp(), count)

    def test_expiry_clears_only_what_is_still_there(self):
        board = self.use(FakeBoard(count=7))
        self.assertFalse(clipboard_files_mac.clear_if(6))
        self.assertEqual(board.cleared, 0)
        self.assertTrue(clipboard_files_mac.clear_if(7))
        self.assertEqual(board.cleared, 1)

    def test_without_appkit_nothing_is_read_or_written(self):
        with mock.patch.object(clipboard_files_mac, "AppKit", None):
            self.assertEqual(clipboard_files_mac.sequence(), 0)
            self.assertIsNone(clipboard_files_mac.read_files())
            self.assertIsNone(clipboard_files_mac.write_files(["/x"]))
            self.assertFalse(clipboard_files_mac.clear_if(1))


class ControllerFilesTests(unittest.TestCase):
    def setUp(self):
        self.controller = object.__new__(bridge.KVMController)
        self.controller.logger = logging.getLogger("files-test")
        self.controller.on_files = mock.Mock()
        self.controller.on_input_here = mock.Mock()

    def link(self, caps):
        return SimpleNamespace(peer_id=protocol.id_text(PEER), caps=frozenset(caps), live=lambda: True)

    def test_the_mac_advertises_files(self):
        self.assertIn("files", bridge.CAPABILITIES)

    def test_an_offer_on_the_macs_own_link_reaches_the_share_with_the_peer_as_bytes(self):
        message = protocol.files_msg("offer", OFFER, count=2, total=10, label="Photos")
        self.controller._link_message(self.link({"files"}), message)
        self.controller.on_files.assert_called_once_with(PEER, ("offer", OFFER, 2, 10, "Photos", "paste"))

    def test_a_peer_that_never_said_files_is_ignored(self):
        self.controller._link_message(self.link(set()), protocol.files_msg("offer", OFFER, count=1, total=1, label="a"))
        self.controller.on_files.assert_not_called()

    def test_input_coming_home_fetches_and_going_away_does_not(self):
        self.controller._redirecting = False
        self.controller.shake = mock.Mock()
        self.controller.pointer = mock.Mock()
        self.controller._refresh_shake = mock.Mock()
        self.controller._shake_enabled = False
        self.controller.redirecting = True
        self.controller.on_input_here.assert_not_called()
        self.controller.redirecting = False
        self.controller.on_input_here.assert_called_once_with()
        self.controller.redirecting = False
        self.controller.on_input_here.assert_called_once_with()

    def test_a_failing_fetch_never_breaks_the_switch(self):
        self.controller.on_input_here.side_effect = RuntimeError("boom")
        with self.assertLogs("files-test", level="ERROR"):
            self.controller._input_here()


class DrivenFilesTests(unittest.TestCase):
    def setUp(self):
        self.listener = object.__new__(windows_input.WindowsInput)
        self.listener._controller = mock.Mock(on_files=mock.Mock())

    def test_an_offer_on_a_link_a_peer_opened_reaches_the_same_share(self):
        read = ("cancel", OFFER, 0, 0, "", "")
        self.listener._on_files(PEER, read)
        self.listener._controller.on_files.assert_called_once_with(PEER, read)

    def test_a_peer_taking_input_here_fetches_and_letting_go_does_not(self):
        self.listener._on_owner(PEER)
        self.listener._controller._input_here.assert_called_once_with()
        self.listener._on_owner(None)
        self.listener._controller._input_here.assert_called_once_with()


class AppFilesTests(unittest.TestCase):
    def setUp(self):
        self.app = object.__new__(kvm_bridge_app.TrayApp)
        self.own = SimpleNamespace(live=lambda: True, caps=frozenset({"files"}), post=mock.Mock(return_value=True))
        self.older = SimpleNamespace(live=lambda: True, caps=frozenset(), post=mock.Mock(return_value=True))
        self.server = SimpleNamespace(links=lambda: [PEER, OTHER], send=mock.Mock(return_value=True),
                                      caps_of=lambda peer: {"files"} if peer == OTHER else set())
        self.app.controller = SimpleNamespace(
            _peers_up={protocol.id_text(PEER): self.own, protocol.id_text(OTHER): self.older},
            book=SimpleNamespace(peers=lambda: [
                {"id": protocol.id_text(PEER), "name": "DESKTOP", "host": "192.168.1.240", "port": 24820, "token": "t"},
                {"id": protocol.id_text(OTHER), "name": "COR", "host": "", "token": "u"}]))
        self.app.windows_input = SimpleNamespace(server=self.server)

    def test_targets_are_every_peer_that_takes_files_over_either_link_once(self):
        self.assertEqual(sorted(self.app._file_targets()), sorted([PEER, OTHER]))

    def test_an_offer_goes_on_the_macs_own_link_else_on_the_one_the_peer_opened(self):
        message = protocol.files_msg("cancel", OFFER)
        self.app._send_files(PEER, message)
        self.own.post.assert_called_once_with(message)
        self.server.send.assert_not_called()
        self.app._send_files(OTHER, message)
        self.older.post.assert_not_called()
        self.server.send.assert_called_once_with(OTHER, message)

    def test_a_fetch_goes_to_the_pairings_address_and_needs_one(self):
        self.assertEqual(self.app._file_peer(PEER), ("192.168.1.240", 24820, "t", "DESKTOP"))
        self.assertIsNone(self.app._file_peer(OTHER))
        self.assertIsNone(self.app._file_peer(bytes(16)))


if __name__ == "__main__":
    unittest.main()
