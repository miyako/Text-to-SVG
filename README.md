# Text-to-SVG

A real **4D 20.7 LTS component** wrapping a self-contained C++17 executable.
FreeType extracts scalable TrueType/OpenType outlines and HarfBuzz shapes text.
The output is standalone SVG containing filled paths, not embedded fonts, text,
bitmaps, raster tracing, centerlines or G-code. No service or Node.js is used.

| Identity | Value |
| --- | --- |
| Repository / component / project / package | `Text-to-SVG` |
| Independent host namespace | `TextToSVG` |
| Public class | `TextOutline` |
| Bundled executable | `text-to-svg` |
| Intended native platforms | macOS universal ARM64 + x86_64; Windows x64 |

This destination repository was adopted from
[miyako/4d-component-template](https://github.com/miyako/4d-component-template).
Neither upstream template is modified. Unsigned local acceptance does **not**
authorize publication, tags, visibility changes or merging to the default branch.
Releases are made only by the [Publish](#publish) workflow.
See [AGENTS.md](AGENTS.md) for the adoption and acceptance gates.

## 4D quickstart

Download `Text-to-SVG.zip` from the repository's
[Latest release](https://github.com/miyako/Text-to-SVG/releases/latest), unpack it,
and install `Text-to-SVG.4dbase` in the host's `Components` folder.
The exact ZIP basename is also the dependency-manager asset identity.
Version **0.1.1** fixes host font aliases and macOS platform-path conversion
inside the wrapper; callers can pass the simple paths shown below.

```4d
var $outline : cs.TextToSVG.TextOutline
var $request; $result : Object
var $output : 4D.File
var $target : Text
$target:="macOS-universal"
If (Is Windows)
    $target:="Windows-x64"
End if
$output:=File("/DATA/lettering.svg")
$outline:=cs.TextToSVG.TextOutline.new($target)
$request:=New object("fontFile"; "/DATA/MyFont.otf"; "faceIndex"; 0)
$request.text:="Office café"
$request.fontSize:=10
$request.units:="mm"
$result:=$outline.convert($request)
If ($result.ok)
    $output.setText($result.value.svg)
Else
    ALERT($result.error.code+": "+$result.error.message)
End if
```

`fontFile` is **Text**, accepting host 4D filesystem paths such as
`/DATA/MyFont.otf` or `/RESOURCES/MyFont.otf`, absolute POSIX paths, and native
platform paths (including macOS HFS `.platformPath` values from existing code).
The component resolves the path; callers need no expansion boilerplate.
Three distinct steps are required internally: `File(path; pathType; *)` selects
the **host** context, the `.platformPath` roundtrip through
`File(...; fk platform path)` materializes the full physical path, and the
expanded `.path` on macOS or `.platformPath` on Windows supplies the C++ JSON.
The `*` matters for context-sensitive host resources; already absolute paths
and expansion of an already-bound object do not need it. It is not added to
the generic expansion roundtrip. Reading the original
virtual object's `.path` alone is not sufficient. The component's own executable
still uses component `/RESOURCES` without `*`. File objects are not request values.
The native CLI itself understands only native paths, not 4D aliases or HFS syntax.

Use your own licensed scalable font;
there is no font-name lookup, fallback or substitution. Do not write an empty
stdout/error response as SVG. Calls are synchronous, have a finite 30-second
process timeout, close stdin and retain stdout, stderr, exit and system errors
separately. A nonempty stderr alone is not a process failure.
For example, `/System/Library/Fonts/ZapfDingbats.ttf` may be a readable font but
does not cover ordinary Latin lettering: `missing_glyph` after fixing its path
is a different error from `invalid_font`. Use a font covering the requested text.

Detailed contracts:
[TextOutline](component/Text-to-SVG/Documentation/Classes/TextOutline.md),
[_CLI](component/Text-to-SVG/Documentation/Classes/_CLI.md),
[_Process](component/Text-to-SVG/Documentation/Classes/_Process.md).
Underscore classes are internal by convention, not a 4D access-control boundary.

## Layout and geometry

Initial scope is **one horizontal left-to-right line**. Kerning, standard
ligatures and combining marks are shaped by HarfBuzz. Japanese
Han/Hiragana/Katakana form one supported script family when the selected font
has the requested glyphs. HarfBuzz is not paragraph or Unicode bidi layout:
right-to-left scripts, directional controls and unsupported mixed-script input
are rejected, not silently guessed. There is no vertical layout or wrapping.
Newlines, tabs and unsupported controls are errors.

`fontSize` is the **em size in the selected unit**, not cap height or visible
ink height. Supported units are `mm`, `pt` (1/72 inch), `px` (1/96 inch) and
`in`. For example 10 mm, 28.3464566929134 pt and 37.7952755905512 px describe
the same physical em size. Numeric path coordinates are in the selected unit.

The initial pen/baseline is `(0,0)`, with SVG X right and Y down. Path data
already includes glyph offsets/advances and Y inversion; the SVG uses it
without a second transform. Contours use `M/L/Q/C/Z` and nonzero filling to
preserve counters/holes. Hinting and bitmap loading are disabled. Visible bounds
include curve extrema, not just endpoints or the control box.

`inkBounds` is `{x,y,width,height}` in these baseline-relative coordinates, or
`null` when there is no visible ink. `advance:{x,y}` is the layout pen movement,
not the ink width. A space can advance without ink. Empty text is valid, with
empty path data, null ink and zero advance. Whitespace-only text is valid.
For ink, SVG `viewBox` is the tight ink rectangle; without ink it is
`0 0 max(advance.x,fontSize) fontSize`, so neither dimension is zero.
SVG physical `width` and `height` carry the selected unit.

Static scalable TrueType and CFF outlines in uncompressed SFNT containers are
supported. `faceIndex` selects a zero-based face in a collection. Variable,
color/SVG and tricky-hinting fonts, WOFF/compressed containers, bitmap-only or
non-outline glyphs, missing glyphs and invalid faces are explicit failures.
Fonts are untrusted parser input; keep dependencies updated deliberately.

## CLI protocol 1

```sh
printf '%s' '{"protocol":1,"fontFile":"/absolute/font.ttf","faceIndex":0,"text":"AV Office","fontSize":10,"units":"mm"}' \
  | ./build/macos-arm64/text-to-svg convert > lettering.json
./build/macos-arm64/text-to-svg --version
```

`convert` takes one UTF-8 JSON object on stdin, terminated by EOF. The 4D wrapper
adds protocol version 1. Required fields: `fontFile`, `text`, `fontSize`, `units`;
optional `faceIndex` defaults to 0. Unknown fields and duplicate JSON keys are
rejected. No shell is invoked.

Success exits 0 with one JSON object plus LF on stdout:

```json
{"protocol":1,"ok":true,"svg":"<svg ...>...</svg>","pathData":"M...Z","inkBounds":{"x":0,"y":-7,"width":12,"height":7},"advance":{"x":13,"y":0},"units":"mm","fontSize":10,"glyphCount":2}
```

The numbers above illustrate the schema, not a font-independent vector.
Failure exits 2, leaves stdout empty and emits a protocol-1
`{"protocol":1,"error":{"code":"...","message":"..."}}` diagnostic plus LF on
stderr. `--version` returns `{"protocol":1,"version":"<template.json version>"}` plus LF.
`--echo <literal>` is a diagnostic argument-roundtrip command used by native
4D host tests; it returns `{"protocol":1,"argument":"..."}`, not SVG.

Limits: request 1 MiB, text 16,384 UTF-8 bytes, font file 64 MiB, font size
positive finite and at most 10,000 selected units, 32,768 shaped glyphs, SVG
output 16 MiB. Malformed UTF-8/JSON, oversize input, unsafe layout and invalid
geometry fail explicitly. The subprocess isolates font/shaping work from 4D.
No asynchronous or concurrent shared engine state is installed in the host.

| CLI error code | Meaning |
| --- | --- |
| `invalid_arguments` | Unsupported command or argument count |
| `invalid_json` | Malformed/duplicate/deep JSON or numeric parse overflow |
| `invalid_request` | Invalid field, type, value or UTF-8 |
| `unsupported_layout` | Unsupported script family, control or layout |
| `invalid_font` | Unreadable/invalid font, unsupported format or face |
| `missing_glyph` | Input or shaped glyph is absent; no substitution |
| `unsupported_glyph` | Non-outline or degenerate ink geometry |
| `limit_exceeded` | Input, font, text, glyph or numeric resource limit |
| `output_limit` | Path/output budget reached before unbounded growth |
| `internal_error` | Unexpected engine/system exception |

## Build and local acceptance

Only C++ is retained. CMake dependency definitions pin FreeType, HarfBuzz and
the JSON parser to immutable downloads/checksums. They build static libraries;
macOS uses OS system runtimes and Windows selects the static MSVC CRT.
Native C++ builds inspect actual Mach-O/PE imports and reject unbundled
third-party or dynamic MSVC runtime dependencies; import inspection is not
Windows execution or Windows 4D evidence.
Configuration needs network access to acquire pinned source dependencies, but
conversion never downloads anything. Fixture fonts are licensed test inputs,
not runtime font fallback or bundled component fonts.

```sh
python3 scripts/doctor.py --root .
python3 scripts/build_cli.py --root . --target macos-arm64
python3 -m unittest discover -s tests -v
python3 scripts/generate_icons.py --check
```

Choose the **actual native target** (`macos-arm64`, `macos-x64`,
`windows-x64`). C++ cross mode is intentionally unsupported by the template.
Obtain all three binaries and their manifests from native builds of the same
revision/source inputs before resource assembly. Never mix stale artifacts or
label Rosetta/cross-compilation as native Intel/Windows execution.

```sh
python3 scripts/ci_config.py assemble --root .
python3 scripts/ci_config.py download-tool4d --root .
python3 scripts/test_4d.py --root . --tool4d .tools/tool4d.app/Contents/MacOS/tool4d
python3 scripts/compile_component.py --root . --tool4d .tools/tool4d.app/Contents/MacOS/tool4d
python3 scripts/package_component.py --root . --repository miyako/Text-to-SVG \
  --tag "$(python3 -c 'import json; print(json.load(open("template.json"))["version"])')" --unpack-test
python3 scripts/test_4d.py --root . --tool4d .tools/tool4d.app/Contents/MacOS/tool4d \
  --component build/release-test/Text-to-SVG.4dbase
```

The `--tag` above validates identity only; it creates/pushes no tag.
Free unsigned local tool4d compilation needs no activation or signing secrets.
For build-only hosted source/compiled-package checks on a branch, dispatch
the normal CI workflow with `run_4d=true` (or set the Actions variable
`FOURD_ENABLED=true`). This uses no Apple signing secrets, creates no tags and
publishes nothing:

```sh
gh workflow run ci.yml --ref BRANCH -f run_4d=true
```

The `compiled-validation` CI artifact retains the unsigned patch ZIP and fresh
source/compiler/compiled-host evidence. A patch-validation ZIP is not a new
published version and must not replace the existing release's assets.
The approved compiler is **20.7 build 101905, macOS ARM64**, downloaded from
the stable URL in `package.json.tool`:
`https://resources-download.4d.com/release/20.x/20.7/101905/mac/tool4d_arm64.tar.xz`.
The vendor currently redirects to its exact HTTPS `builds2.4d.com` CDN hostname.
Every redirect hop is origin-checked, the immutable archive SHA256 remains
mandatory, and extraction rejects unsafe paths. Expiring signed CDN URLs are
not configuration inputs.

When all required artifacts are available,
`scripts/accept_local.py --root . --repository miyako/Text-to-SVG --tool4d PATH`
records the full pipeline. A compiled package must be loaded from the **actual
unpacked source-stripped ZIP** with `Is compiled mode=True`. Fresh compilation
and generated completion metadata alone do not prove package loading.

Artifacts/evidence: `build/acceptance.json`, `build/source-host-status.json`,
`build/compile-status.json`, `build/compiled-host-status.json`, and, only after
the package gates succeed, `dist/Text-to-SVG.zip` with adjacent
`dist/Text-to-SVG.acceptance.json`. A failed attempt does not approve an old ZIP.
`passed`, `failed` and `not_run` are distinct. Partial local acceptance is
**not release ready**. Native Intel/Windows CLI and 4D execution,
dependency-manager download/install and optional signing require separate
evidence.

## Publish

There are two workflows: **CI** (push/pull request validation) and **Publish**,
the only release workflow. To release, open
**Actions → Publish → Run workflow** on `main` and choose `mode`:
`patch` (default), `minor` or `major`.

Publish then:

1. Reads the latest stable release tag (bare `X.Y.Z`, or a legacy `vX.Y.Z`;
   prerelease tags are ignored), bumps it per `mode` (for example `v0.1.1` →
   `0.1.2` / `0.2.0` / `1.0.0`), and falls back to `template.json` when no tag
   exists. `scripts/bump_version.py` writes that version into `template.json`,
   `package.json`, `cli/CMakeLists.txt`, the `TextOutline` CLI-version check and
   the host-test fixtures, and the workflow commits `Release X.Y.Z` to `main`.
2. Reuses CI (`workflow_call`) to build and test the native CLI on macOS
   Intel, macOS ARM64 and Windows x64 from that commit.
3. On macOS 15 (`scripts/accept_hosted.py`): assembles Resources, runs the source
   host, compiles with the pinned free tool4d, host-tests the unsigned compiled
   ZIP, codesigns and notarizes it, and host-tests the exact signed ZIP.
4. Authenticode-signs the Windows x64 CLI (`text-to-svg.exe`) through the pinned
   central signing service (`miyako/4d-windows-signing`): the exact CI-built
   bytes are staged, signed via the service's OIDC-authorized reusable workflow,
   and the returned evidence binds original and signed SHA256 digests to the
   CLI build manifest before the signed bytes replace the unsigned executable.
5. Creates the bare tag `X.Y.Z` (never `v`-prefixed) and a GitHub release named
   `X.Y.Z` with `Text-to-SVG.zip`, `Text-to-SVG.dmg`, `Text-to-SVG-signing.json`
   and `Text-to-SVG.acceptance.json`. The released ZIP ships the centrally
   signed Windows executable with its `.signing-evidence.json` sidecar.

A failed run can simply be re-run: the version files already match, so nothing
new is committed, and no tag is created until every check has passed.

Six Actions secrets are required: `APPLE_DEVELOPER_ID_CERTIFICATE`
(base64 Developer ID Application P12 with private key),
`APPLE_DEVELOPER_ID_CERTIFICATE_PASSWORD`, `KEYCHAIN_PASSWORD`,
`NOTARYTOOL_APPLE_ID`, `NOTARYTOOL_PASSWORD` (app-specific), and
`NOTARYTOOL_TEAM_ID`. The signing identity is derived from the imported
certificate and checked against the configured team. There is no
`CODESIGN_APPLE_ID` secret or normal Apple account password. Secrets are only
exposed to the macOS build job; only the final release job gets write access.

Signing covers an isolated extracted copy: the universal CLI and actual Mach-O
component Libraries, not `.4DZ` data or arbitrary Resources. Developer ID, team,
hardened runtime and secure timestamps are verified. Certificates/keychains live
only in isolated runner-temporary storage, with `finally` cleanup and an
independent `always()` workflow cleanup. A signed DMG is submitted to Apple;
only explicit notarization `Accepted` permits stapling. Every native payload is
checked with `codesign --check-notarization -R=notarized`, and the DMG must pass
Gatekeeper's open assessment. The dependency-manager ZIP is produced from the
mounted, stapled DMG (**ZIP files cannot be stapled**). `release_assets.py`
re-verifies every delivered byte against the adjacent evidence before release.
Native Intel/Windows 4D loading remains `not_run`; Windows Authenticode signing
is now verified (see below).

### Central Windows Authenticode signing

Windows executables are signed by the central service at
`miyako/4d-windows-signing` ([policy](https://github.com/miyako/4d-windows-signing/blob/main/policy/signing-policy.json)),
which owns the Azure Trusted Signing account and profile. Callers invoke its
`sign-windows.yml` reusable workflow pinned to an exact commit; Azure federated
credentials trust only that pinned `job_workflow_ref`, so the pin and the
cloud-side federated identity credential must change together. The service
checks each caller against an allowlist that records the repository, its
repository/owner IDs, the caller workflow ref, ref, event, exact signed files
and the OIDC subject — anything outside the policy fails closed. Evidence
(`evidence.json`) returned with the signed bytes records both digests, the
signature subject, timestamping and the policy revision; `windows_signing.py`
validates it strictly and refuses any byte mismatch.

`.github/workflows/windows-signing.yml` is a manual canary: it builds the
unsigned Windows CLI from `main`, sends it through the same pinned service, and
verifies the signed artifact and evidence against every identity field (run,
commit, artifact digests) — proving the enrolled signing path works between
releases. Publish uses the identical pinned service, so the released
`Resources/bin/Windows/text-to-svg.exe` is the centrally signed bytes, bound to
the CI build manifest by `windows_signing.py` before packaging.

## Licensing

Scaffold and original wrapper code: [MIT](LICENSE). Keep the original copyright
notice. FreeType, HarfBuzz and JSON parser redistribution notices are included
under `component/Text-to-SVG/Resources/licenses/`; fixture fonts have their own
licenses/provenance under `tests/fonts/`. Review all relevant licenses when
changing dependencies; notice file presence is not a legal audit.
4D/tool4d is separately licensed vendor software and is never bundled.
The signing lifecycle reuses/adapts MIT implementation patterns from
`miyako/4d-component-template` signed-lifecycle revision
`96da0b4a0f628536b906855a03f2a54ec6cdb002` and `miyako/hash`; it does not copy
their component identities, feature fixtures or signing credentials.
