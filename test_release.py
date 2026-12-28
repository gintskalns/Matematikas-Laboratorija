"""Offline release checks. No request or Pages operation is made."""
import io
import json
import tarfile
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError

import release

S, OTHER = "a" * 40, "b" * 40
OK = dict(status="completed", conclusion="success")

# Required steps observed in parabolas-darbnica Practice checks #340.
# Keep this fixture independent of the publisher. Review changes against source CI.
SOURCE_STEPS = {
    "practice": (
        "Run actions/checkout@v4",
        "Run actions/setup-node@v4",
        "Check that index.html matches its sources",
        "Check CSP for both workshops",
        "Run node --test",
        "Cache the Chromium headless shell",
        "Install Playwright and Chromium",
        "Check lesson storage, step grading and privacy in Chromium",
        "Check adaptive practice in Chromium",
        "Check graph labels in Chromium",
        "Save workshop screenshots",
        "Check cart square-root explanations in Chromium",
        "Check mobile coefficient controls with the graph",
        "Check the hyperbola determinant lesson",
        "Check hyperbola and line intersections in both modes",
        "Check shifted hyperbola practice in Chromium",
        "Check both hyperbola sketch layouts in Chromium",
        "Check student-entered equations in Chromium",
        "Check rational-function life examples in Chromium",
        "Run actions/upload-artifact@v4",
        "Run actions/upload-artifact@v4",
        "Run actions/upload-artifact@v4",
        "Measure graph units in Chromium",
        "Check worked examples and hyperbola quadrant practice in Chromium",
    ),
    "bread": (
        "Run actions/checkout@v4",
        "Run actions/setup-node@v4",
        "Cache the Chromium headless shell",
        "Install Playwright and Chromium",
        "Run every bread check",
    ),
}


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.ref = {"ref": "refs/heads/main", "object": {"type": "commit", "sha": S}}
        self.marker = (OTHER + "\n").encode()
        repo = {"full_name": "gintskalns/parabolas-darbnica"}
        self.run = dict(id=45, run_number=13, run_attempt=2, head_sha=S, event="push",
                        head_branch="main", path=".github/workflows/practice.yml",
                        repository=repo, head_repository=repo, **OK)
        self.runs = [self.run]
        self.jobs = [
            dict(name=name, run_id=45, run_attempt=2, head_sha=S, head_branch="main",
                 steps=[dict(name=step, **OK) for step in steps], **OK)
            for name, steps in SOURCE_STEPS.items()
        ]
        self.enterContext(patch.object(release, "read", side_effect=self.read))

    def read(self, url):
        if url == release.MARKER:
            return self.marker
        path = url.removeprefix("https://api.github.com/repos/gintskalns/parabolas-darbnica")
        if path == "/git/ref/heads/main":
            return json.dumps(self.ref)
        if path == "/actions/workflows/practice.yml/runs?event=push&branch=main&head_sha=" + S + "&per_page=100":
            return json.dumps(dict(total_count=len(self.runs), workflow_runs=self.runs))
        if path == "/actions/runs/45/attempts/2/jobs?per_page=100":
            return json.dumps(dict(total_count=len(self.jobs), jobs=self.jobs))
        self.fail("Unexpected endpoint " + url)

    def test_only_exact_push_qualifies(self):
        self.assertEqual(release.tip(), S)
        self.assertIsNone(release.decision(S))
        for change in (dict(event="pull_request"), dict(head_branch="dev"),
                       dict(head_sha=OTHER), dict(path=".github/workflows/other.yml")):
            with self.subTest(change=change):
                self.runs = [dict(self.run, **change)]
                self.assertIn("No matching", release.decision(S))
        self.runs = []
        self.assertIn("No matching", release.decision(S))

    def test_latest_run_and_current_attempt_only(self):
        older = dict(self.run, id=44, run_number=12, run_attempt=1)
        self.runs = [older, self.run]
        for status, result in [("completed", "failure"), ("completed", "cancelled"),
                               ("in_progress", None), ("queued", None)]:
            self.run.update(status=status, conclusion=result)
            self.assertIn("CI is", release.decision(S))
        self.run.update(OK)
        self.jobs[0]["run_attempt"] = 1
        with self.assertRaises(ValueError):
            release.decision(S)

    def test_required_jobs_and_steps(self):
        for job in self.jobs:
            for reason in ("failure", "skipped"):
                with patch.dict(job, conclusion=reason):
                    self.assertIn("did not succeed", release.decision(S))
                with patch.dict(job["steps"][-1], conclusion=reason):
                    self.assertIn("step", release.decision(S))
            with patch.dict(job, steps=job["steps"][:-1]):
                self.assertIn("Missing required", release.decision(S))
        self.jobs.pop()
        self.assertIn("Missing job bread", release.decision(S))

    def test_each_source_job_is_required(self):
        for job in self.jobs:
            name = job["name"]
            with self.subTest(missing=name):
                with patch.object(self, "jobs", [other for other in self.jobs if other is not job]):
                    self.assertEqual(release.decision(S), f"Missing job {name}")

    def test_each_source_step_is_required(self):
        # Remove one occurrence at a time, including CSP and repeated uploads.
        for job in self.jobs:
            name, steps = job["name"], job["steps"]
            for i, step in enumerate(steps):
                with self.subTest(job=name, step=step["name"], index=i):
                    with patch.dict(job, steps=steps[:i] + steps[i + 1:]):
                        self.assertEqual(release.decision(S), f"Missing required step in {name}")

    def test_partial_or_inconsistent_api(self):
        for broken in ({"total_count": 1, "jobs": []}, {}, {"jobs": self.jobs}):
            with self.assertRaises((ValueError, KeyError)):
                with patch.object(release, "read", return_value=json.dumps(broken)):
                    release.listing("/example", "jobs")
        with patch.dict(self.run, status="queued"):
            with self.assertRaises(ValueError):
                release.decision(S)
        del self.jobs[0]["run_id"]
        with self.assertRaises(KeyError):
            release.decision(S)

    def test_http_and_marker_errors_are_not_permission(self):
        for code in (403, 429):
            with patch.object(release, "read", side_effect=HTTPError("", code, "", {}, None)):
                with self.assertRaises(HTTPError):
                    release.decision(S)
        for marker in (b"", b"bad", b"0" * 40, (S + "\n" + OTHER).encode()):
            self.marker = marker
            with self.assertRaises(ValueError):
                release.decision(S)
        self.marker = S.encode()
        self.assertIn("Already published", release.decision(S))
        self.ref["object"]["sha"] = None
        with self.assertRaises(ValueError):
            release.tip()

    def test_new_attempt_while_jobs_are_read(self):
        later = dict(self.run, run_attempt=3, conclusion="failure")
        with patch.object(release, "latest", side_effect=[self.run, later]):
            self.assertIn("changed", release.decision(S))

    def test_fake_deployer(self):
        for change in ("none", "before upload", "before deploy", "lost CI"):
            with self.subTest(change=change):
                self.check_scenario(change)

    def check_scenario(self, change):
        deploy = Mock()
        self.ref["object"]["sha"] = S
        self.run.update(OK)
        for phase in ("select", "before upload", "before deploy"):
            if phase == change:
                self.ref["object"]["sha"] = OTHER
            if phase == "before deploy" and change == "lost CI":
                self.run["conclusion"] = "failure"
            if release.decision(S):
                break
        else:
            deploy(S)
        if change == "none":
            deploy.assert_called_once_with(S)
        else:
            deploy.assert_not_called()


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(tempfile.TemporaryDirectory())))
        self.files = {release.HTML[0]: b"first", release.HTML[1]: b"second"}
        for name, data in self.files.items():
            path = Path("source", name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        self.enterContext(patch("subprocess.check_output", side_effect=self.git))

    def git(self, command):
        if command[3:] == ["rev-parse", "HEAD"]:
            return S.encode()
        self.assertEqual(command[3:5], ["cat-file", "blob"])
        self.assertTrue(command[5].startswith(S + ":"))
        return self.files[command[5].split(":")[1]]

    def test_exact_package_and_modified_html(self):
        digest = release.stage(S)
        release.verify_site(digest)
        self.assertEqual(Path("site/revision.txt").read_bytes(), (S + "\n").encode())
        Path("site/index.html").write_bytes(b"modified")
        with self.assertRaises(ValueError):
            release.verify_site(digest)
        Path("site/unexpected").touch()
        with self.assertRaisesRegex(ValueError, "Unsafe"):
            release.verify_site(digest)

    def test_checkout_and_git_bytes_must_match(self):
        with self.assertRaisesRegex(ValueError, "checkout"):
            release.stage(OTHER)
        Path("source/index.html").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Git"):
            release.stage(S)

    def test_downloaded_tar_is_the_checked_package(self):
        digest = release.stage(S)
        Path("download").mkdir()
        for case in ("valid", "extra", "link", "changed"):
            with tarfile.open("download/artifact.tar", "w") as archive:
                archive.add("site", arcname=".")
                if case in ("extra", "link"):
                    info = tarfile.TarInfo("unexpected")
                    if case == "link":
                        info.type = tarfile.SYMTYPE
                        info.linkname = "index.html"
                    archive.addfile(info, io.BytesIO())
            if case == "valid":
                release.verify_archive(digest)
            else:
                with self.assertRaises(ValueError):
                    release.verify_archive("invalid" if case == "changed" else digest)


if __name__ == "__main__":
    unittest.main()
