from concurrent.futures import ThreadPoolExecutor
import requests, time, zipfile, hashlib, os
from pathlib import Path

base = Path(os.getenv("INTERVIEW_RUNTIME", "E:/AI-Interview-Agent-runtime"))
url = "https://api.github.com/repos/livekit/livekit/releases/assets/859478532"
size = 21284079
step = 256 * 1024


def fetch(i):
    file = base / f"lkchunk{i}"
    end = min(size, i + step) - 1
    if file.exists() and file.stat().st_size == end - i + 1:
        return file
    for attempt in range(6):
        try:
            r = requests.get(
                target_url, headers={"Range": f"bytes={i}-{end}"}, timeout=25
            )
            if (
                r.status_code == 206
                and len(r.content) == end - i + 1
                and r.headers["Content-Range"].startswith(f"bytes {i}-")
            ):
                file.write_bytes(r.content)
                return file
            if i == 0:
                print("status", r.status_code, len(r.content), flush=True)
        except requests.RequestException:
            pass
    raise RuntimeError(i)


import subprocess

target_url = subprocess.check_output(
    [
        "curl.exe",
        "-sS",
        "--max-time",
        "30",
        "-o",
        "NUL",
        "-w",
        "%{redirect_url}",
        "https://github.com/livekit/livekit/releases/download/v1.14.0/livekit_1.14.0_windows_amd64.zip",
    ],
    text=True,
).strip()
if not target_url.startswith("https://release-assets.githubusercontent.com/"):
    raise RuntimeError("asset redirect failed")
with ThreadPoolExecutor(10) as pool:
    files = list(pool.map(fetch, range(0, size, step)))
target = base / "livekit-verified.zip"
target.write_bytes(b"".join(f.read_bytes() for f in files))
if (
    hashlib.sha256(target.read_bytes()).hexdigest()
    != "9cb9013805b0f44dc03407661a966880decc49b360c62d140357ab6b09842d1e"
):
    raise RuntimeError("checksum")
with zipfile.ZipFile(target) as z:
    z.extractall(base)
for f in files:
    f.unlink()
print("LiveKit ready")
