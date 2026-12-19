"""Bounded, isolated FatFs operations on a stable image owned by the worker."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from .sd_storage import staged, copy_image, SECTOR

READ_ONLY = ('list', 'preview', 'edit_text', 'download')
ERRORS = {1: 'Image I/O failed', 2: 'Invalid filesystem structure', 3: 'Drive unavailable',
          4: 'File not found', 5: 'Folder not found', 6: 'Invalid filename',
          7: 'Access denied, directory not empty or disk full', 8: 'Name already exists',
          10: 'Card is write protected', 13: 'Unformatted or unsupported filesystem',
          14: 'Cannot format this capacity with the selected filesystem'}


def check(rc):
    if rc:
        raise ValueError(ERRORS.get(rc, f'FatFs error {rc}'))


def _fat_op(image, sectors, host, action, path, new, fmt):
    from ._fatfs import ffi, lib
    check(lib.card_start(image, sectors, action not in READ_ONLY, fmt))
    path = path.encode()
    if action == 'list':
        check(lib.card_list(path))
        name = ffi.new('char[766]')
        size, directory = ffi.new('unsigned *'), ffi.new('int *')
        items = []
        while True:
            check(lib.card_next(name, size, directory))
            if name[0] == b'\0':
                break
            items.append((ffi.string(name).decode(), size[0], bool(directory[0])))
            if len(items) > 65536:
                raise ValueError('Directory exceeds the display limit')
        free, total, fat = [ffi.new('unsigned *') for _ in range(3)]
        check(lib.card_info(free, total, fat))
        return dict(items=items, free=free[0]*SECTOR, total=total[0]*SECTOR, fat=fat[0])
    if action in ('mkdir', 'delete'):
        check((lib.f_mkdir if action == 'mkdir' else lib.f_unlink)(path))
    elif action == 'rename':
        check(lib.f_rename(path, new.encode()))
    elif action in ('upload', 'create', 'replace', 'preview', 'edit_text', 'download'):
        if action == 'replace':
            check(lib.f_unlink(path))
        check(lib.card_transfer(path, host, action in ('upload', 'create', 'replace'),
                                8193 if action == 'edit_text' else 8192 if action == 'preview' else 0xffffffff))
    elif action != 'format':
        raise ValueError('Invalid FAT operation')


def _run(image, stream, args, writable):
    # A malformed chain cannot stall the simulator indefinitely. Pass descriptors
    # instead of letting names read from FAT select host filesystem paths.
    with image.open('r+b' if writable else 'rb') as f:
        fd = stream.fileno() if stream else -1
        try:
            result = subprocess.run([sys.executable, '-m', __name__, str(f.fileno()), str(fd)],
                input=json.dumps(args), text=True, capture_output=True, timeout=90,
                pass_fds=(f.fileno(), fd) if stream else (f.fileno(),))
        except subprocess.TimeoutExpired:
            raise ValueError('SD operation timed out. Check the image for corruption.') from None
        if result.returncode:
            raise ValueError(result.stderr.strip()[-500:] or 'Unable to read FAT volume')
        return json.loads(result.stdout)


def filesystem(media, action, *, path='/', new='', host=None, data=b'', fmt=0):
    if action == 'format':
        if fmt not in (16, 32) or fmt == 16 and media.size > 2**31 or fmt == 32 and media.size < 64*1024**2:
            raise ValueError('Unsupported FAT format for this capacity')
    elif fmt:
        raise ValueError('Unexpected format request')
    for item in (path, new) if action == 'rename' else (path,):
        if (not item.startswith('/') or any(x in item for x in ('\0', ':', '\\'))
                or any(x in ('.', '..') for x in item.split('/'))):
            raise ValueError('Invalid SD path')
    args = [media.sectors, action, path, new, fmt]
    with media.lock:
        image = media.ensure()
        if action == 'list':
            return _run(image, None, args, False)
        if action in ('preview', 'edit_text'):
            with tempfile.TemporaryFile() as f:
                _run(image, f, args, False)
                f.seek(0)
                return f.read(8193)
        if action == 'download':
            if host.resolve() == image.resolve():
                raise ValueError('Cannot overwrite the active SD image')
            with staged(host) as target, target.open('wb') as f:
                return _run(image, f, args, False)
        # Only replace a volume after every write, including close/sync, succeeds.
        with staged(image) as temp:
            if action == 'format':
                with temp.open('wb') as f:
                    f.truncate(media.size)
            else:
                copy_image(image, temp, media.size)
            if action in ('create', 'upload', 'replace'):
                if action == 'upload' and (not host.is_file() or host.stat().st_size > 0xffffffff):
                    raise ValueError('Choose a regular file smaller than 4 GiB')
                with (host.open('rb') if action == 'upload' else tempfile.TemporaryFile()) as f:
                    if action in ('create', 'replace'):
                        f.write(data)
                        f.seek(0)
                    _run(temp, f, args, True)
            else:
                _run(temp, None, args, True)
        media.modified()


if __name__ == '__main__':
    try:
        sectors, action, path, new, fmt = json.load(sys.stdin)
        print(json.dumps(_fat_op(int(sys.argv[1]), sectors, int(sys.argv[2]), action, path, new, fmt)))
    except Exception as e:
        sys.exit(str(e))
