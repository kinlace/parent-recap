"""Put a file written beside its place there whole, so no reader, and no run that stops, has half of it."""
from __future__ import annotations

import os
import time
from pathlib import Path


def put(partial: Path, path: Path) -> None:
    """Move `partial` to `path`, in place of the file there."""
    for attempt in range(50):
        try:
            os.replace(partial, path)
            return
        except PermissionError:  # Windows, while another process has the file open
            if attempt == 49:
                raise
            time.sleep(0.02)
