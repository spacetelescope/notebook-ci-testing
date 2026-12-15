# Roman reference-data release testing

**15 December 2026 · In progress** — [Full release run](https://github.com/spacetelescope/notebook-ci-testing/actions/runs/49634211101/job/152863297577)

The first institutional test targets `2026.1.2` on
[`notebook-ci-testing` at `2d4e710`](https://github.com/spacetelescope/notebook-ci-testing/commit/2d4e710bdf8f4cc40594b82c743c4add737bdc96).
The release should preserve all 13 archives while allowing readers to download
only the datasets they request. See [snapshot setup](markdown/refdata-snapshots.md).

## Evidence

| Check | Result | Evidence |
| --- | --- | --- |
| Installer, release numbering and CRDS tests | Passed | [Linux PR tests](https://github.com/spacetelescope/notebook-ci-testing/actions/runs/49632752425/job/152858028440) ran the offline suite, including the notebook symlink case. |
| AWS identity and anonymous delivery | Passed | [Smoke test](https://github.com/spacetelescope/notebook-ci-testing/actions/runs/49633913939/job/152862416995) assumed the upload role via OIDC and verified the SHA-256 of an existing synthetic archive through CloudFront. Reuse did not exercise a new S3 write. |
| Release preparation | Passed | The runner reported 85.1 GiB free. CI resolved and verified `roman-edit` as `roman_0104.pmap`. |
| Source downloads | In progress | 8 of 13 downloaded, including Pandeia data, Pandeia PSFs, STPSF, STIPS and the first four Synphot archives. Synphot archive 5 of 9 started. |
| S3 publication and CloudFront checks | Pending | Identify newly uploaded objects separately from reused objects. Verify all 13 archives. |
| Tagged source and release asset | Pending | Compare both tags and the attached lock against the tagged copy. |
| Reader installation | Pending | Verify on-demand installation from a fresh checkout with no AWS credentials. |

## How to verify the published release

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
