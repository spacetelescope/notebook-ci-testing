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
| Reader installation | Passed | [Linux reader test](https://github.com/spacetelescope/notebook-ci-testing/actions/runs/49685812002/job/153046689122) compared both locks, installed only Pandeia data and PSFs anonymously from CloudFront, verified sizes and SHA-256, applied `roman_0104.pmap` and reused both datasets without downloading again. |

## Run the reader test

In GitHub Actions, choose **Test published release as a notebook user** and
select **Run workflow** on main. Enter a published CalVer such as `2026.1.2`
or leave it blank for the latest release. Use a schema 2 release with a
numbered Roman CRDS context and the repository's configured `REFDATA_BASE_URL`.
The job also runs on same-repository PRs that change this test.

The Linux job uses a temporary home, anonymous downloads and the published
source tarball. It downloads about 566 MB of Pandeia archives for 2026.1.2
in addition to the source. It needs no AWS role and creates no release.
Review the Actions summary for the tag and passing checks. This tests data
installation and environment setup. Full science notebook execution is outside its scope.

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
