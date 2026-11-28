"""Download the pinned Temporal CLI from its official release and verify SHA-256."""
import hashlib
import io
import zipfile
from pathlib import Path

import httpx

VERSION = "1.10.1"


def install():
    folder = Path(__file__).resolve().parents[1] / ".tools" / "temporal"
    folder.mkdir(exist_ok=True)
    name = f"temporal_cli_{VERSION}_windows_amd64.zip"
    base = f"https://github.com/temporalio/cli/releases/download/v{VERSION}/"
    with httpx.Client(follow_redirects=True, timeout=180) as client:
        checks = client.get(base + "checksums.txt")
        checks.raise_for_status()
        expected = next(line.split()[0] for line in checks.text.splitlines() if line.split()[-1].lstrip("*") == name)
        response = client.get(base + name)
        response.raise_for_status()
    assert hashlib.sha256(response.content).hexdigest() == expected
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        member = next(name for name in archive.namelist() if name.endswith("temporal.exe"))
        (folder / "temporal.exe").write_bytes(archive.read(member))
    print(f"Installed Temporal CLI {VERSION}; archive SHA-256 {expected}")


if __name__ == "__main__":
    install()
