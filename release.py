"""Release only the current, fully checked public workshop commit."""
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
from collections import Counter
from pathlib import Path
from urllib.request import Request, urlopen

SOURCE = "gintskalns/parabolas-darbnica"
API = f"https://api.github.com/repos/{SOURCE}"
MARKER = "https://gintskalns.github.io/Matematikas-Laboratorija/revision.txt"
HTML = ("index.html", "matricu-darbnica/index.html")
FILES = (*HTML, "revision.txt")

# Contract with Practice checks. Review deliberately when required steps change.
COMMON = [
    "Run actions/checkout@v4",
    "Run actions/setup-node@v4",
    "Cache the Chromium headless shell",
    "Install Playwright and Chromium"
]
REQUIRED = {
    "bread": COMMON + ["Run every bread check"],
    "practice": COMMON + [
        "Check that index.html matches its sources",
        "Check CSP for both workshops",
        "Run node --test",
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
    ],
}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def sha(value):
    require(isinstance(value, str) and re.fullmatch("[0-9a-f]{40}", value)
            and value != "0" * 40, "Invalid commit SHA")
    return value


def read(url):
    # The source and marker are public. Never forward a publisher credential.
    request = Request(url, headers={"Cache-Control": "no-cache", "User-Agent": "workshop-pages"})
    with urlopen(request, timeout=15) as response:
        require(response.status == 200 and response.url == url, "Unexpected HTTP response")
        return response.read()


def tip():
    ref = json.loads(read(API + "/git/ref/heads/main"))
    require(ref["ref"] == "refs/heads/main" and ref["object"]["type"] == "commit",
            "Unexpected main reference")
    return sha(ref["object"]["sha"])


def listing(path, key):
    # Refuse truncation rather than selecting a possibly obsolete success.
    data = json.loads(read(API + path))
    rows = data[key]
    require(isinstance(rows, list) and type(data["total_count"]) is int
            and len(rows) == data["total_count"], "Incomplete " + key)
    return rows


def latest(commit):
    runs = listing("/actions/workflows/practice.yml/runs?event=push&branch=main"
                   f"&head_sha={commit}&per_page=100", "workflow_runs")
    matches = []
    for run in runs:
        require(run["repository"]["full_name"] == SOURCE, "Unexpected repository")
        if (run["path"], run["event"], run["head_branch"], sha(run["head_sha"])) != (
                ".github/workflows/practice.yml", "push", "main", commit):
            continue
        require(run["head_repository"]["full_name"] == SOURCE, "Unexpected head repository")
        require(all(type(run[k]) is int and run[k] > 0
                    for k in ("id", "run_number", "run_attempt")), "Invalid run identity")
        matches.append(run)
    for key in ("run_number", "id"):
        require(len({r[key] for r in matches}) == len(matches), "Duplicate run")
    return max(matches, key=lambda r: r["run_number"], default=None)


def success(item):
    status, result = item["status"], item["conclusion"]
    if status == "completed":
        require(isinstance(result, str) and result, "Missing conclusion")
        return result == "success"
    require(status in ("waiting", "pending", "queued", "requested", "in_progress")
            and result is None, "Inconsistent status")
    return False


def decision(commit):
    """Return a reason to skip, or None only after positive evidence."""
    published = sha(read(MARKER).decode("ascii").removesuffix("\n"))
    if published == commit:
        return "Already published"
    run = latest(commit)
    if run is None:
        return "No matching push to main"
    if not success(run):
        return "CI is " + (run["conclusion"] or run["status"])

    identity = run["id"], run["run_attempt"]
    jobs = listing(f"/actions/runs/{identity[0]}/attempts/{identity[1]}/jobs?per_page=100", "jobs")
    for name, expected in REQUIRED.items():
        found = [job for job in jobs if job["name"] == name]
        if not found:
            return f"Missing job {name}"
        require(len(found) == 1, "Ambiguous job " + name)
        job = found[0]
        require((job["run_id"], job["run_attempt"]) == identity
                and job["head_sha"] == commit and job["head_branch"] == "main",
                "Job does not belong to selected attempt")
        if not success(job):
            return f"Job {name} did not succeed"
        steps = job["steps"]
        require(isinstance(steps, list) and steps, "Missing steps for " + name)
        if not all(success(step) for step in steps):
            return f"Unsuccessful or skipped step in {name}"
        if Counter(expected) - Counter(step["name"] for step in steps):
            return f"Missing required step in {name}"

    # A new attempt can start while the job list is being read.
    current = latest(commit)
    require(current, "Run disappeared during verification")
    if (current["id"], current["run_attempt"]) != identity or not success(current):
        return "CI changed during verification"
    if tip() != commit:
        return "Source main moved"
    return None


def digest(files):
    require(set(files) == set(FILES), "Unexpected package contents")
    return hashlib.sha256(b"".join(hashlib.sha256(files[p]).digest() for p in FILES)).hexdigest()


def stage(commit, source=Path("source"), site=Path("site")):
    def git(*args):
        return subprocess.check_output(["git", "-C", source, *args])

    require(git("rev-parse", "HEAD").decode().strip() == commit, "Wrong checkout")
    site.mkdir()  # Fail on a pre-existing directory, even if it looks empty.
    (site / "matricu-darbnica").mkdir()
    files = {"revision.txt": (commit + "\n").encode()}
    for name in HTML:
        src = source / name
        require(not src.is_symlink() and not src.parent.is_symlink() and src.is_file(),
                "Expected a regular HTML file")
        data = src.read_bytes()
        require(data == git("cat-file", "blob", f"{commit}:{name}"), "HTML differs from Git")
        files[name] = data
    for name, data in files.items():
        (site / name).write_bytes(data)
    return digest(files)


def verify_site(expected, site=Path("site")):
    paths = {p.relative_to(site).as_posix(): p for p in site.rglob("*")}
    require(set(paths) == {*FILES, "matricu-darbnica"} and not site.is_symlink()
            and not any(p.is_symlink() for p in paths.values()), "Unsafe site tree")
    require(digest({p: paths[p].read_bytes() for p in FILES}) == expected, "Site changed")


def verify_archive(expected):
    # Inspect the exact Pages artifact without extracting paths or following links.
    files = {}
    with tarfile.open("download/artifact.tar", "r:") as archive:
        for member in archive:
            name = member.name.removeprefix("./")
            if member.isdir() and name in (".", "matricu-darbnica"):
                continue
            require(member.isfile() and name in FILES and name not in files,
                    "Unexpected Pages archive entry")
            files[name] = archive.extractfile(member).read()
    require(digest(files) == expected, "Pages package changed")


def output(name, value):
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as handle:
        print(f"{name}={value}", file=handle)


def main(action, *args):
    if action == "select":
        commit = tip()
        output("publisher_hash", hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    elif action == "stage":
        commit = sha(args[0])
        expected = stage(commit)
        output("package_hash", expected)
    elif action == "deploy-check":
        commit = sha(args[0])
        verify_archive(args[1])
    else:
        raise ValueError("Unknown action")

    reason = decision(commit)
    if action == "stage" and not reason:
        verify_site(expected)
    print(f"{commit} - " + ("Skip: " + reason if reason else "Verified"))
    output("sha", commit)
    output("allowed", "false" if reason else "true")


if __name__ == "__main__":
    main(*sys.argv[1:])
