"""Assemble local inputs and invoke the official Core v1.2.0 Skill packager."""

import argparse
import gzip
import hashlib
import io
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

import yaml


def digest(path):
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def node_bytes():
    raw = io.BytesIO()
    with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, compresslevel=0) as gz:
        with tarfile.open(fileobj=gz, mode="w", format=tarfile.USTAR_FORMAT) as tar:
            root = tarfile.TarInfo("distance_query")
            root.type = tarfile.DIRTYPE
            root.mode = 0o755
            tar.addfile(root)
            for name in ("distance_query", "provider.py"):
                data = (Path("node") / name).read_bytes()
                entry = tarfile.TarInfo("distance_query/" + name)
                entry.mode = 0o755 if name == "distance_query" else 0o644
                entry.size = len(data)
                tar.addfile(entry, io.BytesIO(data))
    return raw.getvalue()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--gateway", required=True, type=Path)
    parser.add_argument("--packager", required=True, type=Path)
    parser.add_argument("--out", default=Path("dist"), type=Path)
    opts = parser.parse_args()
    if not opts.packager.is_file():
        parser.error("Point --packager at Core scripts/package_skill.py")
    spec = yaml.safe_load(Path("skill/skill.yaml").read_text())
    locks = spec["artifacts"]["nodes"]
    if digest(opts.gateway) != locks["gateway"]["sha256"]:
        parser.error("Gateway archive digest differs from the pinned release")
    opts.out.mkdir(parents=True, exist_ok=False)
    node = opts.out / "distance_query.tar.gz"
    node.write_bytes(node_bytes())
    sha = digest(node)
    print(f"Node {node} sha256={sha}", flush=True)
    locks["planar"]["sha256"] = sha
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp) / "skill"
        shutil.copytree("skill", stage, symlinks=True)
        (stage / "skill.yaml").write_text(yaml.safe_dump(spec, sort_keys=False))
        subprocess.run(
            [sys.executable, str(opts.packager), str(stage), "--output-dir", str(opts.out)],
            check=True,
        )
        shutil.copyfile(stage / "skill.yaml", opts.out / "locked-skill.yaml")


if __name__ == "__main__":
    main()
