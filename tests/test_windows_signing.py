"""Windows signing evidence, binding and staging use fail-closed real validators."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch
import uuid
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))
import build_provenance
import ci_config
import windows_signing
from test_hosted_acceptance import HostedFixture

REPOSITORY = "miyako/Text-to-SVG"
SHA = "a" * 40


def evidence_for(original_hex, signed_hex, *, repository=REPOSITORY, config=None,
                 overrides=None):
    config = config or json.loads((ROOT / "template.json").read_text())
    evidence = {
        "schema_version": 1,
        "source": {
            "repository": repository, "repository_id": "1445137056", "owner_id": "1725068",
            "workflow_ref": "miyako/Text-to-SVG/.github/workflows/windows-signing.yml@refs/heads/main",
            "service_workflow_ref": windows_signing.SERVICE_REF, "ref": "refs/heads/main",
            "event": "workflow_dispatch", "commit": SHA, "run_id": "123", "run_attempt": "1",
            "artifact_id": "456", "artifact_sha256": "1" * 64,
            "policy_ref": windows_signing.POLICY_REF, "policy_sha": "2" * 40,
        },
        "files": [{"path": config["cli"] + ".exe", "original_sha256": original_hex,
                   "signed_sha256": signed_hex,
                   "signature": {"valid": True, "timestamped": True,
                                 "subject": "CN=株式会社フォーディー・ジャパン",
                                 "profile_eku": "1.3.6.1.4.1.311.97",
                                 "signer_root_sha256": "3" * 64,
                                 "timestamp_root_sha256": "3" * 64}}],
    }
    if overrides is not None:
        overrides(evidence)
    return evidence


class WindowsSigningTests(HostedFixture, unittest.TestCase):
    def setUp(self):
        self.fixture()
        self.unsigned = b"unsigned windows executable" * 4
        self.signed = b"authenticode-signed windows executable" * 4
        self.original_hex = hashlib.sha256(self.unsigned).hexdigest()
        self.signed_hex = hashlib.sha256(self.signed).hexdigest()
        self.evidence = evidence_for(self.original_hex, self.signed_hex)

    def stage_unsigned(self):
        target = self.root / "build/windows-x64"
        executable = target / (self.cli + ".exe")
        executable.write_bytes(self.unsigned)
        manifest = dict(self.manifests["windows-x64"])
        manifest["binary_sha256"] = self.original_hex
        self.write("build/windows-x64/build-manifest.json", manifest)

    def artifact_dir(self):
        directory = self.root / "signing-artifact"
        for relative, content in (("evidence.json", json.dumps(self.evidence, indent=2) + "\n"),
                                  ("original/" + self.cli + ".exe", self.unsigned),
                                  ("signed/" + self.cli + ".exe", self.signed)):
            path = directory / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
        return directory

    def test_verify_accepts_signed_bytes_only_with_binding_evidence(self):
        self.stage_unsigned()
        executable = self.root / "build/windows-x64" / (self.cli + ".exe")
        with ExitStack() as stack:
            stack.enter_context(patch.object(build_provenance, "commit", return_value=SHA))
            manifest = build_provenance.verify(self.root, "windows-x64", executable)
            self.assertEqual(manifest["binary_sha256"], self.original_hex)
            # Tampered bytes without evidence are still rejected (unsigned behavior intact).
            executable.write_bytes(self.signed)
            with self.assertRaisesRegex(ValueError, "stale or mixed-source"):
                build_provenance.verify(self.root, "windows-x64", executable)
            # With staged evidence binding the signed bytes to the manifest, verification passes.
            evidence_path = executable.with_name(windows_signing.EVIDENCE_NAME)
            evidence_path.write_text(json.dumps(self.evidence, indent=2) + "\n", encoding="utf-8")
            manifest = build_provenance.verify(self.root, "windows-x64", executable)
            self.assertEqual(manifest["binary_sha256"], self.original_hex)
            evidence_path.unlink()
            broken = evidence_for(self.original_hex, "9" * 64)
            evidence_path.write_text(json.dumps(broken, indent=2) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "evidenced signed bytes"):
                build_provenance.verify(self.root, "windows-x64", executable)

    def test_validate_rejects_unapproved_identity_and_signature_fields(self):
        cases = [
            ({"source": {"repository": "miyako/shadow"}}, "repository"),
            ({"source": {"ref": "refs/heads/feature"}}, "ref"),
            ({"source": {"event": "push"}}, "event"),
            ({"source": {"service_workflow_ref": windows_signing.SERVICE_REF + "@bad"}}, "service_workflow_ref"),
            ({"source": {"policy_ref": "miyako/other@refs/heads/main"}}, "policy_ref"),
            ({"source": {"commit": "short"}}, "commit"),
            ({"source": {"artifact_sha256": "x" * 64}}, "bind the unsigned artifact"),
            ({"files": [{"path": "other.exe"}]}, "exactly"),
            ({"files": [{"path": self.cli + ".exe", "original_sha256": self.original_hex,
                         "signed_sha256": self.signed_hex,
                         "signature": {"valid": False}}]}, "signature"),
        ]
        for overrides, message in cases:
            evidence = evidence_for(self.original_hex, self.signed_hex,
                                    config=self.config, overrides=lambda item, base=overrides:
                                    _merge(item, base))
            with self.assertRaisesRegex(ValueError, message):
                windows_signing.validate(evidence, self.config, REPOSITORY)

    def test_validate_applies_workflow_identity_expectations(self):
        evidence = evidence_for(self.original_hex, self.signed_hex, config=self.config)
        windows_signing.validate(evidence, self.config, REPOSITORY,
                                 caller_workflow_ref=evidence["source"]["workflow_ref"],
                                 repository_id="1445137056", owner_id="1725068",
                                 commit=SHA, run_id="123", run_attempt="1",
                                 unsigned_artifact_id="456")
        with self.assertRaisesRegex(ValueError, "differs from the accepted caller"):
            windows_signing.validate(evidence, self.config, REPOSITORY, commit="b" * 40)

    def test_artifact_verification_and_staging_bind_exact_bytes(self):
        self.stage_unsigned()
        with ExitStack() as stack:
            stack.enter_context(patch.object(build_provenance, "commit", return_value=SHA))
            directory = self.artifact_dir()
            windows_signing.verify_artifact_directory(
                self.root, self.config, directory, repository=REPOSITORY,
                unsigned_artifact_digest="1" * 64,
                expectations={"commit": SHA, "unsigned_artifact_id": "456"})
            executable = windows_signing.stage(
                self.root, self.config, directory, repository=REPOSITORY,
                unsigned_artifact_digest="1" * 64)
            self.assertEqual(executable.read_bytes(), self.signed)
            self.assertEqual(executable.stat().st_mode & 0o777, 0o755)
            staged = windows_signing.require_staged(self.root, self.config, repository=REPOSITORY,
                                                    revision=SHA)
            self.assertEqual(staged, {"path": "Resources/bin/Windows/" + self.cli + ".exe",
                                      "sha256": self.signed_hex,
                                      "subject": self.evidence["files"][0]["signature"]["subject"]})
            with self.assertRaisesRegex(ValueError, "differs from the release revision"):
                windows_signing.require_staged(self.root, self.config, repository=REPOSITORY,
                                               revision="b" * 40)
            with self.assertRaisesRegex(ValueError, "differs from the accepted workflow caller"):
                windows_signing.require_staged(self.root, self.config, repository=REPOSITORY,
                                               revision=SHA, caller_commit="c" * 40)
            staged_caller = windows_signing.require_staged(
                self.root, self.config, repository=REPOSITORY,
                revision="b" * 40, caller_commit=SHA)
            self.assertEqual(staged_caller, staged)

    def test_hosted_acceptance_binds_evidence_to_the_workflow_caller_commit(self):
        caller = "c" * 40
        self.stage_unsigned()
        (self.root / "build/windows-x64" / (self.cli + ".exe")).write_bytes(self.signed)
        evidence = evidence_for(self.original_hex, self.signed_hex, config=self.config)
        evidence["source"]["commit"] = caller
        (self.root / "build/windows-x64" / windows_signing.EVIDENCE_NAME).write_text(
            json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
        self.mocks()
        with patch.dict(os.environ, {"SIGNING_CALLER_COMMIT": caller}):
            report = self.accept(signing=False)
        self.assertEqual(report["steps"]["windows_signing"]["status"], "passed")
        self.assertEqual(report["steps"]["windows_signing"]["details"]["sha256"], self.signed_hex)

    def test_artifact_layout_is_strict(self):
        self.stage_unsigned()
        directory = self.artifact_dir()
        (directory / "signed/extra.dll").write_bytes(b"extra")
        with patch.object(build_provenance, "commit", return_value=SHA):
            with self.assertRaisesRegex(ValueError, "unexpected signing artifact layout"):
                windows_signing.verify_artifact_directory(
                    self.root, self.config, directory, repository=REPOSITORY,
                    unsigned_artifact_digest="1" * 64)
        (directory / "signed/extra.dll").unlink()
        (directory / "signed" / (self.cli + ".exe")).write_bytes(self.unsigned)
        with patch.object(build_provenance, "commit", return_value=SHA):
            with self.assertRaisesRegex(ValueError, "differ from the evidenced hashes"):
                windows_signing.verify_artifact_directory(
                    self.root, self.config, directory, repository=REPOSITORY,
                    unsigned_artifact_digest="1" * 64)

    def test_final_package_must_ship_the_evidenced_signed_bytes(self):
        self.stage_unsigned()
        evidence_file = self.root / "build/windows-x64" / windows_signing.EVIDENCE_NAME
        evidence_file.write_text(json.dumps(self.evidence, indent=2) + "\n", encoding="utf-8")
        archive = self.root / "dist" / (self.name + ".zip")
        archive.parent.mkdir(exist_ok=True)
        prefix = self.name + ".4dbase/Contents/"
        exe_entry = prefix + "Resources/bin/Windows/" + self.cli + ".exe"
        evidence_entry = exe_entry + windows_signing.PACKAGE_EVIDENCE_SUFFIX

        def write_package(executable_bytes, evidence_bytes):
            with zipfile.ZipFile(archive, "w") as packed:
                packed.writestr(prefix, b"")
                packed.writestr(exe_entry, executable_bytes)
                packed.writestr(evidence_entry, evidence_bytes)

        write_package(self.signed, evidence_file.read_bytes())
        check = windows_signing.check_package(self.root, self.config, archive)
        self.assertEqual(check["sha256"], self.signed_hex)
        write_package(self.unsigned, evidence_file.read_bytes())
        with self.assertRaisesRegex(ValueError, "not the evidenced signed bytes"):
            windows_signing.check_package(self.root, self.config, archive)
        write_package(self.signed, b"tampered evidence")
        with self.assertRaisesRegex(ValueError, "evidence differs"):
            windows_signing.check_package(self.root, self.config, archive)

    def test_assemble_ships_evidence_beside_the_signed_executable(self):
        self.stage_unsigned()
        (self.root / "build/windows-x64" / (self.cli + ".exe")).write_bytes(self.signed)
        evidence_file = self.root / "build/windows-x64" / windows_signing.EVIDENCE_NAME
        evidence_file.write_text(json.dumps(self.evidence, indent=2) + "\n", encoding="utf-8")
        for target in ("macos-x64", "macos-arm64"):
            binary = self.root / "build" / target / self.cli
            binary.write_bytes(b"\xcf\xfa\xed\xfe" + bytes(16))
            manifest = dict(self.manifests[target])
            manifest["binary_sha256"] = build_provenance.sha256(binary)
            self.write("build/" + target + "/build-manifest.json", manifest)

        def fake_lipo(command, **kwargs):
            if command[0] == "lipo":
                if "-output" in command:
                    Path(command[command.index("-output") + 1]).write_bytes(
                        b"\xca\xfe\xba\xbe\x00\x00\x00\x02" + b"\xcf\xfa\xed\xfe" * 2)
                return subprocess.CompletedProcess(command, 0, "", "")
            raise AssertionError("unexpected subprocess: " + repr(command))

        with ExitStack() as stack:
            stack.enter_context(patch.object(build_provenance, "commit", return_value=SHA))
            stack.enter_context(patch.object(ci_config.subprocess, "run", side_effect=fake_lipo))
            destination = ci_config.assemble(self.root)
            assembled = destination / "Windows" / (self.cli + ".exe")
            self.assertEqual(assembled.read_bytes(), self.signed)
            shipped = destination / "Windows" / (self.cli + ".exe" + windows_signing.PACKAGE_EVIDENCE_SUFFIX)
            self.assertEqual(shipped.read_bytes(), evidence_file.read_bytes())


def _merge(target, source):
    for key, value in source.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _merge(target[key], value)
        else:
            target[key] = value


if __name__ == "__main__":
    unittest.main()
