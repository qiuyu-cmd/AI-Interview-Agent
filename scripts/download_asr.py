from concurrent.futures import ThreadPoolExecutor
import requests, zipfile, os, hashlib
from pathlib import Path

base = Path(os.getenv("INTERVIEW_RUNTIME", "E:/AI-Interview-Agent-runtime"))
url = "https://alphacephei.com/vosk/models/vosk-model-small-cn-0.22.zip"
size = 43898754
step = 1024 * 512


def fetch(i):
    file = base / f"chunk{i}"
    end = min(size, i + step) - 1
    if file.exists() and file.stat().st_size == end - i + 1:
        return file
    for attempt in range(6):
        try:
            r = requests.get(url, headers={"Range": f"bytes={i}-{end}"}, timeout=18)
            if (
                r.status_code == 206
                and len(r.content) == end - i + 1
                and r.headers["Content-Range"].startswith(f"bytes {i}-")
            ):
                file.write_bytes(r.content)
                return file
        except requests.RequestException:
            pass
    raise RuntimeError(i)


with ThreadPoolExecutor(8) as pool:
    files = list(pool.map(fetch, range(0, size, step)))
target = base / "vosk-cn.zip"
target.write_bytes(b"".join(f.read_bytes() for f in files))
if (
    hashlib.sha256(target.read_bytes()).hexdigest()
    != "3af8b0e7e0f835ae9d414ce5df580237a3cfb08d586c9fbbb0f7ff29ad5b14ba"
):
    raise RuntimeError("ASR checksum mismatch")
with zipfile.ZipFile(target) as z:
    assert z.testzip() is None
    z.extractall(base)
for f in files:
    f.unlink()
print("ASR ready")
