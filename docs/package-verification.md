# Verify package contents before installation

Run verification from a source checkout whose revision you have reviewed:

```sh
python3 scripts/package.py --output dist
python3 scripts/verify_package.py dist/agent-team-2.10.0.zip
```

The verifier compares every archive entry with the current source manifest and
file bytes. It rejects extra, missing or duplicate entries, non-regular files,
encrypted entries, changed content and oversized archives. The listed entries
must fill the archive from its first byte up to the central directory, and each
local header must agree with its central directory entry, so an extractor that
streams local headers (such as `bsdtar` reading a pipe) unpacks exactly the
members that were compared. Data descriptors are rejected; the included builder
never writes them. It reads the ZIP without extracting or executing any member. Archives are limited to 32 MiB;
decompression is bounded to each expected source file's size. The digest and
member checks use the same bounded in-memory archive snapshot, even if the
archive path is replaced during verification. The result describes that
snapshot, not later changes to the file; keep the verified archive unchanged
until installation.

Supported member methods are Stored (0) and Deflate (8). The included builder
stores members uncompressed (method 0), so the archive digest does not depend
on the interpreter's zlib: CPython builds that ship zlib-ng produce different
Deflate bytes from the same source. Deflate remains accepted so archives from
0.5.0 and earlier still verify. The verifier deliberately rejects BZIP2, LZMA, Zstandard and all
other methods before opening their members, even when the installed Python
supports those codecs. This narrows acceptance of custom recompressed archives;
rebuild from reviewed source with the included builder to obtain a supported
package. Valid and corrupt members using a rejected method receive the same
generic JSON failure and exit status 1. No codec is enabled automatically by a
Python upgrade.

If you obtained an expected digest through a trusted channel, pass it with
`--sha256` followed by the 64-character digest. The result includes the computed
SHA-256, source version and file count. Exit status 0 means verification passed;
1 means it failed. Installation remains a separate explicit action: extract the
verified archive into a fresh directory and run its
`scripts/install_skill.py --project path/to/project`, which copies only the
skill files into a new `.agents/skills/agent-team-os` directory, or into
`.claude/skills/agent-team-os` with `--host claude-code`. See
[install](../README.md#install). Running a tool in the installed folder can leave
`scripts/__pycache__`. `--compare` reports it as extra, because Python can run a
cached file in place of the source beside it. Delete that folder and compare
again.

A checksum downloaded beside an archive detects accidental corruption but does
not independently authenticate its publisher; see
[Verify publisher provenance](#verify-publisher-provenance) for that. Comparing against an unreviewed
or attacker-modified source tree does not establish trust. Use the checker from
your reviewed source, not an unchecked downloaded script. It verifies a package
against that source revision, not against whichever release happens to be latest.

## Verify publisher provenance

Releases from 0.6.0 on carry a build provenance attestation. The release
workflow creates it with `actions/attest` after it has built the archive from
the tagged commit and verified it against that source. With the GitHub CLI,
download a release and check that the archive was built by this repository's
release workflow:

```sh
gh release download v<version> -R EauDoon/agent-team-os
gh attestation verify agent-team-<version>.zip --repo EauDoon/agent-team-os
```

A passing attestation shows which repository, workflow and commit produced the
archive. It does not review that commit for you, so still compare the archive
with reviewed source using `scripts/verify_package.py`. Because members are
stored uncompressed, a build of the tagged commit on any supported Python
reproduces the published SHA-256. Releases before 0.6.0 have no attestation.
