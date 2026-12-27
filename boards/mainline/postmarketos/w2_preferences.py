"""Stage a settings snapshot before exposing a user-approved change."""
from copy import deepcopy
import json
import shutil
import time

from w2_services import save


def stage_preferences(w, draft):
    """Commit the whole change before exposing any of its routes to the UI."""
    if not w.compatible:
        raise ValueError('Newer settings')
    if w.target:
        text = json.dumps(draft)
        if shutil.disk_usage(w.prefs_file.parent).free < len(text.encode()) + 16384:
            raise ValueError('Free some space')
        try:
            save(w.prefs_file, text)
        except OSError:
            # A directory fsync can fail after replacement. Keep RAM aligned with disk.
            if w.prefs_file.read_text() != text:
                raise
            w.prefs_error = 'Check storage'
            w.retry_save = time.monotonic() + 30
        else:
            w.settings_saved()
        w.stored = deepcopy(draft)
