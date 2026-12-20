"""Build a self-contained x64 Windows distribution after building the web UI."""

import hashlib
import json
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build"
VERSION = "3.13.17"
RUNTIME_SHA256 = "dce409744b088f94c6e37ba41f8100c384c27e029e843237364c602d30d475e5"
URL = f"https://api.nuget.org/v3-flatcontainer/python/{VERSION}/python.{VERSION}.nupkg"
LICENSES = ("@mapbox/vector-tile", "@mapbox/point-geometry", "pbf", "protocol-buffers-schema",
            "@fontsource-variable/vazirmatn", "react", "react-dom", "scheduler", "lucide-react",
            "leaflet", "flag-icons")


def download_runtime():
    destination = OUT / f"python-{VERSION}.nupkg"
    if not destination.exists():
        with urllib.request.urlopen(URL, timeout=90) as response:
            destination.write_bytes(response.read())
    if hashlib.sha256(destination.read_bytes()).hexdigest() != RUNTIME_SHA256:
        raise ValueError(f"Unexpected Python runtime checksum for {destination}")
    return destination


def bundle(output, runtime, wheels):
    def write(name, data):
        output.writestr("BankTasvir/" + name, data)

    with ZipFile(runtime) as python:
        for name in python.namelist():
            if name.startswith("tools/Lib/site-packages/"):
                continue
            if name.startswith("tools/") and not name.endswith("/"):
                write("runtime/" + name[6:], python.read(name))
    for file in sorted(wheels.glob("*.whl")):
        with ZipFile(file) as package:
            for name in package.namelist():
                # PMTiles also ships standalone Unix commands and a top-level
                # test package. Only its Python library is used in this app.
                if file.name.startswith("pmtiles-") and (".data/scripts/" in name or name.startswith("test/")):
                    continue
                if ".data/" in name:
                    raise ValueError("This wheel requires a platform install step: " + file.name)
                if not name.endswith("/"):
                    write("runtime/Lib/site-packages/" + name, package.read(name))
    for folder in ("bank/data", "bank/web"):
        for path in sorted((ROOT / folder).rglob("*")):
            if path.is_file() and path.name != "shadedrelief.jpg":
                write(path.relative_to(ROOT).as_posix(), path.read_bytes())
    for path in sorted((ROOT / "bank").glob("*.py")):
        write("bank/" + path.name, path.read_bytes())
    for module in LICENSES:
        license_file = ROOT / "node_modules" / module / "LICENSE"
        if not license_file.exists():
            license_file = license_file.with_suffix(".txt")
        write("licenses/" + module.replace("/", "-") + ".txt", license_file.read_bytes())
    write("main.py", (ROOT / "main.py").read_bytes())
    write("Guide-FA.txt", (ROOT / "README.md").read_text(encoding="utf-8").encode("utf-8-sig"))
    write("Start-BankTasvir.cmd", (ROOT / "Start-BankTasvir.cmd").read_text(encoding="ascii").replace("\n", "\r\n"))


def main():
    if not (ROOT / "bank/web/index.html").exists():
        sys.exit("Run npm ci and npm run build first.")
    OUT.mkdir(exist_ok=True)
    runtime = download_runtime()
    version = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["version"]
    target = OUT / f"BankTasvir-v{version}-Windows-x64.zip"
    with tempfile.TemporaryDirectory(dir=OUT) as work:
        staging = Path(work)
        subprocess.run([sys.executable, "-m", "pip", "download", "--disable-pip-version-check",
                        "--only-binary=:all:", "--platform", "win_amd64", "--python-version", "3.13",
                        "--require-hashes", "-r", str(ROOT / "tools/windows.lock"),
                        "--dest", str(staging)], check=True)
        with ZipFile(staging / target.name, "w", compression=ZIP_DEFLATED) as output:
            bundle(output, runtime, staging)
        with ZipFile(staging / target.name) as archive:
            if bad := archive.testzip():
                raise ValueError("Invalid archive entry: " + bad)
        (staging / target.name).replace(target)
    with target.open("rb") as stream:
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    manifest = target.with_suffix(".zip.sha256")
    manifest.write_text(f"{checksum}  {target.name}\n", encoding="ascii", newline="\n")
    print(target)
    print(manifest)


if __name__ == "__main__":
    main()
