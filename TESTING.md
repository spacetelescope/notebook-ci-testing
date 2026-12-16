# Roman reference-data release testing

**15 December 2026 · [2026.1.2 published](https://github.com/spacetelescope/notebook-ci-testing/releases/tag/2026.1.2)** · [Successful release run](https://github.com/spacetelescope/notebook-ci-testing/actions/runs/49647908954)

The [first attempt](https://github.com/spacetelescope/notebook-ci-testing/actions/runs/49634211101)
was cancelled during Synphot archive 6. The successful run used the revised
download workflow. See [snapshot setup](markdown/refdata-snapshots.md).

## Evidence

| Check | Result | Evidence |
| --- | --- | --- |
| Installer, release numbering and CRDS tests | Passed | [Linux PR tests](https://github.com/spacetelescope/notebook-ci-testing/actions/runs/49632752425/job/152858028440) ran the offline suite, including the notebook symlink case. |
| AWS identity and anonymous delivery | Passed | [Smoke test](https://github.com/spacetelescope/notebook-ci-testing/actions/runs/49633913939/job/152862416995) assumed the upload role via OIDC and verified the SHA-256 of an existing synthetic archive through CloudFront. Reuse did not exercise a new S3 write. |
| Release preparation | Passed | CI resolved and verified `roman-edit` as `roman_0104.pmap`. |
| Source downloads | Passed | All 13 archives, including nine for Synphot, are in the [lock](https://github.com/spacetelescope/notebook-ci-testing/blob/2026.1.2/refdata-lock.json). |
| CloudFront verification | Passed | The release job reused all 13 objects and verified their contents. A fresh S3 write remains untested here. |
| Tagged source and release asset | Passed | Both `v1.2.0` and `2026.1.2` point to `590e9d4`. CI compared the attached lock with the committed copy before publication. |
| Reader installation | Passed | [Linux reader test](https://github.com/spacetelescope/notebook-ci-testing/actions/runs/49685812002/job/153046689122) verified anonymous Pandeia installation, checksums, CRDS context and reuse. |

## Known reproducibility gap in 2026.1.2

The [release lock](https://github.com/spacetelescope/notebook-ci-testing/blob/2026.1.2/refdata-lock.json)
pins `roman_0104.pmap`. **14 of 38 notebooks explicitly assign
`CRDS_CONTEXT = 'roman-edit'` in executable code.** These are all 13
[CRDS reference-file notebooks](https://github.com/spacetelescope/notebook-ci-testing/tree/2026.1.2/notebooks/crds_reference_files)
and [the WFI ground-test notebook](https://github.com/spacetelescope/notebook-ci-testing/blob/2026.1.2/notebooks/ground_test_analysis/wfi_tvac_brightstar.ipynb).
The server can resolve this alias to a different mapping over time. Running the
same release twice can therefore select different calibration files.

The [original area reference-file run](https://github.com/spacetelescope/notebook-ci-testing/actions/runs/49690362434/job/153062384774)
also exposed a separate setup failure. The clean kernel lacked the locked
CRDS settings and tried to read `/grp/crds/cache/config/roman/server_config`.
After clearing inherited variables, each runner imports the published
`shared/notebook_data_dependencies.py` and calls
`ndd.setup_env({}, dependencies=lock_path, verbose=False)` before kernel startup.
This applies the tagged lock's environment defaults without downloading any
datasets. The notebook still requests its own data. The reader creates the
isolated CRDS cache and warns on cells containing
the explicit alias assignment and leaves the released code unchanged.

**A passing run proves execution only.** To establish calibration reproducibility,
record the effective numbered mapping and reference files used at each lookup
and compare them across runs. A startup environment check alone cannot do this.

## Run the reader test

In GitHub Actions, choose **Test published release as a notebook user** and
select **Run workflow** on main. Enter a published CalVer such as `2026.1.2`
or leave it blank for the latest release. Use a schema 2 release with a
numbered Roman CRDS context and the repository's configured `REFDATA_BASE_URL`.
Leave **Execute all published notebooks on separate runners** unchecked for
Pandeia only. Same-repository PRs that change this test also exercise the
area reference-file notebook when present to check direct CRDS imports.

Select the checkbox to run every notebook under `notebooks/` in the selected
release, excluding Jupyter checkpoints. The workflow verifies the lock once
and shares the source tarball as a one-day Actions artifact. Each notebook
gets its own Ubuntu runner, requirements, working directory and home.
Up to four run concurrently. A failure leaves the other jobs running and
marks the overall run unsuccessful. Open the named job for each failure.

Release `2026.1.2` contains 38 notebooks. Each runner downloads its own data,
so multiple notebooks may fetch the same large archives. The reader test
uses standard GitHub-hosted runners, including for notebooks that use
larger runners in other CI workflows. Memory limits, credentials and live
external services can affect results.

### Pandeia checks

The Linux job uses a temporary home, anonymous downloads and the published
source tarball. It downloads about 566 MB of Pandeia archives for 2026.1.2
in addition to the source. It needs no AWS role and creates no release.
The job then installs the published requirements and executes the released
`notebooks/pandeia/pandeia.ipynb` in a fresh Python 3.13 kernel with a second
clean home. The notebook downloads Pandeia again plus about 13 GB of Synphot
archives and queries MAST for Straylight. The workflow clears saved outputs
in memory and fails on errors, timeouts or skipped nonempty code cells.
The Actions summary reports the executed cell count. Scientific accuracy
requires separate validation.

## How to verify the published release manually

1. Confirm both version tags point to the same commit. Compare the attached
   `refdata-lock.json` byte for byte with the copy in that commit.
2. Check the release, repository, distribution URL and numbered CRDS context.
   Count one archive each for Pandeia data, Pandeia PSFs, STPSF and STIPS,
   plus nine for Synphot.
3. Extract the source tarball on a system that preserves symlinks. Use a
   fresh home directory and unset `ROMAN_REFDATA_MANIFEST`, `CRDS_CONTEXT`,
   `pandeia_refdata` and `PSF_DIR`. From `notebooks/pandeia`, run the
   [notebook example](markdown/refdata-snapshots.md#notebook-usage).
4. Confirm only the two requested archives come from CloudFront, both paths
   exist, and the environment matches the locked CRDS context. Repeat the
   installation and check that it reuses the local data.

CRDS calibration files still come from CRDS or a local cache. Straylight
pixels remain on MAST pending confirmation of permanent version-specific URLs.
