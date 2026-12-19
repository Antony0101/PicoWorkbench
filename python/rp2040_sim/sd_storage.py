"""Persistent SD media shared by the circuit document and its simulation worker."""
from contextlib import contextmanager
from copy import copy
from dataclasses import dataclass
import errno
import hashlib
import os
from pathlib import Path
import re
import tempfile
from uuid import uuid4
from threading import RLock

SECTOR = 512
SIZES = (16, 32, 128, 512, 1024, 4096)
CHUNK = 1024 * 1024


def chunks(stream):
    """Yield aligned nonempty chunks. Skip sparse holes without depending on extent layout."""
    size = os.fstat(stream.fileno()).st_size
    start = 0
    sparse = hasattr(os, 'SEEK_DATA')
    while start < size:
        if sparse:
            try:
                start = os.lseek(stream.fileno(), start, os.SEEK_DATA) // CHUNK * CHUNK
            except OSError as e:
                if e.errno == errno.ENXIO:
                    break
                if e.errno not in (errno.EINVAL, errno.ENOTSUP):
                    raise
                sparse = False
        data = os.pread(stream.fileno(), min(CHUNK, size-start), start)
        if len(data) != min(CHUNK, size-start):
            raise OSError('SD image changed during read')
        if data.count(0) != len(data):
            yield start, data
        start += CHUNK


def copy_image(source, target, size):
    with source.open('rb') as src, target.open('wb') as dst:
        if os.fstat(src.fileno()).st_size != size:
            raise ValueError('SD image size does not match card capacity')
        dst.truncate(size)
        for offset, data in chunks(src):
            dst.seek(offset)
            dst.write(data)
        dst.flush()
        os.fsync(dst.fileno())


@contextmanager
def staged(path):
    """Do not expose an incomplete image or overwrite data on a failed transfer."""
    if path.exists() and not path.is_file():
        raise ValueError('Choose a regular file')
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.sd-', delete=False) as file:
        stage = Path(file.name)
    try:
        yield stage
        stage.replace(path)
    finally:
        stage.unlink(missing_ok=True)


@dataclass
class SDConfig:
    size_mib: int = 128
    image: str = ''
    inserted: bool = True
    write_protected: bool = False

    def __post_init__(self):
        self.validate()
        # A handle is session state, deliberately excluded from asdict and fingerprints.
        self.media = Media(self.size_mib * CHUNK)

    def validate(self):
        if type(self.size_mib) is not int or self.size_mib not in SIZES:
            raise ValueError('Unsupported SD capacity in MiB')
        if type(self.inserted) is not bool or type(self.write_protected) is not bool:
            raise ValueError('Invalid SD card switches')
        if not isinstance(self.image, str) or (self.image and not re.fullmatch(r'storage/[A-Za-z0-9_-]+\.img', self.image)):
            raise ValueError('SD images must be project-owned storage/*.img files')

    def __deepcopy__(self, memo):
        # Undo snapshots and the active simulation refer to the same physical card.
        return copy(self)

    def bind(self, root):
        if self.image and self.media.path is None:
            if not root:
                raise ValueError('A saved SD image needs a project folder')
            path = Path(root) / self.image
            if path.parent.is_symlink() or path.is_symlink():
                raise ValueError('SD image paths cannot use symbolic links')
            self.media.attach(path)
        return self.media


class Media:
    def __init__(self, size):
        self.token = uuid4().hex
        self.size = size
        self.sectors = size // SECTOR
        self.path = None
        self.temporary = False
        self.switches = None
        self.changed = False
        self.revision = 0
        self.lock = RLock()
        self._identity = None

    def attach(self, path):
        if not path.is_file() or path.is_symlink() or path.stat().st_nlink != 1 or path.stat().st_size != self.size:
            raise ValueError(f'Missing or invalid SD image {path}. Restore the correct {self.size//CHUNK} MiB image.')
        old = self.path if self.temporary else None
        self.path = path
        self.temporary = self.changed = False
        if old and old != path:
            old.unlink(missing_ok=True)

    def ensure(self):
        if self.path is None:
            with tempfile.NamedTemporaryFile(prefix='picoworkbench-sd-', suffix='.img', delete=False) as f:
                self.path = Path(f.name)
                self.temporary = True
                f.truncate(self.size)
        path = self.path
        if (not path.is_file() or path.is_symlink() or path.parent.is_symlink() or
                path.stat().st_size != self.size or path.stat().st_nlink != 1):
            raise ValueError(f'SD image unavailable or resized: {path}')
        return path

    def __del__(self):
        # A modified unsaved card remains recoverable even after removal from the circuit.
        if self.temporary and not self.changed:
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                pass

    def identity(self):
        with self.lock:
            path = self.ensure()
            stat = path.stat()
            key = (stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, self.revision)
            if self._identity is None or self._identity[0] != key:
                h = hashlib.sha256(self.size.to_bytes(8, 'little'))
                with path.open('rb') as f:
                    for offset, data in chunks(f):
                        h.update(offset.to_bytes(8, 'little'))
                        h.update(data)
                self._identity = key, h.hexdigest()
            return self._identity[1]

    def check(self, sector, count=1):
        if type(sector) is not int or type(count) is not int or sector < 0 or count < 1 or sector+count > self.sectors:
            raise ValueError('SD sector outside card')

    def read(self, sector, count=1):
        self.check(sector, count)
        with self.lock, self.ensure().open('rb') as f:
            f.seek(sector * SECTOR)
            data = f.read(count * SECTOR)
            if len(data) != count * SECTOR:
                raise OSError('Short SD image read')
            return data

    def modified(self):
        self.changed = True
        self.revision += 1

    def write(self, sector, data):
        if len(data) % SECTOR:
            raise ValueError('SD writes require whole 512-byte sectors')
        self.check(sector, len(data)//SECTOR)
        with self.lock, self.ensure().open('r+b', buffering=0) as f:
            f.seek(sector * SECTOR)
            if f.write(data) != len(data):
                raise OSError('Short SD image write')
            self.modified()

    def erase(self, first, last):
        self.check(first, last-first+1)
        with self.lock:
            for sector in range(first, last+1, CHUNK//SECTOR):
                self.write(sector, b'\xff' * (SECTOR * min(CHUNK//SECTOR, last-sector+1)))

    def flush(self):
        with self.lock, self.ensure().open('r+b') as f:
            os.fsync(f.fileno())

    def import_image(self, source):
        with self.lock:
            with staged(self.ensure()) as dest:
                if not source.is_file() or source.resolve() == self.path.resolve():
                    raise ValueError('Select another regular disk image to import')
                copy_image(source, dest, self.size)
            self.modified()

    def export_image(self, dest):
        with self.lock:
            if dest.resolve() == self.ensure().resolve():
                raise ValueError('Choose a destination outside the active image')
            with staged(dest) as tmp:
                copy_image(self.path, tmp, self.size)
