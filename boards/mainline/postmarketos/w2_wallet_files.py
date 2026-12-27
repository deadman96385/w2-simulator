"""Local Ticket metadata and reviewed imports from Pictures."""
from dataclasses import dataclass
from datetime import datetime, timezone
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import tempfile
import time
from uuid import uuid4

from PIL import Image, ImageOps

from w2_records import documents, read_bytes, INVALID, require
from w2_services import file_stamp, save
from w2_trip import epoch, local, string

MAX_BYTES = 4*1024*1024
IMAGE_ERRORS = INVALID + (Image.DecompressionBombError, SyntaxError, EOFError)
EXTENSIONS = ('.png', '.jpg', '.jpeg')


@dataclass(frozen=True)
class Ticket:
    name: str
    title: str
    expires: float
    picture: str
    stamp: tuple
    image_stamp: tuple | None
    problem: str = ''

    def state(self):
        if self.expires <= time.time():
            return 'Expired'
        return self.problem

    def unchanged(self):
        try:
            return (file_stamp(local(self.name)) == self.stamp
                    and file_stamp(local(self.picture)) == self.image_stamp)
        except INVALID:
            return False


def picture_file(name):
    root = Path.home()/'Pictures'
    require(not root.is_symlink() and string(name, 220) == name and not name.startswith('.'))
    require(Path(name).name == name and '/' not in name and '\\' not in name)
    path = root/name
    require(path.suffix.lower() in EXTENSIONS and not path.is_symlink())
    return path


def pictures():
    root = Path.home()/'Pictures'
    require(not root.is_symlink() and (not root.exists() or root.is_dir()))
    rows = []
    for path in sorted(root.glob('*')):
        if path.name.startswith('.') or path.suffix.lower() not in EXTENSIONS:
            continue
        try:
            stamp = file_stamp(picture_file(path.name))
            if stamp and 0 < stamp[2] <= MAX_BYTES:
                rows.append((path.name, stamp))
        except INVALID:
            continue
    return rows


def check_signature(header):
    # Random bytes otherwise trigger Pillow's full plugin scan on the watch.
    require(header.startswith((b'\x89PNG\r\n\x1a\n', b'\xff\xd8\xff')))


def ticket(name):
    path = local(name)
    require(name == path.name and name.endswith('.card.json'))
    stamp = file_stamp(path)
    require(stamp)
    data = json.loads(read_bytes(path, 32768))
    if data['kind'] != 'Ticket':
        return None
    require(type(data['version']) is int and data['version'] == 1)
    title = string(data['title'])
    expires = epoch(data['expires'])
    time.localtime(expires)
    picture = local(data['file'])
    require(picture.name == data['file'] and picture.suffix.lower() in EXTENSIONS and not picture.is_symlink())
    image_stamp = file_stamp(picture)
    issue = ''
    if not image_stamp:
        issue = 'Missing image'
    elif not 0 < image_stamp[2] <= MAX_BYTES:
        issue = 'Check image'
    else:
        try:
            with picture.open('rb') as source:
                check_signature(source.read(8))
                source.seek(0)
                with Image.open(source, formats=('PNG', 'JPEG')) as image:
                    check_image(image)
        except IMAGE_ERRORS:
            issue = 'Check image'
    require(file_stamp(path) == stamp)
    return Ticket(name, title, expires, picture.name, stamp, image_stamp, issue)


def pass_index():
    folder = documents()
    require(not folder.exists() or folder.is_dir())
    rows = []
    rejected = 0
    for path in sorted(folder.glob('*.card.json')):
        if path.name.startswith('.'):
            continue
        try:
            item = ticket(path.name)
            if item is not None:
                rows.append(item)
        except IMAGE_ERRORS:
            rejected += 1
    return rows, rejected


def check_image(image):
    require(image.width*image.height <= 4_000_000 and image.format in ('PNG', 'JPEG'))
    require(not getattr(image, 'is_animated', False))


def decode(path, stamp):
    require(stamp and file_stamp(path) == stamp)
    raw = read_bytes(path, MAX_BYTES)
    require(file_stamp(path) == stamp)
    check_signature(raw[:8])
    with Image.open(BytesIO(raw), formats=('PNG', 'JPEG')) as original:
        check_image(original)
        original.load()
        image = ImageOps.exif_transpose(original)
        if image.mode in ('RGBA', 'LA') or 'transparency' in image.info:
            image = image.convert('RGBA')
            rgb = Image.new('RGB', image.size, 'white')
            rgb.paste(image, mask=image.getchannel('A'))
        else:
            rgb = image.convert('RGB')
        rgb.info.clear()
        return rgb


def preview(name, stamp):
    try:
        image = decode(picture_file(name), stamp)
        image.thumbnail((240, 145), Image.Resampling.LANCZOS)
        return image
    except IMAGE_ERRORS:
        return None


def open_ticket(row):
    if row.state():
        return None, row.state()
    if not row.unchanged():
        return None, 'Changed · refresh'
    try:
        image = decode(local(row.picture), row.image_stamp)
        if not row.unchanged():
            return None, 'Changed · refresh'
        # Scale once from the original, preserving contrast around narrow bars.
        image.thumbnail((360, 246), Image.Resampling.LANCZOS)
        return image, ''
    except IMAGE_ERRORS:
        return None, 'Check image'


def import_pass(name, stamp, title, until):
    """Publish the image first. Only a complete pair may appear in the stack."""
    try:
        require(string(title, 48) == title)
        image = decode(picture_file(name), stamp)
    except IMAGE_ERRORS:
        return None, 'Select image again'
    try:
        buffer = BytesIO()
        image.save(buffer, format='PNG')
        raw = buffer.getvalue()
        if len(raw) > MAX_BYTES:
            return None, 'Use a smaller image'
        folder = documents()
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if shutil.disk_usage(folder).free < len(raw)+1024*1024:
            return None, 'Free up space'
        stem = 'pass-'+uuid4().hex
        dest = folder/(stem+'.png')
        path = folder/(stem+'.card.json')
        expires = datetime.fromtimestamp(until, timezone.utc).isoformat(timespec='seconds')
        text = json.dumps(dict(kind='Ticket', version=1, title=title, expires=expires, file=dest.name))
        with tempfile.NamedTemporaryFile(dir=folder, prefix='.wallet-') as temp:
            temp.write(raw)
            temp.flush()
            os.fsync(temp.fileno())
            if file_stamp(picture_file(name)) != stamp:
                return None, 'Select image again'
            if until <= time.time():
                return None, 'Check end time'
            os.link(temp.name, dest)
            try:
                save(path, text, replace=False)
            except OSError:
                # Directory sync can fail after the pair is already visible.
                if not path.exists() or path.is_symlink() or read_bytes(path, 32768) != text.encode():
                    if os.path.samestat(os.stat(dest, follow_symlinks=False), os.fstat(temp.fileno())):
                        dest.unlink()
                    raise
        return path.name, ''
    except INVALID:
        return None, 'Check storage'
