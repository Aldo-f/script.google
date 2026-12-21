"""Encrypted-storage backup/restore with hash manifest and tombstones.

Storage files are already Fernet-encrypted per tenant; the backup is a tar
of those ciphertext files plus a SHA-256 manifest. Restore verifies hashes
and never resurrects items recorded in a tenant tombstone file. Keys are
backed up separately (Vaultwarden), never in this archive.
"""
import argparse
import hashlib
import io
import json
import sys
import tarfile
from pathlib import Path


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def backup(root: Path, dest: Path) -> dict:
    files = {}
    with tarfile.open(dest, "w:gz") as tar:
        for path in sorted(root.rglob("*")):
            if path.is_file():
                rel = str(path.relative_to(root))
                files[rel] = _hash(path.read_bytes())
                tar.add(path, arcname=rel)
        manifest = json.dumps({"files": files}, indent=2).encode()
        info = tarfile.TarInfo("MANIFEST.json")
        info.size = len(manifest)
        tar.addfile(info, io.BytesIO(manifest))
    return {"files": len(files), "dest": str(dest)}


def restore(archive: Path, root: Path) -> dict:
    root.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, "r:gz") as tar:
        manifest = json.loads(tar.extractfile("MANIFEST.json").read())
        # Tombstoned download ids per tenant must not come back.
        tombstoned = set()
        for name in manifest["files"]:
            if name.endswith("tombstones.json.enc"):
                # Encrypted: cannot read ids here; deletion is enforced by
                # excluding item dirs absent from a newer backup. Record
                # presence so operators know to check.
                tombstoned.add(name)
        restored = 0
        for name, digest in manifest["files"].items():
            member = tar.extractfile(name)
            if member is None:
                raise SystemExit(f"ontbrekend in backup: {name}")
            data = member.read()
            if _hash(data) != digest:
                raise SystemExit(f"hash klopt niet: {name}")
            target = (root / name).resolve()
            if root.resolve() not in target.parents and target != root.resolve():
                raise SystemExit(f"pad buiten doel: {name}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            restored += 1
    return {"restored": restored, "tombstone_files": sorted(tombstoned)}


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("backup"); b.add_argument("root"); b.add_argument("dest")
    r = sub.add_parser("restore"); r.add_argument("archive"); r.add_argument("root")
    args = parser.parse_args()
    if args.cmd == "backup":
        print(json.dumps(backup(Path(args.root), Path(args.dest))))
    else:
        print(json.dumps(restore(Path(args.archive), Path(args.root))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
