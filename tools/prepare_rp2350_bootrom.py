"""Prepare the official RP2350 A2 ROM locally; no ROM bytes are packaged."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
REVISION = 'A2'
URL = 'https://github.com/raspberrypi/pico-bootrom-rp2350/releases/download/A2/bootrom-combined.bin'
ROM_SHA256 = '196c503fbb17b2ad21a1f496574786af698f9376af9a5f79e5e75293c9e12191'
ROM_SIZE = 32768


def validate(data: bytes) -> bytes:
    if len(data) != ROM_SIZE or hashlib.sha256(data).hexdigest() != ROM_SHA256:
        raise ValueError('ROM does not match the pinned official RP2350 A2 combined image')
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', type=Path, help='Use an already downloaded official combined binary')
    parser.add_argument('--output', type=Path, default=ROOT / '.tools/bootrom-rp2350-a2.bin')
    args = parser.parse_args()
    try:
        if args.image:
            data = args.image.read_bytes()
        else:
            with urllib.request.urlopen(URL, timeout=45) as response:
                data = response.read(ROM_SIZE + 1)
        validate(data)
    except (OSError, ValueError) as error:
        raise SystemExit(str(error)) from error
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_name(args.output.name + '.tmp')
    try:
        temporary.write_bytes(data)
        temporary.replace(args.output)
    finally:
        temporary.unlink(missing_ok=True)
    print(f'Prepared {args.output} ({ROM_SIZE} bytes, RP2350 {REVISION}, SHA256 {ROM_SHA256})')


if __name__ == '__main__':
    main()
