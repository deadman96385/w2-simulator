"""Durable text writes shared by watch services and local workout files."""
import os
from pathlib import Path
import tempfile


def save(path, text, *, replace=True):
    path = Path(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode='w', encoding='utf8') as f:
        try:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            if replace:
                os.replace(f.name, path)
            else:
                os.link(f.name, path)
            fd = os.open(path.parent, os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            Path(f.name).unlink(missing_ok=True)
