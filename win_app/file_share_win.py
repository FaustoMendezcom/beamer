"""The Windows app's name for core.file_share, which the Mac shares: this module is that module, so
anything set on one is set on the other."""

import sys

from core import file_share

sys.modules[__name__] = file_share
