            f"--out={target.name}",
            "--",
            url,
        ]
        subprocess.run(command, check=True)
        if not target.is_file() or target.stat().st_size == 0 or Path(f"{target}.aria2").exists():
            raise ValueError(f"Incomplete aria2 download: {destination.name}")
        target.replace(destination)


def prepare_archive(package, index, count, url, output, downloader, connections):
    """Download one archive and return its lock record and transfer statistics."""
    name = f"refdata-{package}-{index:03d}.tar"
    original = output / name
    print(f"Snapshotting {package} archive {index}/{count} ({name})...", flush=True)
    start = time.monotonic()
    if downloader == "aria2":
        download_aria2(url, original, connections)
    else:
        download(url, original)
    elapsed = max(time.monotonic() - start, 1e-9)
    size = original.stat().st_size
    print(f"Downloaded {name}: {size / CHUNK_SIZE:,.2f} MiB in {elapsed:.1f}s "
          f"({size / CHUNK_SIZE / elapsed:.2f} MiB/s)", flush=True)
    return dict(name=name, source_url=url, size=size, sha256=checksum(original))


def asset_name(name):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", name) or name in (".", ".."):
        raise ValueError(f"Invalid asset name: {name!r}")
    return name


def load_lock(path):
    with open(path, encoding="utf-8") as source:
        lock = json.load(source)
    if lock.get("schema_version") not in (1, 2) or not lock.get("install_files"):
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
                if (archive["name"] in seen or "parts" in archive or archive["size"] <= 0
                        or not re.fullmatch(r"[a-f0-9]{64}", archive["sha256"])):
                    raise ValueError("Invalid archive record")
                seen.add(archive["name"])
                continue
            records = [archive] + archive["parts"]
            if not archive["parts"] or sum(p["size"] for p in archive["parts"]) != archive["size"]:
                raise ValueError("Invalid archive parts")
            for record in records:
                if record["size"] < 0 or not re.fullmatch(r"[a-f0-9]{64}", record["sha256"]):
                    raise ValueError("Invalid size or SHA-256")
            for part in archive["parts"]:
                name = asset_name(part["name"])
                if name in seen or part["size"] > MAX_ASSET_SIZE:
                    raise ValueError("Duplicate or oversized release asset")
                seen.add(name)
    return lock


def release_url(lock, name):
    repository = lock["repository"]
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise ValueError("Invalid GitHub repository")
    if not isinstance(lock["release"], str) or not re.fullmatch(r"\S+", lock["release"]):
        raise ValueError("Invalid release tag")
    return f"https://github.com/{repository}/releases/download/{quote(lock['release'], safe='')}/{asset_name(name)}"


def assemble(archive, destination, get_part):
    """Verify every part and the joined archive before returning it for extraction."""
    destination = Path(destination)
    try:
        with tempfile.TemporaryDirectory(dir=destination.parent) as temporary:
            with destination.open("wb") as output:
                for part in archive["parts"]:
                    path = Path(temporary) / asset_name(part["name"])
                    get_part(part, path)
                    check_file(path, part)
                    with path.open("rb") as source:
                        for block in iter(lambda: source.read(CHUNK_SIZE), b""):
                            output.write(block)
                    # A multi-GiB archive must not retain all temporary parts.
                    path.unlink()
        check_file(destination, archive)
    except Exception:
        destination.unlink(missing_ok=True)
        raise


def validate_base(url):
    if not re.fullmatch(r"https://[a-z0-9.-]+", url):
        raise ValueError("Expected an HTTPS distribution URL without path or trailing slash")


def object_key(archive):
    return f"sha256/{archive['sha256']}.tar"


def fetch_archive(lock, archive, destination):
    if lock["schema_version"] == 1:
        # Older tagged locks still reference GitHub assets.
        assemble(archive, destination, lambda part, target: download(
            release_url(lock, part["name"]), target))
    else:
        download(f"{lock['base_url']}/{object_key(archive)}", destination)
        check_file(Path(destination), archive)


def prepare(manifest, output, repository, release, packages=None, base_url=LOCAL_BASE,
            *, downloader="aria2", workers=DEFAULT_WORKERS, connections=DEFAULT_CONNECTIONS):
    validate_base(base_url)
    if workers < 1:
        raise ValueError("workers must be at least 1")
    if not 1 <= connections <= 16:
        raise ValueError("connections must be between 1 and 16")
    if downloader not in ("aria2", "requests"):
        raise ValueError("Unknown downloader")
    if downloader == "aria2" and not shutil.which("aria2c"):
        raise RuntimeError("aria2c is required: install aria2 or use --downloader requests")
    with open(manifest, encoding="utf-8") as source:
        lock = copy.deepcopy(yaml.safe_load(source))
    definitions = lock["install_files"]
    selected = list(definitions) if packages == ["all"] else (packages or ["pandeia_data", "pandeia_psf"])
    unknown = set(selected) - definitions.keys()
    if unknown:
        raise ValueError(f"Unknown packages: {sorted(unknown)}")
    lock["install_files"] = {name: definitions[name] for name in selected}
    lock.update(schema_version=2, base_url=base_url, repository=repository, release=release)
    release_url(lock, "validation")
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise ValueError("Snapshot output directory must be empty (avoid stale assets)")

    # Preallocate archive slots so completion order cannot change lock order.
    jobs = []
    for package, definition in lock["install_files"].items():
        asset_name(package)
        urls = definition.pop("data_url")
        if isinstance(urls, str):
            urls = [urls]
        if not isinstance(urls, list) or not urls or any(not isinstance(url, str) or not url for url in urls):
            raise ValueError(f"Invalid data_url for {package}")
        definition["archives"] = [None] * len(urls)
        for index, url in enumerate(urls, 1):
            jobs.append((package, index, len(urls), url))

    active_workers = min(workers, len(jobs))
    per_file = connections if downloader == "aria2" else 1
    print(f"Preparing {len(jobs)} archives with {downloader}: {active_workers} concurrent "
          f"archives, up to {per_file} connections each", flush=True)
    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=active_workers) as executor:
        futures = {
            executor.submit(prepare_archive, package, index, count, url,
                            output, downloader, connections): (package, index)
            for package, index, count, url in jobs
        }
        try:
            for future in as_completed(futures):
                package, index = futures[future]
                lock["install_files"][package]["archives"][index - 1] = future.result()
        except BaseException:
            # Stop queued jobs; the context manager waits for running jobs.
            for future in futures:
                future.cancel()
            raise

    path = output / "refdata-lock.json"
    path.write_text(json.dumps(lock, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    load_lock(path)
    elapsed = max(time.monotonic() - started, 1e-9)
    total = sum(archive["size"] for archive in archives(lock))
    print(f"Prepared {len(jobs)} archives ({total / 1024**3:,.2f} GiB) in "
          f"{elapsed:.1f}s ({total / CHUNK_SIZE / elapsed:.2f} MiB/s overall, including hashing)",
          flush=True)
    return path


def archives(lock):
    for definition in lock["install_files"].values():
        yield from definition["archives"]

