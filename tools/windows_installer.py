"""Build the small per-user NSIS installer for the adjacent, portable offline payload."""
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
from zipfile import ZipFile

from windows_brand import ROOT, ZIG


def build(zip_path, version, work):
    work = work.resolve()
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+",version):
        raise ValueError("Invalid package version")
    names, folders, total = {}, set(), 0
    with ZipFile(zip_path) as archive:
        for entry in archive.infolist():
            path = PurePosixPath(entry.filename).relative_to("BankTasvir")
            key = str(path).replace("/","\\")
            if (not path.parts or ".." in path.parts or len(key)>400 or not key.isascii() or
                    any(c in key for c in '$"<>|:*?\r\n') or key.lower() in names):
                raise ValueError(f"Unsafe or duplicate package member: {key}")
            with archive.open(entry) as stream:
                digest = hashlib.file_digest(stream,"sha256").digest()
            names[key.lower()] = (key,digest)
            folders.update(str(parent).replace("/","\\") for parent in path.parents if parent.parts)
            total += entry.file_size
    header = [f'#define APP_VERSION L"{version}"', "static const struct entry payload[] = {"]
    for key,digest in names.values():
        raw = ",".join(str(b) for b in digest)
        header.append('  {L'+json.dumps(key)+', {'+raw+'}},')
    header.append("};")
    (work/"payload.h").write_text("\n".join(header)+"\n",encoding="ascii")
    (work/"build.nsh").write_text(f'!define VERSION "{version}"\n!define PAYLOAD_KB {(total+1023)//1024}\n',encoding="ascii")
    (work/"directories.nsh").write_text("".join('RMDir "$INSTDIR\\'+path+'"\n'
        for path in sorted(folders,key=lambda p:(-len(p),p))),encoding="ascii")
    shutil.copyfile(ROOT/"build/BankTasvir.ico",work/"BankTasvir.ico")
    shutil.copyfile(ROOT/"tools/windows_installer.nsi",work/"setup.nsi")
    subprocess.run([*ZIG,"cc","-target","x86_64-windows-gnu","-Os","-s","-municode",
                    "-Wl,--subsystem,windows","-I",str(work),str(ROOT/"tools/installer_payload.c"),
                    "-o",str(work/"payload.exe"),"-lbcrypt","-lshell32"],check=True)
    subprocess.run(["makensis","-V2","-INPUTCHARSET","UTF8","setup.nsi"],cwd=work,check=True)
    return work/"Setup-BankTasvir.exe"
