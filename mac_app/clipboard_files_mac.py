"""Files on the Mac's pasteboard: what Finder copied (file URLs), files received from a peer put
there for Finder to paste, and taking them off again when they expire. The Mac's counterpart of
clipboard_files_win, for core.file_share. Only names and sizes travel on a link; the files go on
a data connection (core.file_transfer).

Every read and write takes clipboard_mac's lock, as the text and image sync does, and a write is
recorded there too, so the received files' names are never sent back as text."""

import logging
from typing import List, Optional

import clipboard_mac

try:
    import AppKit
except ImportError:  # pragma: no cover - exercised only off macOS
    AppKit = None

LOGGER = logging.getLogger("Beamer")


def _pasteboard():
    return AppKit.NSPasteboard.generalPasteboard()


def sequence() -> int:
    """The pasteboard's change count: it moves whenever anything is copied."""
    if AppKit is None:
        return 0
    try:
        return int(_pasteboard().changeCount())
    except Exception:
        return 0


def read_files() -> Optional[List[str]]:
    """The paths Finder (or any app) put on the pasteboard as files, or None when it holds none."""
    if AppKit is None:
        return None
    try:
        with clipboard_mac._LOCK:
            urls = _pasteboard().readObjectsForClasses_options_(
                [AppKit.NSURL], {AppKit.NSPasteboardURLReadingFileURLsOnlyKey: True})
        paths = [str(url.path()) for url in (urls or []) if url is not None and url.path()]
        return paths or None
    except Exception:
        LOGGER.exception("Could not read the files on the pasteboard")
        return None


def write_files(paths: List[str]) -> Optional[int]:
    """Puts `paths` on the pasteboard as files for Finder to paste. The change count afterwards,
    which says whether the pasteboard still holds them later, or None when they could not be put."""
    if AppKit is None or not paths:
        return None
    try:
        with clipboard_mac._LOCK:
            pasteboard = _pasteboard()
            pasteboard.clearContents()
            urls = [AppKit.NSURL.fileURLWithPath_(path) for path in paths]
            if not pasteboard.writeObjects_(urls):
                return None
            count = int(pasteboard.changeCount())
        clipboard_mac.note_written(count)
        return count
    except Exception:
        LOGGER.exception("Could not put the received files on the pasteboard")
        return None


def clear_if(expected: int) -> bool:
    """Empties the pasteboard when it still holds what was written at `expected`, and says so."""
    if AppKit is None:
        return False
    try:
        with clipboard_mac._LOCK:
            pasteboard = _pasteboard()
            if int(pasteboard.changeCount()) != expected:
                return False
            pasteboard.clearContents()
        return True
    except Exception:
        LOGGER.exception("Could not take the expired files off the pasteboard")
        return False
