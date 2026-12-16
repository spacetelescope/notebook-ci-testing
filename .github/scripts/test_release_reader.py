"""Exercise the public notebook API against extracted release source on Linux."""

import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tarfile
from unittest.mock import patch

import requests


def main(repository, tag, base):
    notebook = Path.cwd()
    root = notebook.parents[1]
    lock = json.loads((root / "refdata-lock.json").read_bytes())
    assert lock["repository"] == repository and lock["release"] == tag
    assert lock["schema_version"] == 2 and lock["base_url"] == base
    assert re.fullmatch(r"https://[a-z0-9.-]+", base)
    context = lock["other_variables"]["CRDS_CONTEXT"]
    assert re.fullmatch(r"roman_[0-9]+\.pmap", context)
    sys.path.insert(0, str(notebook))
    import notebook_data_dependencies as ndd

    assert Path(ndd.__file__).resolve() == root / "shared/notebook_data_dependencies.py"
    packages = ["pandeia_data", "pandeia_psf"]
    expected = {}
    for package in packages:
        archive, = lock["install_files"][package]["archives"]
        expected[f"{base}/sha256/{archive['sha256']}.tar"] = archive
    assert len(expected) == 2
    print(f"PASS {tag} loaded the public release lock and notebook helper.\n")

    # Observe actual HTTP requests and validate the bytes before extraction.
    send = requests.adapters.HTTPAdapter.send
    open_tar = tarfile.open
    seen = set()
    verified = set()

    def observe(adapter, request, **kwargs):
        assert request.method == "GET" and request.url in expected, request.url
        assert "Authorization" not in request.headers
        seen.add(request.url)
        return send(adapter, request, **kwargs)

    def check_archive(name, *args, **kwargs):
        with open(name, "rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        url = f"{base}/sha256/{digest}.tar"
        assert url in seen and Path(name).stat().st_size == expected[url]["size"]
        verified.add(url)
        return open_tar(name, *args, **kwargs)

    with patch.object(requests.adapters.HTTPAdapter, "send", observe), \
            patch.object(tarfile, "open", check_archive):
        result = ndd.install_files(packages=packages)
        ndd.setup_env(result)
    assert seen == verified == set(expected)
    assert set(result) == {"pandeia_refdata", "PSF_DIR"}
    for package in packages:
        definition = lock["install_files"][package]
        key = definition["environment_variable"]
        path = Path(os.environ[key])
        assert not result[key]["pre_installed"]
        assert path == Path.home() / "refdata" / definition["data_path"]
        assert path.is_dir() and any(item.is_file() for item in path.rglob("*"))
        print(f"PASS {package} installed from {base} with matching size and SHA-256.\n")
    for key, value in lock["other_variables"].items():
        assert os.environ[key] == os.path.expandvars(str(value)), key
    print(f"PASS setup_env applied {context} and the locked environment.\n")

    with patch.object(requests.adapters.HTTPAdapter, "send",
                      side_effect=AssertionError("Unexpected repeat download")):
        repeated = ndd.install_files(packages=packages)
        ndd.setup_env(repeated)
    assert repeated.keys() == result.keys()
    for key, item in repeated.items():
        assert item["pre_installed"] and item["path"] == result[key]["path"]
    print("PASS Both installations were reused without another download.")


if __name__ == "__main__":
    main(*sys.argv[1:])
