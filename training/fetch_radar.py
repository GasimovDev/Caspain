"""
Downloads the labelled radar images and shrinks them on the way.

    python fetch_radar.py oil|lookalike|plain <folder>

The three archives hold 87 GB, and each is one solid block, so no single image can be asked
for. This reads an archive from start to end, cuts out each image as it appears, averages it
from 10 m to 40 m pixels and writes only that (1 MB). Nothing else is kept. At the end the
checksum of everything that went by is compared with the published one.
"""

from __future__ import annotations

import hashlib
import io
import lzma
import sys
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Iterator, Tuple

import numpy as np
import py7zr
import requests
from rasterio.io import MemoryFile

ARCHIVES = {
    "oil": ("8346860", "01_Train_Val_Oil_Spill_images", "e2a6a5b473ca587474d8daee9cd54e10"),
    "lookalike": ("8253899", "01_Train_Val_Lookalike_images", "e0af26e0b2ad7979b889a91ed5df9a41"),
    "plain": ("8253899", "01_Train_Val_No_Oil_Images", "6836df2bea59ebb73479ffea71828e14"),
}
SHRINK = 4                 # 10 m to 40 m
PART = 64 * 1024 * 1024    # the server needs 10 seconds before it begins to send, so not smaller
AT_ONCE = 6                # parts of one archive on their way at the same time


def ask(url: str, first: int, last: int) -> Tuple[bytes, int]:
    """The bytes from `first` to `last`, both included, and the size of the whole file.

    Tries again when the server is busy.
    """
    for wait in (2, 5, 15, 30, 60, 60, 120, None):
        try:
            answer = requests.get(url, headers={"Range": f"bytes={first}-{last}"}, timeout=(30, 120))
            if answer.status_code == 206 and len(answer.content) == last - first + 1:
                return answer.content, int(answer.headers["content-range"].split("/")[1])
            problem = f"status {answer.status_code}, {len(answer.content)} bytes"
        except requests.RequestException as error:
            problem = type(error).__name__
        if wait is None:
            raise OSError(f"bytes {first} to {last} did not arrive: {problem}")
        time.sleep(wait)


def parts(url: str, size: int) -> Iterator[bytes]:
    """The whole file in order. A few parts are fetched ahead."""
    with ThreadPoolExecutor(AT_ONCE) as pool:
        waiting: deque = deque()
        starts = iter(range(0, size, PART))
        for start in starts:
            waiting.append(pool.submit(ask, url, start, min(size, start + PART) - 1))
            if len(waiting) > AT_ONCE:
                yield waiting.popleft().result()[0]
        while waiting:
            yield waiting.popleft().result()[0]


class Remote(io.RawIOBase):
    """Just enough of a file for py7zr to read the list of contents, which is at the end."""

    def __init__(self, url: str):
        super().__init__()
        self.url, self.position = url, 0
        self.size = ask(url, 0, 0)[1]

    def seekable(self) -> bool: return True
    def readable(self) -> bool: return True
    def writable(self) -> bool: return False
    def tell(self) -> int: return self.position

    def seek(self, offset: int, whence: int = 0) -> int:
        self.position = {0: 0, 1: self.position, 2: self.size}[whence] + offset
        return self.position

    def read(self, count: int = -1) -> bytes:
        last = self.size if count < 0 else min(self.size, self.position + count)
        data = ask(self.url, self.position, last - 1)[0] if last > self.position else b""
        self.position += len(data)
        return data

    def readinto(self, buffer) -> int:
        data = self.read(len(buffer))
        buffer[:len(data)] = data
        return len(data)


def shrink(db: np.ndarray, by: int = SHRINK) -> np.ndarray:
    """Averages the power of `by` times `by` pixels. NaN where more than half of them have no value."""
    height, width = db.shape[0] // by * by, db.shape[1] // by * by
    blocks = db[:height, :width].astype(np.float32).reshape(height // by, by, width // by, by)
    known = np.isfinite(blocks)
    power = np.where(known, 10 ** (np.where(known, blocks, 0) / 10), 0).sum(axis=(1, 3))
    count = known.sum(axis=(1, 3))
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(count * 2 >= by * by, 10 * np.log10(power / count), np.nan).astype(np.float16)


def read_image(data: bytes) -> Tuple[np.ndarray, np.ndarray, str]:
    """VH and VV at 40 m, the place of the 10 m pixels, and the map projection."""
    with MemoryFile(data) as memory, memory.open(driver="GTiff") as source:
        if source.count != 2:
            raise ValueError(f"{source.count} bands instead of 2")
        return np.stack([shrink(band) for band in source.read()]), np.array(source.transform)[:6], str(source.crs)


def main(kind: str, folder: Path) -> None:
    record, name, published = ARCHIVES[kind]
    url = f"https://zenodo.org/records/{record}/files/{name}.7z"
    target = folder / kind
    target.mkdir(parents=True, exist_ok=True)

    remote = Remote(url)
    archive = py7zr.SevenZipFile(io.BufferedReader(remote, 1 << 20))
    streams = archive.header.main_streams
    files = [file for file in archive.files if not file.is_directory]
    if len(streams.unpackinfo.folders) != 1 or len(streams.unpackinfo.folders[0].coders) != 1:
        raise ValueError("the archive is not one block with one method")
    coder = streams.unpackinfo.folders[0].coders[0]
    unpack = lzma.LZMADecompressor(lzma.FORMAT_RAW,
                                   filters=[lzma._decode_filter_properties(lzma.FILTER_LZMA1, coder["properties"])])
    first = 32 + streams.packinfo.packpos
    last = first + streams.packinfo.packsizes[0]

    seen, position, waiting, number, began = hashlib.md5(), 0, bytearray(), 0, time.time()
    for part in parts(url, remote.size):
        seen.update(part)
        packed = part[max(0, first - position):max(0, last - position)]
        position += len(part)
        if packed and not unpack.eof:
            waiting += unpack.decompress(packed)
        while number < len(files) and len(waiting) >= files[number].uncompressed:
            size, stem = files[number].uncompressed, Path(files[number].filename).stem
            image, place, crs = read_image(bytes(waiting[:size]))
            del waiting[:size]
            np.savez(target / f"{stem}.npz", image=image, place=place, crs=crs)
            number += 1
            if number % 20 == 0:
                print(f"{kind}: {number} of {len(files)} images, {position / 1e9:.1f} GB, "
                      f"{(time.time() - began) / 60:.0f} minutes", flush=True)
    if seen.hexdigest() != published or number != len(files):
        raise SystemExit(f"{kind}: the download is damaged. {number} of {len(files)} images, checksum {seen.hexdigest()}")
    print(f"{kind}: all {number} images, and the checksum is the published one", flush=True)


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]))
