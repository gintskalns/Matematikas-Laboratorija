"""Publisher workflow policy. Run with system Python and PyYAML on Ubuntu.

Keep the allowlist independent of the files under test. Review both sides of
policy changes before merging: a PR can edit its own checks.
"""
from pathlib import Path
import unittest

import yaml


class WorkflowLoader(yaml.BaseLoader):
    """Keep 'on' and all values as text. Reject ambiguous mappings and aliases."""

    def construct_mapping(self, node, deep=False):
        result = super().construct_mapping(node, deep)
        if len(result) != len(node.value):
            raise ValueError("Duplicate workflow key")
        return result

    def compose_node(self, parent, index):
        event = self.peek_event()
        if event.anchor or event.tag:
            raise ValueError("Unexpected YAML anchor, alias or explicit tag")
        return super().compose_node(parent, index)


READ = {"contents": "read"}
PUBLISHER = "publisher-checks.yml"
PUBLISH = "publish.yml"
PACKAGE = "${{ env.PACKAGE }}"
SELECTED = "steps.select.outputs.allowed == 'true'"
SOURCE = "${{ steps.select.outputs.sha }}"
CHECKOUT = "actions/checkout@11d5960a326750d5838078e36cf38b85af677262"
UPLOAD = "actions/upload-pages-artifact@7b1f4a764d45c48632c6b24a0339c27f5614fb0b"
DOWNLOAD = "actions/download-artifact@d3f86a106a0bac45b974a628896c90dbdf5c8093"
DEPLOY = "actions/deploy-pages@d6db90164ac5ed86f2b6aed7e0febac5b3c0c03e"
PR_CHECKOUT = "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1"

PR_JOB = {
    "name": "publisher-checks", "runs-on": "ubuntu-24.04", "timeout-minutes": "5",
    "steps": [
        {"name": "Check out the PR merge commit", "uses": PR_CHECKOUT,
         "with": {"persist-credentials": "false"}},
        {"name": "Verify the merge commit", "run": """git rev-parse HEAD
test "$(git rev-parse HEAD)" = "$GITHUB_SHA"
"""},
        {"name": "Check Python version and syntax", "run": """python3 --version
# Python 3.12+ makes unittest exit with code 5 on an empty suite.
python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))'
python3 -m py_compile release.py test_release.py
"""},
        {"name": "Run offline publisher tests", "run": "python3 -B -m unittest -v test_release"},
        {"name": "Check publisher workflow policy", "run": "/usr/bin/python3 -I -B test_workflows.py -v"},
        {"name": "Lint both workflows", "run": """cd "$RUNNER_TEMP"
curl -fsSL --max-time 45 -o lint.tgz https://github.com/rhysd/actionlint/releases/download/v1.7.12/actionlint_1.7.12_linux_amd64.tar.gz
echo "8aca8db96f1b94770f1b0d72b6dddcb1ebb8123cb3712530b08cc387b349a3d8  lint.tgz" | sha256sum --check --strict
tar -xzf lint.tgz actionlint
cd "$GITHUB_WORKSPACE"
"$RUNNER_TEMP/actionlint" .github/workflows/*.yml
"""},
    ],
}

BUILD_JOB = {
    "if": "github.ref == 'refs/heads/main' && github.run_attempt == '1'",
    "runs-on": "ubuntu-latest",
    "outputs": {
        "sha": SOURCE, "publisher_hash": "${{ steps.select.outputs.publisher_hash }}",
        "package_hash": "${{ steps.stage.outputs.package_hash }}",
        "artifact_id": "${{ steps.upload.outputs.artifact_id }}",
        "allowed": "${{ steps.stage.outputs.allowed }}",
    },
    "steps": [
        {"name": "Check out publisher", "uses": CHECKOUT,
         "with": {"ref": "${{ github.sha }}", "persist-credentials": "false"}},
        {"id": "select", "name": "Select a verified main commit", "run": "python3 release.py select"},
        {"name": "Check out only the selected source commit", "if": SELECTED, "uses": CHECKOUT,
         "with": {"repository": "gintskalns/parabolas-darbnica", "ref": SOURCE,
                  "path": "source", "persist-credentials": "false"}},
        {"name": "Check generated HTML and both content security policies", "if": SELECTED,
         "working-directory": "source",
         "run": "node tools/build_workshop.cjs --check\npython3 tools/check_csp.py\n"},
        {"id": "stage", "name": "Stage exact Git bytes and recheck main and CI", "if": SELECTED,
         "env": {"SOURCE_SHA": SOURCE}, "run": 'python3 release.py stage "$SOURCE_SHA"'},
        {"id": "upload", "if": "steps.stage.outputs.allowed == 'true'", "uses": UPLOAD,
         "with": {"name": PACKAGE, "path": "site"}},
    ],
}

DEPLOY_JOB = {
    "needs": "build", "runs-on": "ubuntu-latest",
    "if": ("needs.build.result == 'success' && needs.build.outputs.allowed == 'true' "
           "&& needs.build.outputs.artifact_id != ''"),
    "permissions": {"pages": "write", "id-token": "write"},
    "environment": {"name": "github-pages", "url": "${{ steps.publish.outputs.page_url }}"},
    "steps": [
        {"name": "Download this run's Pages artifact for inspection", "uses": DOWNLOAD,
         "with": {"artifact-ids": "${{ needs.build.outputs.artifact_id }}",
                  "merge-multiple": "true", "path": "download"}},
        {"id": "verify", "name": "Verify the archive and recheck main and CI before deployment",
         "env": {"SOURCE_SHA": "${{ needs.build.outputs.sha }}",
                 "PUBLISHER_HASH": "${{ needs.build.outputs.publisher_hash }}",
                 "PACKAGE_HASH": "${{ needs.build.outputs.package_hash }}"},
         "run": """curl -fsS --max-time 20 "https://raw.githubusercontent.com/$GITHUB_REPOSITORY/$GITHUB_SHA/release.py" -o release.py
echo "$PUBLISHER_HASH  release.py" | sha256sum --check --strict
python3 release.py deploy-check "$SOURCE_SHA" "$PACKAGE_HASH"
"""},
        {"id": "publish", "uses": DEPLOY, "if": "steps.verify.outputs.allowed == 'true'",
         "with": {"artifact_name": PACKAGE}},
    ],
}

POLICY = {
    PUBLISHER: {
        "name": "Publisher checks", "permissions": READ,
        "on": {"pull_request": {"branches": ["main"],
                                "types": ["opened", "synchronize", "reopened", "edited"]}},
        "jobs": {"publisher-checks": PR_JOB},
    },
    PUBLISH: {
        "name": "Publish Matemātikas laboratorija", "permissions": READ,
        "on": {"workflow_dispatch": "", "schedule": [{"cron": "7,22,37,52 * * * *"}]},
        "concurrency": {"group": "pages", "cancel-in-progress": "false"},
        "env": {"PACKAGE": "github-pages-${{ github.run_id }}-${{ github.run_attempt }}"},
        "jobs": {"build": BUILD_JOB, "deploy": DEPLOY_JOB},
    },
}


def check(actual, expected=POLICY, path="workflows"):
    """Fail closed on additions too. Report the path without echoing PR values."""
    if type(actual) is not type(expected):
        raise ValueError(f"{path}: wrong type")
    if isinstance(expected, dict):
        if actual.keys() != expected.keys():
            raise ValueError(f"{path}: missing or unexpected keys")
        for key in expected:
            check(actual[key], expected[key], f"{path}.{key}")
    elif isinstance(expected, list):
        if len(actual) != len(expected):
            raise ValueError(f"{path}: wrong item count")
        for i, item in enumerate(expected):
            check(actual[i], item, f"{path}[{i}]")
    elif actual != expected:
        raise ValueError(f"{path}: value differs from reviewed policy")


def workflows():
    github = Path(__file__).parent / ".github"
    folder = github / "workflows"
    actions = github / "actions"
    if github.is_symlink() or folder.is_symlink() or actions.exists() or actions.is_symlink():
        raise ValueError("Unexpected local actions or linked workflow directory")
    result = {}
    for file in folder.iterdir():
        if file.is_symlink() or not file.is_file() or file.name not in POLICY:
            raise ValueError("Unexpected workflow file")
        result[file.name] = yaml.load(file.read_text(encoding="utf-8"), Loader=WorkflowLoader)
    return result


class WorkflowTests(unittest.TestCase):
    def test_reviewed_workflows(self):
        check(workflows())

    def test_ambiguous_yaml(self):
        for text in ("on: push\non: pull_request", "a: &x [1]\nb: *x", "a: !!str 1"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                yaml.load(text, Loader=WorkflowLoader)

    def test_reject_policy_changes(self):
        for name, mutate in (
            ("new workflow", lambda w: w.update(extra={})),
            ("PR publishing rights", lambda w: w[PUBLISHER]["permissions"].update(pages="write")),
            ("privileged trigger", lambda w: w[PUBLISHER]["on"].update(pull_request_target={})),
            ("PR release", lambda w: w[PUBLISH]["on"].update(pull_request={})),
            ("build write", lambda w: w[PUBLISH]["jobs"]["build"].update(permissions="write-all")),
            ("different environment", lambda w: w[PUBLISH]["jobs"]["deploy"]["environment"].update(name="other")),
            ("ignored failure", lambda w: w[PUBLISHER]["jobs"]["publisher-checks"].update({"continue-on-error": "true"})),
            ("mutable action", lambda w: w[PUBLISH]["jobs"]["build"]["steps"][0].update(uses="actions/checkout@v4")),
            ("skip CSP", lambda w: w[PUBLISH]["jobs"]["build"]["steps"][3].update(run="node tools/build_workshop.cjs --check")),
            ("skip archive check", lambda w: w[PUBLISH]["jobs"]["deploy"]["steps"].pop(1)),
            ("unconditional deploy", lambda w: w[PUBLISH]["jobs"]["deploy"]["steps"][-1].pop("if")),
        ):
            with self.subTest(change=name):
                actual = workflows()
                mutate(actual)
                with self.assertRaises(ValueError):
                    check(actual)


if __name__ == "__main__":
    unittest.main()
