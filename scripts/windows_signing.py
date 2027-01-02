#!/usr/bin/env python3
"""Windows Authenticode signing evidence from the central signing service.

The reusable workflow ``miyako/4d-windows-signing/.github/workflows/sign-windows.yml``
signs approved PE files through Azure Trusted Signing and returns an artifact
containing ``evidence.json``, ``original/<file>`` and ``signed/<file>``. This
module validates that evidence, binds the signed bytes to the provenance-verified
unsigned build manifest, and stages them into ``build/windows-x64``. Every check
is fail-closed: without valid evidence the unsigned build behavior is unchanged.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import zipfile

from build_provenance import sha256, verify

# The exact reusable-workflow pin trusted by the central Entra flexible FIC;
# a different pin requires a coordinated FIC and policy update upstream.
SERVICE_WORKFLOW = "miyako/4d-windows-signing/.github/workflows/sign-windows.yml"
SERVICE_PIN = "64b109de5473650452815bffe045dc2006abfaf4"
SERVICE_REF = SERVICE_WORKFLOW + "@" + SERVICE_PIN
POLICY_REF = "miyako/4d-windows-signing@refs/heads/main"
EVIDENCE_NAME = "windows-signing-evidence.json"
HEX64 = r"[0-9a-fA-F]{64}"
HEX40 = r"[0-9a-f]{40}"
PACKAGE_EVIDENCE_SUFFIX = ".signing-evidence.json"


def evidence_path(root, config):
    return Path(root) / "build" / "windows-x64" / EVIDENCE_NAME


def load(root, config):
    """Return the staged evidence object, or None when the build is unsigned."""
    path = evidence_path(root, config)
    if not path.exists():
        return None
    if path.is_symlink() or not path.is_file():
        raise ValueError("windows signing evidence must be a regular file")
    return json.loads(path.read_text(encoding="utf-8"))


def _nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def validate(evidence, config, repository, *, caller_workflow_ref=None, repository_id=None,
             owner_id=None, commit=None, run_id=None, run_attempt=None,
             unsigned_artifact_id=None):
    """Strictly validate evidence identity against the known central service."""
    if not isinstance(evidence, dict) or evidence.get("schema_version") != 1:
        raise ValueError("windows signing evidence schema is unsupported")
    source = evidence.get("source")
    if not isinstance(source, dict):
        raise ValueError("windows signing evidence source is missing")
    expected = {
        "repository": repository,
        "ref": "refs/heads/main",
        "event": "workflow_dispatch",
        "service_workflow_ref": SERVICE_REF,
        "policy_ref": POLICY_REF,
    }
    for key, value in expected.items():
        if source.get(key) != value:
            raise ValueError(f"windows signing evidence source {key} is not approved")
    for key in ("repository_id", "owner_id", "run_id", "run_attempt", "artifact_id"):
        if not isinstance(source.get(key), str) or not re.fullmatch(r"[0-9]+", source[key]):
            raise ValueError(f"windows signing evidence source {key} is invalid")
    expectations = {
        "repository_id": repository_id,
        "owner_id": owner_id,
        "run_id": run_id,
        "run_attempt": run_attempt,
        "artifact_id": unsigned_artifact_id,
        "workflow_ref": caller_workflow_ref,
        "commit": commit,
    }
    for key, value in expectations.items():
        if value is not None and source.get(key) != str(value):
            raise ValueError(f"windows signing evidence source {key} differs from the accepted caller")
    if not re.fullmatch(HEX40, source.get("commit") or ""):
        raise ValueError("windows signing evidence source commit is invalid")
    if not re.fullmatch(HEX64, source.get("artifact_sha256") or ""):
        raise ValueError("windows signing evidence does not bind the unsigned artifact")
    if not re.fullmatch(HEX40, source.get("policy_sha") or ""):
        raise ValueError("windows signing evidence policy revision is invalid")
    if not _nonempty(source.get("workflow_ref")):
        raise ValueError("windows signing evidence caller workflow is missing")
    files = evidence.get("files")
    if (not isinstance(files, list) or len(files) != 1
            or not isinstance(files[0], dict)
            or files[0].get("path") != config["cli"] + ".exe"):
        raise ValueError("windows signing evidence does not cover exactly the configured executable")
    for key in ("original_sha256", "signed_sha256"):
        if not re.fullmatch(HEX64, files[0].get(key) or ""):
            raise ValueError(f"windows signing evidence {key} is invalid")
    signature = files[0].get("signature")
    if (not isinstance(signature, dict) or signature.get("valid") is not True
            or signature.get("timestamped") is not True
            or not _nonempty(signature.get("subject"))
            or not _nonempty(signature.get("profile_eku"))
            or not re.fullmatch(HEX64, signature.get("signer_root_sha256") or "")
            or not re.fullmatch(HEX64, signature.get("timestamp_root_sha256") or "")):
        raise ValueError("windows signing evidence signature or timestamp is not verified")
    return files[0]


def verify_manifest_binding(evidence_path, manifest, executable):
    """Bind an evidence file next to an executable to its provenance manifest.

    Repository/revision identity is checked by validate() during staging;
    here only the schema, signature validity and byte binding are enforced.
    """
    evidence = json.loads(Path(evidence_path).read_text(encoding="utf-8"))
    if not isinstance(evidence, dict) or evidence.get("schema_version") != 1:
        raise ValueError("windows signing evidence schema is unsupported")
    files = evidence.get("files")
    if (not isinstance(files, list) or len(files) != 1 or not isinstance(files[0], dict)
            or files[0].get("path") != Path(executable).name):
        raise ValueError("windows signing evidence does not cover exactly this executable")
    if files[0].get("original_sha256") != manifest.get("binary_sha256"):
        raise ValueError("signed executable does not derive from the manifest-verified build")
    if files[0].get("signed_sha256") != sha256(executable):
        raise ValueError("windows executable bytes differ from the evidenced signed bytes")
    signature = files[0].get("signature")
    if (not isinstance(signature, dict) or signature.get("valid") is not True
            or signature.get("timestamped") is not True
            or not _nonempty(signature.get("subject"))
            or not _nonempty(signature.get("profile_eku"))
            or not re.fullmatch(HEX64, signature.get("signer_root_sha256") or "")
            or not re.fullmatch(HEX64, signature.get("timestamp_root_sha256") or "")):
        raise ValueError("windows signing evidence signature or timestamp is not verified")


def verify_binding(evidence, config, root, *, repository, revision=None,
                   unsigned_artifact_digest=None, expectations=None,
                   caller_commit=None):
    """Validate evidence identity and bind it to the provenance-verified manifest.

    The central service records the caller workflow's triggering commit. When the
    release commit is created inside the same workflow run that commit differs
    from the release revision; caller_commit carries the accepted triggering SHA.
    """
    file = validate(evidence, config, repository, **(expectations or {}))
    unsigned = Path(root) / "build" / "windows-x64" / (config["cli"] + ".exe")
    manifest = verify(root, "windows-x64", unsigned)
    if file["original_sha256"] != manifest.get("binary_sha256"):
        raise ValueError("signed executable does not derive from the manifest-verified build")
    if caller_commit is not None:
        if not re.fullmatch(HEX40, caller_commit):
            raise ValueError("windows signing caller commit is invalid")
        if evidence["source"]["commit"] != caller_commit:
            raise ValueError("windows signing evidence commit differs from the accepted workflow caller")
    elif revision is not None and evidence["source"]["commit"] != revision:
        raise ValueError("windows signing evidence commit differs from the release revision")
    if (unsigned_artifact_digest is not None
            and evidence["source"]["artifact_sha256"].lower() != unsigned_artifact_digest.lower()):
        raise ValueError("windows signing evidence does not bind the accepted unsigned artifact")
    return file


def verify_artifact_directory(root, config, artifact_dir, *, repository,
                              unsigned_artifact_digest, expectations=None):
    """Verify the central signing artifact layout, evidence and byte hashes."""
    artifact_dir = Path(artifact_dir)
    if any(path.is_symlink() for path in [artifact_dir, *artifact_dir.parents]):
        raise ValueError("signing artifact directory must not traverse symlinks")
    name = config["cli"] + ".exe"
    expected_paths = {
        "evidence.json",
        "original/" + name,
        "signed/" + name,
    }
    if not artifact_dir.is_dir():
        raise ValueError("signing artifact directory is missing")
    actual_paths = {
        path.relative_to(artifact_dir).as_posix()
        for path in artifact_dir.rglob("*") if path.is_file()
    }
    if actual_paths != expected_paths:
        raise ValueError(f"unexpected signing artifact layout: {sorted(actual_paths)}")
    evidence = json.loads((artifact_dir / "evidence.json").read_text(encoding="utf-8"))
    file = verify_binding(evidence, config, root, repository=repository,
                          unsigned_artifact_digest=unsigned_artifact_digest,
                          expectations=expectations)
    original = (artifact_dir / "original" / name).read_bytes()
    signed = (artifact_dir / "signed" / name).read_bytes()
    if (hashlib.sha256(original).hexdigest() != file["original_sha256"]
            or hashlib.sha256(signed).hexdigest() != file["signed_sha256"]
            or signed == original):
        raise ValueError("signing artifact bytes differ from the evidenced hashes")
    return evidence


def stage(root, config, artifact_dir, *, repository, unsigned_artifact_digest,
          expectations=None):
    """Stage the verified signed executable and evidence into build/windows-x64."""
    root = Path(root).resolve()
    evidence = verify_artifact_directory(root, config, artifact_dir, repository=repository,
                                         unsigned_artifact_digest=unsigned_artifact_digest,
                                         expectations=expectations)
    name = config["cli"] + ".exe"
    executable = root / "build" / "windows-x64" / name
    destination_evidence = evidence_path(root, config)
    if any(path.is_symlink() for path in [executable, executable.parent,
                                          destination_evidence, destination_evidence.parent]):
        raise ValueError("windows signing staging destination must not traverse symlinks")
    signed = (Path(artifact_dir) / "signed" / name).read_bytes()
    temporary = executable.with_name(executable.name + ".signed.tmp")
    temporary.write_bytes(signed)
    temporary.chmod(0o755)
    os.replace(temporary, executable)
    destination_evidence.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    verify(root, "windows-x64", executable)
    return executable


def require_staged(root, config, *, repository, revision, caller_commit=None):
    """Fail closed unless valid evidence binds the staged signed executable."""
    evidence = load(root, config)
    if evidence is None:
        raise ValueError("windows signing evidence is required but missing")
    file = verify_binding(evidence, config, root, repository=repository, revision=revision,
                          caller_commit=caller_commit)
    executable = Path(root) / "build" / "windows-x64" / (config["cli"] + ".exe")
    if sha256(executable) != file["signed_sha256"].lower():
        raise ValueError("staged windows executable differs from the evidenced signed bytes")
    return {"path": "Resources/bin/Windows/" + config["cli"] + ".exe",
            "sha256": file["signed_sha256"].lower(),
            "subject": file["signature"]["subject"]}


def check_package(root, config, archive):
    """Verify the final package ships the evidenced signed bytes and evidence."""
    evidence = load(root, config)
    if evidence is None:
        raise ValueError("windows signing evidence is required but missing")
    file = validate(evidence, config, os.environ.get("GITHUB_REPOSITORY")
                    or "miyako/" + config["repository"])
    prefix = config["repository"] + ".4dbase/"
    executable_name = prefix + "Contents/Resources/bin/Windows/" + config["cli"] + ".exe"
    evidence_name = executable_name + PACKAGE_EVIDENCE_SUFFIX
    seen = {}
    with zipfile.ZipFile(archive) as packed:
        for entry in packed.infolist():
            mode = entry.external_attr >> 16
            if entry.filename in seen or stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR):
                raise ValueError("unsafe or duplicate package entry near windows signing evidence")
            seen[entry.filename] = entry
        for required in (executable_name, evidence_name):
            if required not in seen:
                raise ValueError("final package is missing " + required)
        executable = packed.read(seen[executable_name])
        if hashlib.sha256(executable).hexdigest() != file["signed_sha256"].lower():
            raise ValueError("final package Windows executable is not the evidenced signed bytes")
        if packed.read(seen[evidence_name]) != (evidence_path(root, config)).read_bytes():
            raise ValueError("final package windows signing evidence differs from the accepted evidence")
    return {"path": "Resources/bin/Windows/" + config["cli"] + ".exe",
            "sha256": file["signed_sha256"].lower(),
            "subject": file["signature"]["subject"]}


def _add_identity_arguments(subparser):
    subparser.add_argument("--repository-id", default=None)
    subparser.add_argument("--owner-id", default=None)
    subparser.add_argument("--caller-workflow-ref", default=None)
    subparser.add_argument("--commit", default=None)
    subparser.add_argument("--run-id", default=None)
    subparser.add_argument("--run-attempt", default=None)
    subparser.add_argument("--unsigned-artifact-id", default=None)


def _identity(args):
    return {key: value for key, value in {
        "repository_id": args.repository_id,
        "owner_id": args.owner_id,
        "caller_workflow_ref": args.caller_workflow_ref,
        "commit": args.commit,
        "run_id": args.run_id,
        "run_attempt": args.run_attempt,
        "unsigned_artifact_id": args.unsigned_artifact_id,
    }.items() if value is not None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    def repository_argument(subparser):
        subparser.add_argument("--repository", required=True)

    for command in ("verify-artifact", "stage"):
        subparser = commands.add_parser(
            command, help="verify (and for stage, stage) a central signing artifact directory")
        subparser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
        subparser.add_argument("--artifact-dir", required=True, type=Path)
        repository_argument(subparser)
        subparser.add_argument("--unsigned-artifact-digest", required=True)
        _add_identity_arguments(subparser)

    args = parser.parse_args()
    try:
        from ci_config import load_config
        config = load_config(args.root, initialized=True)
        expectations = _identity(args)
        if args.command == "verify-artifact":
            verify_artifact_directory(args.root, config, args.artifact_dir,
                                      repository=args.repository,
                                      unsigned_artifact_digest=args.unsigned_artifact_digest,
                                      expectations=expectations)
            print("windows signing artifact verified")
        elif args.command == "stage":
            executable = stage(args.root, config, args.artifact_dir,
                               repository=args.repository,
                               unsigned_artifact_digest=args.unsigned_artifact_digest,
                               expectations=expectations)
            print(executable)
    except (ValueError, OSError, KeyError, TypeError, zipfile.BadZipFile) as error:
        parser.exit(2, f"windows signing failed: {error}\n")


if __name__ == "__main__":
    main()
