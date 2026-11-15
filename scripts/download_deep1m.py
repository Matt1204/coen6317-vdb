"""Download the documented CUHK Deep1M archive in verified HTTP ranges.

The source's full-file GET can stall; range requests are resumable. Only a final
archive matching docs/datasets.md is published. Partial chunks remain on failure.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
from pathlib import Path
import shutil
import time
import urllib.request


URL = "https://www.cse.cuhk.edu.hk/systems/hash/gqr/dataset/deep1M.tar.gz"
SIZE = 1237118624
SHA256 = "55d23b915ef9f18cdbd24f5859859b5588ed1d94f9d865a06d70e6497bee5f33"
CHUNK = 16 * 1024 * 1024


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def download(output):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    archive = output / "deep1M.tar.gz"
    if archive.exists():
        if digest(archive) != SHA256:
            raise ValueError("Existing archive has an unexpected checksum")
        print("Deep1M archive already verified", flush=True)
        return
    chunks = output / ".download-parts"
    chunks.mkdir(exist_ok=True)
    ranges = [(start, min(SIZE - 1, start + CHUNK - 1)) for start in range(0, SIZE, CHUNK)]

    def fetch(bounds):
        start, end = bounds
        path = chunks / f"{start:012d}.part"
        if path.exists() and path.stat().st_size == end - start + 1:
            return path
        for attempt in range(3):
            try:
                request = urllib.request.Request(URL, headers={"Range": f"bytes={start}-{end}"})
                with urllib.request.urlopen(request, timeout=45) as response:
                    if response.status != 206 or response.headers.get("Content-Range") != f"bytes {start}-{end}/{SIZE}":
                        raise ValueError("Server did not honor requested range")
                    with path.open("wb") as stream:
                        shutil.copyfileobj(response, stream, length=1024 * 1024)
                if path.stat().st_size != end - start + 1:
                    raise ValueError("Truncated range")
                return path
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(attempt + 1)

    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = [executor.submit(fetch, bounds) for bounds in ranges]
        for done, future in enumerate(as_completed(futures), 1):
            future.result()
            if done % 4 == 0 or done == len(ranges):
                print(f"Deep1M chunks verified: {done}/{len(ranges)}", flush=True)
    partial = output / "deep1M.tar.gz.part"
    with partial.open("wb") as destination:
        for start, _ in ranges:
            with (chunks / f"{start:012d}.part").open("rb") as source:
                shutil.copyfileobj(source, destination, length=1024 * 1024)
    if partial.stat().st_size != SIZE or digest(partial) != SHA256:
        raise ValueError("Assembled Deep1M archive checksum mismatch; do not extract")
    partial.replace(archive)
    # Delete only this downloader's known temporary files after hash validation.
    for start, _ in ranges:
        path = (chunks / f"{start:012d}.part").resolve()
        if path.parent != chunks.resolve():
            raise ValueError("Unexpected chunk path")
        path.unlink()
    chunks.rmdir()
    print(f"Verified Deep1M archive: {archive}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    download(parser.parse_args().output)
