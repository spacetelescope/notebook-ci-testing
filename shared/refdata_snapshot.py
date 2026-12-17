"""Prepare, verify and publish reference-data snapshots."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from urllib.parse import quote, urlsplit

import requests
from urllib3.exceptions import ProtocolError, ReadTimeoutError
import yaml


MAX_ASSET_SIZE = 2 * 1024**3 - 1
LOCAL_BASE = "https://snapshot.invalid"
CHUNK_SIZE = 1024**2
DEFAULT_WORKERS = 3
DEFAULT_CONNECTIONS = 4


def audit(event, **fields):
    """Send CI evidence to the runner even when Jupyter captures cell output."""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    message = "[refdata] " + json.dumps(dict(event=event, **fields))
    try:
        # Linux IPykernel exposes the original stderr through fileno().
        os.write(sys.stderr.fileno(), (message + "\n").encode())
    except (AttributeError, OSError, ValueError):
        print(message, file=sys.stderr, flush=True)


def public_url(url):
    """Drop credentials, query parameters and fragments from log output."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc.rsplit('@', 1)[-1]}{parts.path}"


def checksum(path):
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        for block in iter(lambda: source.read(CHUNK_SIZE), b""):
            digest.update(block)
    return digest.hexdigest()


def check_file(path, record):
    size = path.stat().st_size
    digest = checksum(path) if size == record["size"] else None
    valid = size == record["size"] and digest == record["sha256"]
    audit("verified" if valid else "mismatch", archive=record.get("name"),
          bytes=size, expected_bytes=record["size"], sha256=digest,
          expected_sha256=record["sha256"])
    if not valid:
        raise ValueError(f"Size or SHA-256 mismatch: {path}")


def download(url, destination):
    """Stream original bytes. Resume only with a matching strong ETag."""
    offset = 0
    etag = None
    total = None

    for attempt in range(1, 4):
        headers = {"Accept-Encoding": "identity"}

        if offset and etag:
            headers.update({
                "Range": f"bytes={offset}-",
                "If-Range": etag,
            })

        try:
            audit("request", url=public_url(url), attempt=attempt, offset=offset)
            with requests.get(
                url,
                stream=True,
                timeout=(10, 120),
                headers=headers,
            ) as response:

                if isinstance(response.url, str):
                    audit("response", url=public_url(response.url), status=response.status_code)
                response.raise_for_status()

                if response.status_code == 206:
                    expected = (
                        f"bytes {offset}-{total - 1}/{total}"
                        if total else None
                    )

                    if (
                        "Range" not in headers
                        or response.headers.get("ETag") != etag
                        or response.headers.get("Content-Range") != expected
                    ):
                        raise ValueError(
                            "Unexpected partial archive response"
                        )

                elif response.status_code == 200:
                    offset = 0
                    total = int(response.headers.get("Content-Length", 0))
                    tag = response.headers.get("ETag", "")
                    etag = tag if total and tag.startswith('"') else None

                else:
                    raise ValueError(
                        f"Unexpected download status {response.status_code}"
                    )

                start = last = time.monotonic()
                initial = offset

                with open(destination, "ab" if offset else "wb") as output:
                    for block in response.raw.stream(
                        CHUNK_SIZE,
                        decode_content=False,
                    ):
                        output.write(block)
                        offset += len(block)
                        now = time.monotonic()

                        if now - last >= 30:
                            speed = (
                                (offset - initial)
                                / (now - start)
                                / CHUNK_SIZE
                            )

                            print(
                                f"Received {offset:,} of "
                                f"{total or 'unknown'} bytes "
                                f"({speed:.2f} MiB/s)",
                                flush=True,
                            )
                            last = now

                if total and offset != total:
                    raise ProtocolError("Incomplete archive")

                return

        except (
            requests.ConnectionError,
            requests.Timeout,
            requests.HTTPError,
            ProtocolError,
            ReadTimeoutError,
        ) as exc:

            if (
                isinstance(exc, requests.HTTPError)
                and exc.response.status_code
                not in (408, 429, 500, 502, 503, 504)
            ):
                raise

            if attempt == 3:
                raise

            action = "resuming" if offset and etag else "restarting"

            print(
                f"{type(exc).__name__} after {offset:,} bytes, "
                f"{action} (attempt {attempt + 1}/3)",
                flush=True,
            )

            time.sleep(2 ** attempt)


def download_aria2(url, destination, connections=DEFAULT_CONNECTIONS):
    """Download a fresh archive using multiple HTTP range connections.

    aria2 may retry segments within this invocation; unlike download(),
    it does not implement our explicit strong-ETag/If-Range validation.

    Use stable, versioned upstream URLs, or select the requests backend
    when required.
    """

    destination = Path(destination).resolve()

    # Keep incomplete downloads and aria2 control files away
    # from final assets.
    with tempfile.TemporaryDirectory(
        prefix=".aria2-",
        dir=destination.parent,
    ) as temporary:

        target = Path(temporary) / destination.name

        command = [
            "aria2c",
            "--no-conf=true",
            f"--max-connection-per-server={connections}",
            f"--split={connections}",
            "--min-split-size=16M",
            "--max-tries=5",
            "--retry-wait=5",
            "--connect-timeout=10",
            "--timeout=120",
            "--summary-interval=10",
            "--show-console-readout=false",
            "--enable-color=false",
            "--console-log-level=notice",
            "--file-allocation=none",
            "--auto-file-renaming=false",
            "--allow-overwrite=false",
            "--always-resume=false",
            "--http-accept-gzip=false",
            "--header=Accept-Encoding: identity",
            "--follow-torrent=false",
            "--follow-metalink=false",
            f"--dir={temporary}",
            f"--out={target.name}",
            "--",
            url,
        ]

        subprocess.run(command, check=True)

        if (
            not target.is_file()
            or target.stat().st_size == 0
            or Path(f"{target}.aria2").exists()
        ):
            raise ValueError(
                f"Incomplete aria2 download: {destination.name}"
            )

        target.replace(destination)


def prepare_archive(
    package,
    index,
    count,
    url,
    output,
    downloader,
    connections,
):
    """Download one archive and return its lock record."""

    name = f"refdata-{package}-{index:03d}.tar"
    original = output / name

    print(
        f"Snapshotting {package} archive "
        f"{index}/{count} ({name})...",
        flush=True,
    )

    start = time.monotonic()

    if downloader == "aria2":
        download_aria2(url, original, connections)
    else:
        download(url, original)

    elapsed = max(time.monotonic() - start, 1e-9)
    size = original.stat().st_size

    print(
        f"Downloaded {name}: "
        f"{size / CHUNK_SIZE:,.2f} MiB in {elapsed:.1f}s "
        f"({size / CHUNK_SIZE / elapsed:.2f} MiB/s)",
        flush=True,
    )

    print(
        f"Calculating SHA-256 for {name}...",
        flush=True,
    )

    return dict(
        name=name,
        source_url=url,
        size=size,
        sha256=checksum(original),
    )


def asset_name(name):
    if (
        not isinstance(name, str)
        or not re.fullmatch(r"[A-Za-z0-9_.-]+", name)
        or name in (".", "..")
    ):
        raise ValueError(f"Invalid asset name: {name!r}")

    return name


def load_lock(path, *, manifest=None):
    content = Path(path).read_bytes()
    lock = json.loads(content)

    if (
        lock.get("schema_version") not in (1, 2)
        or not lock.get("install_files")
    ):
        raise ValueError("Unsupported or empty reference-data lock")

    release_url(lock, "validation")

    if lock["schema_version"] == 2:
        validate_base(lock["base_url"])

    seen = set()

    for definition in lock["install_files"].values():

        if not definition.get("archives"):
            raise ValueError("Locked dataset has no archives")

        for archive in definition["archives"]:

            asset_name(archive["name"])

            if lock["schema_version"] == 2:

                if (
                    archive["name"] in seen
                    or "parts" in archive
                    or archive["size"] <= 0
                    or not re.fullmatch(
                        r"[a-f0-9]{64}",
                        archive["sha256"],
                    )
                ):
                    raise ValueError("Invalid archive record")

                seen.add(archive["name"])
                continue

            records = [archive] + archive["parts"]

            if (
                not archive["parts"]
                or sum(p["size"] for p in archive["parts"])
                != archive["size"]
            ):
                raise ValueError("Invalid archive parts")

            for record in records:
                if (
                    record["size"] < 0
                    or not re.fullmatch(
                        r"[a-f0-9]{64}",
                        record["sha256"],
                    )
                ):
                    raise ValueError("Invalid size or SHA-256")

            for part in archive["parts"]:
                name = asset_name(part["name"])

                if name in seen or part["size"] > MAX_ASSET_SIZE:
                    raise ValueError(
                        "Duplicate or oversized release asset"
                    )

                seen.add(name)

    if manifest is not None:
        audit("lock", manifest=manifest, sha256=hashlib.sha256(content).hexdigest(),
              repository=lock["repository"], release=lock["release"],
              schema=lock["schema_version"], base_url=lock.get("base_url"),
              crds_context=lock.get("other_variables", {}).get("CRDS_CONTEXT"))
    return lock


def release_url(lock, name):
    repository = lock["repository"]

    if not re.fullmatch(
        r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+",
        repository,
    ):
        raise ValueError("Invalid GitHub repository")

    if (
        not isinstance(lock["release"], str)
        or not re.fullmatch(r"\S+", lock["release"])
    ):
        raise ValueError("Invalid release tag")

    return (
        f"https://github.com/{repository}/releases/download/"
        f"{quote(lock['release'], safe='')}/{asset_name(name)}"
    )


def assemble(archive, destination, get_part):
    """Verify every part and the joined archive before extraction."""

    destination = Path(destination)

    try:
        with tempfile.TemporaryDirectory(
            dir=destination.parent,
        ) as temporary:

            with destination.open("wb") as output:

                for part in archive["parts"]:

                    path = Path(temporary) / asset_name(part["name"])

                    get_part(part, path)
                    check_file(path, part)

                    with path.open("rb") as source:
                        for block in iter(
                            lambda: source.read(CHUNK_SIZE),
                            b"",
                        ):
                            output.write(block)

                    # Avoid retaining all temporary archive parts.
                    path.unlink()

        check_file(destination, archive)

    except Exception:
        destination.unlink(missing_ok=True)
        raise


def validate_base(url):
    if not re.fullmatch(r"https://[a-z0-9.-]+", url):
        raise ValueError(
            "Expected an HTTPS distribution URL "
            "without path or trailing slash"
        )


def object_key(archive):
    return f"sha256/{archive['sha256']}.tar"


def fetch_archive(lock, archive, destination):

    if lock["schema_version"] == 1:

        # Older tagged locks still reference GitHub assets.
        assemble(
            archive,
            destination,
            lambda part, target: download(
                release_url(lock, part["name"]),
                target,
            ),
        )

    else:

        download(
            f"{lock['base_url']}/{object_key(archive)}",
            destination,
        )

        check_file(Path(destination), archive)


def prepare(
    manifest,
    output,
    repository,
    release,
    packages=None,
    base_url=LOCAL_BASE,
    *,
    downloader="requests",
    workers=DEFAULT_WORKERS,
    connections=DEFAULT_CONNECTIONS,
):
    """Prepare a reference-data snapshot.

    Requests is deliberately the default backend so existing offline
    unit tests can continue mocking download().

    Production release workflows should explicitly select aria2.
    """

    validate_base(base_url)

    if workers < 1:
        raise ValueError("workers must be at least 1")

    if not 1 <= connections <= 16:
        raise ValueError("connections must be between 1 and 16")

    if downloader not in ("aria2", "requests"):
        raise ValueError("Unknown downloader")

    if downloader == "aria2" and not shutil.which("aria2c"):
        raise RuntimeError(
            "aria2c is required: install aria2 "
            "or use --downloader requests"
        )

    with open(manifest, encoding="utf-8") as source:
        lock = copy.deepcopy(yaml.safe_load(source))

    definitions = lock["install_files"]

    selected = (
        list(definitions)
        if packages == ["all"]
        else (packages or ["pandeia_data", "pandeia_psf"])
    )

    unknown = set(selected) - definitions.keys()

    if unknown:
        raise ValueError(f"Unknown packages: {sorted(unknown)}")

    lock["install_files"] = {
        name: definitions[name]
        for name in selected
    }

    lock.update(
        schema_version=2,
        base_url=base_url,
        repository=repository,
        release=release,
    )

    release_url(lock, "validation")

    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)

    if any(output.iterdir()):
        raise ValueError(
            "Snapshot output directory must be empty "
            "(avoid stale assets)"
        )

    # Preallocate archive slots so completion order cannot
    # change the order of archives in the lock file.
    jobs = []

    for package, definition in lock["install_files"].items():

        asset_name(package)

        urls = definition.pop("data_url")

        if isinstance(urls, str):
            urls = [urls]

        if (
            not isinstance(urls, list)
            or not urls
            or any(
                not isinstance(url, str) or not url
                for url in urls
            )
        ):
            raise ValueError(f"Invalid data_url for {package}")

        definition["archives"] = [None] * len(urls)

        for index, url in enumerate(urls, 1):
            jobs.append(
                (package, index, len(urls), url)
            )

    if not jobs:
        raise ValueError("No archives selected")

    active_workers = min(workers, len(jobs))
    per_file = connections if downloader == "aria2" else 1

    print(
        f"Preparing {len(jobs)} archives with {downloader}: "
        f"{active_workers} concurrent archives, "
        f"up to {per_file} connections each",
        flush=True,
    )

    started = time.monotonic()

    with ThreadPoolExecutor(
        max_workers=active_workers,
    ) as executor:

        futures = {
            executor.submit(
                prepare_archive,
                package,
                index,
                count,
                url,
                output,
                downloader,
                connections,
            ): (package, index)

            for package, index, count, url in jobs
        }

        try:

            for future in as_completed(futures):

                package, index = futures[future]

                lock["install_files"][package]["archives"][
                    index - 1
                ] = future.result()

        except BaseException:

            # Stop queued jobs. The context manager waits
            # for already running jobs.
            for future in futures:
                future.cancel()

            raise

    path = output / "refdata-lock.json"

    path.write_text(
        json.dumps(lock, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    try:
        load_lock(path)
    except Exception:
        path.unlink(missing_ok=True)
        raise

    elapsed = max(time.monotonic() - started, 1e-9)

    total = sum(
        archive["size"]
        for archive in archives(lock)
    )

    print(
        f"Prepared {len(jobs)} archives "
        f"({total / 1024**3:,.2f} GiB) in {elapsed:.1f}s "
        f"({total / CHUNK_SIZE / elapsed:.2f} MiB/s overall, "
        f"including hashing)",
        flush=True,
    )

    return path


def archives(lock):
    for definition in lock["install_files"].values():
        yield from definition["archives"]


def verify(lock_path, assets):
    lock = load_lock(lock_path)
    records = list(archives(lock))

    for index, archive in enumerate(records, 1):

        started = time.monotonic()

        print(
            f"Verifying archive {index}/{len(records)}: "
            f"{archive['name']} "
            f"({archive['size'] / CHUNK_SIZE:,.2f} MiB)",
            flush=True,
        )

        with tempfile.TemporaryDirectory() as temporary:

            if lock["schema_version"] == 1:

                destination = Path(temporary) / archive["name"]

                assemble(
                    archive,
                    destination,
                    lambda part, target: shutil.copyfile(
                        Path(assets) / part["name"],
                        target,
                    ),
                )

            else:

                destination = Path(assets) / archive["name"]
                check_file(destination, archive)

            # Reject error documents served with HTTP 200.
            print(
                f"SHA-256 verified; checking TAR structure: "
                f"{archive['name']}",
                flush=True,
            )

            with tarfile.open(destination) as tarball:
                for member in tarball:
                    pass

        print(
            f"Verified {archive['name']} in "
            f"{time.monotonic() - started:.1f}s",
            flush=True,
        )

    return lock


def publish(lock_path, assets, bucket, s3):
    """Upload each unique archive and verify the reader path."""

    lock = verify(lock_path, assets)

    if (
        lock["schema_version"] != 2
        or lock["base_url"] == LOCAL_BASE
    ):
        raise ValueError(
            "Publication requires a CloudFront snapshot URL"
        )

    verified = set()

    for archive in archives(lock):

        key = object_key(archive)

        if key in verified:
            continue

        existing = s3.list_objects_v2(
            Bucket=bucket,
            Prefix=key,
            MaxKeys=1,
        )

        if not any(
            item["Key"] == key
            for item in existing.get("Contents", [])
        ):

            print(f"Uploading {key}", flush=True)

            s3.upload_file(
                str(Path(assets) / archive["name"]),
                bucket,
                key,
            )

        print(
            f"Verifying {key} via CloudFront",
            flush=True,
        )

        with tempfile.TemporaryDirectory(
            dir=assets,
        ) as temporary:

            fetch_archive(
                lock,
                archive,
                Path(temporary) / archive["name"],
            )

        verified.add(key)


def main():

    parser = argparse.ArgumentParser(
        description=__doc__,
    )

    commands = parser.add_subparsers(
        dest="command",
        required=True,
    )

    snapshot = commands.add_parser("prepare")

    snapshot.add_argument(
        "--manifest",
        default="refdata_dependencies.yaml",
    )

    snapshot.add_argument(
        "--output",
        default="refdata-assets",
    )

    snapshot.add_argument(
        "--repository",
        required=True,
    )

    snapshot.add_argument(
        "--release",
        required=True,
    )

    snapshot.add_argument(
        "--packages",
        nargs="+",
        default=["pandeia_data", "pandeia_psf"],
    )

    snapshot.add_argument(
        "--base-url",
        default=LOCAL_BASE,
    )

    snapshot.add_argument(
        "--downloader",
        choices=("aria2", "requests"),
        default="requests",
        help=(
            "Download backend for prepare "
            "(default: requests; select aria2 "
            "for segmented downloads)"
        ),
    )

    snapshot.add_argument(
        "--workers",
        type=int,
        default=DEFAULT_WORKERS,
        help=(
            f"Concurrent archives "
            f"(default: {DEFAULT_WORKERS})"
        ),
    )

    snapshot.add_argument(
        "--connections",
        type=int,
        default=DEFAULT_CONNECTIONS,
        help=(
            f"HTTP connections per aria2 archive, 1-16 "
            f"(default: {DEFAULT_CONNECTIONS})"
        ),
    )

    upload = commands.add_parser("publish")

    upload.add_argument(
        "--bucket",
        required=True,
    )

    upload.add_argument(
        "--assets",
        default="refdata-assets",
    )

    validation = commands.add_parser("verify")

    validation.add_argument(
        "--lock",
        default="refdata-lock.json",
    )

    validation.add_argument(
        "--assets",
        default="refdata-assets",
    )

    args = parser.parse_args()

    if args.command == "prepare":

        prepare(
            args.manifest,
            args.output,
            args.repository,
            args.release,
            args.packages,
            args.base_url,
            downloader=args.downloader,
            workers=args.workers,
            connections=args.connections,
        )

    elif args.command == "publish":

        import boto3

        publish(
            Path(args.assets) / "refdata-lock.json",
            args.assets,
            args.bucket,
            boto3.client("s3"),
        )

    else:

        verify(args.lock, args.assets)


if __name__ == "__main__":
    main()
