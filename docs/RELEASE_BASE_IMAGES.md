# Release base image policy

Last reviewed: 2026-08-16

Readable version tags stay beside OCI index digests so maintainers can see the intended release line while Docker pulls immutable content. The digest is the release control; the tag is update context.

## Current supported release inputs

| Input | Current policy | Evidence limit |
| --- | --- | --- |
| Web build/development Node | `node:26.15.1-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33` | The OCI index contains at least `linux/amd64` and `linux/arm64/v8`; both stages intentionally share it. |
| Web production Nginx | `nginx-mainline=1.31.11-r0` installed from Wolfi into a clean root | Verify the non-root startup script and HTTP checks on the target architecture. |
| Canonical MongoDB | Supply an approved digest through `MONGODB_IMAGE` | Mongo is canonical; refresh requires backup/restore rehearsal and runtime acceptance. |

These registry resolutions were checked on the review date. A digest fixes content; it does not prove vulnerability status, runtime compatibility, data migration safety or a successful target deployment.

Node build and production use Wolfi with Node 26.15.1-r0 from APK. AI and MCP use Wolfi Python 3.14. The locally signed SQLite package targets Linux amd64. Scan each final image independently.

## Release security evidence

The release builds Grype and Syft from checksum-pinned sources with Go 1.27.5.
The upstream binaries contain golang.org/x/net v0.63.0 (GO-2026-7051).
The shared installer pins v0.64.0 and its x/crypto dependency, then verifies
the linked x/net version. Recheck these overrides at each scanner upgrade.

Syft inventories the exact Docker archive once, including Gufo’s Cargo.lock, and
emits native JSON for Grype alongside the CycloneDX evidence. Each image
must contain versioned packages. The release rejects any unresolved vulnerability
(including unknown severity), ignored matches and package alerts.
The Anchore database and its GitHub, NVD and relevant distribution feeds
must be valid and at most 48 hours old. Only the scratch Gufo image has
no distribution feed. A scanner error blocks publication. The release
rechecks the report against the CycloneDX image digest and the loaded
filesystem layers and archived config digest before pushing each tag.

Use the exact release archive for acceptance. Scans of older images can
exercise the gate even when the Dockerfile is unchanged, but only a new
candidate scan covers its actual dependency versions. Grype can match Nix
libraries and binaries by package metadata. A match blocks release pending
review and does not by itself establish exploitability.

The manifest records `grype_sha256` for `*.grype.json` and `sbom_sha256`
for `*.cdx.json`. Private activation requires both hashes for each model
image. Earlier manifests without Grype evidence require a fresh release.

## Controlled update procedure

1. Select a supported tag; do not remove the readable major/runtime tag.
2. Resolve its top-level multi-platform digest with `docker buildx imagetools inspect <tag>`.
3. Inspect `<tag>@sha256:<digest>` and confirm every supported platform, including `linux/amd64` and `linux/arm64/v8` where applicable. Never copy an architecture-specific child digest into a multi-arch release input.
4. Update every occurrence of the same base together. Run the web base-image policy test, build the web targets, and render canonical Compose for development and production.
5. Review upstream release notes and vulnerability results. Digest refreshes are normal dependency changes and require the usual tests and review; automation may open the change but must not bypass these gates.

## Deliberate non-pins and remaining gaps

- First-party release images are published only after the aggregate scan gate. `release-manifest.json` binds the exact master SHA to every registry RepoDigest and the checksums of its Grype/SBOM evidence; `deploy/generic/deploy.sh` consumes those digests directly.
- The private AMD generator and reranker use separate scanned images, `backend-ai-gufo-rocm` and `backend-ai-response-rocm`. Hardware qualification and deployment remain separate gates.
- Infrastructure images in `compose.yaml` remain explicit environment inputs. Their digest qualification is separate from first-party image publication and must not be inferred from a successful application release.
- `deploy/inference/compose.nvidia.yaml` and `compose.amd.yaml` remain standalone provider stacks. Their hardware/model qualification and immutable provider image selection are separate physical gates, not application release claims.


## Reviewed package evidence

The release verifier compares each raw match with the reviewed APK inventory,
matcher and advisory snapshot in `.github/scripts/openjpeg-review.json`.
CVE-2026-157917 and CVE-2026-157918 concern the OpenJPIP server. The reviewed
Wolfi openjpeg 2.5.4-r5 APK ships only libopenjp2, its symlink and metadata.
[Upstream CMake](https://github.com/uclouvain/openjpeg/blob/v2.5.4/CMakeLists.txt)
disables JPIP by default. Check the actual APK file list and checksum again
before changing the evidence. A changed file list or advisory blocks release.
The release generates OpenVEX from verified Grype and CycloneDX evidence
after reloading each archive. The document cannot authorize another build.

The CPU, response and MCP images build SQLite from the pinned 3.55.0 source.
The signed APK keeps the original package name and version. The gate checks
the installed package, mapped library digest, FTS4 control, FTS5 compile
option and missing module against the reviewed FTS5 findings. Applications
requiring FTS5 must restore the module with a patched SQLite and requalify it.

For CVE-2026-19552, compare the installed Python function with the
[CPython 3.14 hostname validation fix](https://github.com/python/cpython/commit/e71fc0b3e4b3c65630396a0dab7ca347ccb6ef62).
The digest covers the UTF-8 source of `ssl.get_server_certificate` stripped
of surrounding whitespace with one final LF. A change to the Wolfi APK,
matcher, advisory or function requires review. Remove the special handling
when the official package scans clean and passes the same runtime checks.

The ingest worker builds both required OpenCV distributions from pinned
PyPI source archives with FFmpeg disabled. Keep their versions aligned with
requirements-ingest.txt. Check the PNG round trip and the absence of FFmpeg
in both the video backend registry and the final image inventory.

Tesseract 5.5.2 is built without archive input or training tools. The OCR
roles retain English, Polish and orientation data. Verify all three before
returning to the distribution package and check libarchive independently.

Gufo serves text inference on ROCm. Its private runtime omits FFmpeg, XDNA
NPU tools, debug downloads and Python developer helpers. It retains libelf
and the GPU runtime. Recheck the Nix dependency graph and dynamic loader
when changing backends. Run the offline extension check before any hardware
qualification. The pinned [Nixpkgs zlib recipe](https://github.com/NixOS/nixpkgs/blob/3ec636362e1816bc2f0888fa0fa2c69f1bc9e504/pkgs/development/libraries/zlib/default.nix)
includes the CVE-2026-85091 fix. The release gate requires the reviewed Nix
output path, Grype match and SHA-256 of libz.so.1 from the loaded image.

The Python image build uses a SHA-256 pinned [Pillow revision](https://github.com/python-pillow/Pillow/commit/f1d7ae17507a9131ee5f7599dd045a6ef4d40e08).
Preserve the removal of ImageMath and the dependency audit. If PyPI cannot
audit the exact development version, the production audit requires an OSV
result for it. To return to a stable wheel, check the upstream advisory,
replace the source requirement and its source checks, remove unused build
dependencies and run the complete dependency, OCR and release checks.
