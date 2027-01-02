"""CI validates; Publish is the single signed release workflow."""
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github/workflows"
SECRETS = (
    "APPLE_DEVELOPER_ID_CERTIFICATE", "APPLE_DEVELOPER_ID_CERTIFICATE_PASSWORD",
    "KEYCHAIN_PASSWORD", "NOTARYTOOL_APPLE_ID", "NOTARYTOOL_PASSWORD",
    "NOTARYTOOL_TEAM_ID",
)
CENTRAL_SIGNING_REF = ("miyako/4d-windows-signing/.github/workflows/sign-windows.yml"
                       "@64b109de5473650452815bffe045dc2006abfaf4")
WINDOWS_IDENTITY = ("miyako/Text-to-SVG", "1445137056", "1725068")


class WorkflowTests(unittest.TestCase):
    def test_only_ci_icons_publish_and_windows_signing_exist(self):
        self.assertEqual(sorted(path.name for path in WORKFLOWS.iterdir()),
                         ["ci.yml", "icons.yml", "publish.yml", "windows-signing.yml"])

    def test_ci_is_secret_free_and_never_publishes(self):
        ci = (WORKFLOWS / "ci.yml").read_text()
        self.assertIn("name: CI\n", ci)
        self.assertIn("pull_request:", ci)
        self.assertIn("workflow_call:", ci)
        self.assertIn("vars.FOURD_ENABLED == 'true' || inputs.run_4d", ci)
        for forbidden in ("secrets.", "sign_release.py", "--publish", "contents: write",
                          "source_sha", "release_call", "candidate", "prerelease"):
            self.assertNotIn(forbidden, ci)

    def test_publish_has_only_a_mode_choice(self):
        publish = (WORKFLOWS / "publish.yml").read_text()
        self.assertIn("name: Publish\n", publish)
        header = publish[:publish.index("permissions:")]
        self.assertIn("workflow_dispatch:", header)
        self.assertNotIn("push:", header)
        self.assertNotIn("tags:", header)
        self.assertEqual(header.count("type:"), 1)
        self.assertIn("type: choice", header)
        for option in ("- patch", "- minor", "- major"):
            self.assertIn(option, header)
        self.assertIn("default: patch", header)
        for forbidden in ("version_tag", "source_sha", "zip_sha256", "candidate", "prerelease"):
            self.assertNotIn(forbidden, publish)

    def test_publish_bumps_on_main_then_builds_signs_and_releases(self):
        publish = (WORKFLOWS / "publish.yml").read_text()
        order = ["bump_version.py --mode \"$MODE\" --write", "git push origin HEAD:main",
                 "uses: ./.github/workflows/ci.yml", "accept_hosted.py",
                 "--require-apple-signing", "name: compiled-release",
                 "name: windows-signing-evidence\n          path: build/windows-x64\n",
                 "--require-apple-signing\n          --require-windows-signing --publish"]
        positions = [publish.index(item) for item in order]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("github.ref != 'refs/heads/main'", publish)
        self.assertIn("ref: main", publish)
        self.assertIn("cancel-in-progress: false", publish)
        self.assertNotIn("secrets: inherit", publish)
        self.assertNotIn("CODESIGN_APPLE_ID", publish)
        for name in SECRETS:
            self.assertIn(name + ": ${{ secrets." + name + " }}", publish)
        self.assertIn("if: always()\n        run: python scripts/sign_release.py cleanup", publish)
        self.assertNotIn("continue-on-error", publish)
        self.assertNotIn("git tag", publish)

    def test_secrets_and_write_token_are_separated(self):
        publish = (WORKFLOWS / "publish.yml").read_text()
        build = publish[publish.index("\n  build:"):publish.index("\n  release:")]
        release = publish[publish.index("\n  release:"):]
        self.assertIn("secrets.", build)
        self.assertNotIn("contents: write", build)
        self.assertIn("persist-credentials: false", build)
        self.assertNotIn("secrets.", release)
        self.assertIn("contents: write", release)

    def test_windows_signing_canary_is_dispatch_only_and_secret_free(self):
        canary = (WORKFLOWS / "windows-signing.yml").read_text()
        self.assertIn("name: Windows signing canary\n", canary)
        self.assertIn("on:\n  workflow_dispatch:\n", canary)
        self.assertIn("permissions: {}", canary)
        self.assertNotIn("secrets.", canary)
        self.assertNotIn("contents: write", canary)
        self.assertIn(CENTRAL_SIGNING_REF, canary)
        self.assertIn("id-token: write", canary)
        self.assertIn("cancel-in-progress: false", canary)
        for value in WINDOWS_IDENTITY:
            self.assertIn(f"'{value}'", canary)
        self.assertIn("github.ref == 'refs/heads/main'", canary)
        self.assertIn("path: build/windows-x64/text-to-svg.exe", canary)
        self.assertIn("windows_signing.py verify-artifact", canary)

    def test_publish_signs_windows_through_the_same_pinned_service(self):
        publish = (WORKFLOWS / "publish.yml").read_text()
        self.assertIn("windows_signing.py stage", publish)
        self.assertIn("--require-windows-signing", publish)
        self.assertIn("SIGNING_CALLER_COMMIT: ${{ github.sha }}", publish)
        self.assertIn('--commit "$SIGNING_CALLER_COMMIT"', publish)
        self.assertIn("unsigned-run-attempt: ${{ github.run_attempt }}", publish)
        self.assertIn('--run-attempt "$UNSIGNED_RUN_ATTEMPT"', publish)
        self.assertEqual(publish.count(CENTRAL_SIGNING_REF), 1)
        self.assertIn("id-token: write", publish)
        self.assertIn("sign-windows.yml@64b109de5473650452815bffe045dc2006abfaf4", publish)
        self.assertIn("needs: [version, native, stage-windows, sign-windows]", publish)
        self.assertIn("sign-windows.outputs.signed-artifact-id", publish)
        self.assertNotIn("secrets.", publish[publish.index("\n  sign-windows:"):publish.index("\n  build:")])


if __name__ == "__main__":
    unittest.main()
