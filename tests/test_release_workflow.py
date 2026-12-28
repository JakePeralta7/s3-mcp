"""Static integrity tests for .github/workflows/release.yml.

PyYAML is not a direct dependency of this repo (checked pyproject.toml;
it is only present transitively), so these tests assert on the workflow
text directly rather than parsing YAML. Keep them dependency-free.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RELEASE = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")

EXPECTED_PINS = {
    "actions/checkout": "3d3c42e5aac5ba805825da76410c181273ba90b1",
    "astral-sh/setup-uv": "37802adc94f370d6bfd71619e3f0bf239e1f3b78",
    "docker/setup-buildx-action": "f87e5991a6d7451dcb8d9637bfbc97413f497069",
    "docker/login-action": "8aa5831fb8d48d8f76594c7ddde61ae58019f550",
    "docker/build-push-action": "c3c9e263c25d99ce0380d002d59b67737d91b0dc",
}
_USES = re.compile(r"uses:\s+(\S+)")
_SHA_PIN = re.compile(r"^[0-9a-f]{40}$")


def _job_block(job: str) -> str:
    """Return the lines of one job under jobs: (2-space indent)."""
    lines = RELEASE.splitlines()
    start = next(i for i, line in enumerate(lines) if line == f"  {job}:")
    end = len(lines)
    for i in range(start + 1, len(lines)):
        if re.match(r"^  [A-Za-z][\w-]*:\s*$", lines[i]):
            end = i
            break
    return "\n".join(lines[start:end])


def _job_permissions(job: str) -> dict[str, str]:
    block = _job_block(job)
    match = re.search(r"^    permissions:\n((?:^      [\w-]+: [\w]+\n?)+)", block, re.MULTILINE)
    assert match is not None, f"{job} job has no permissions block"
    permissions: dict[str, str] = {}
    for line in match.group(1).splitlines():
        key, _, value = line.strip().partition(": ")
        permissions[key] = value.strip()
    return permissions


def _gate_block() -> str:
    """Return the text between the login step and the build-push step."""
    login_at = RELEASE.index("docker/login-action@")
    build_at = RELEASE.index("docker/build-push-action@")
    return RELEASE[login_at:build_at]


def _gate_script() -> str:
    """Extract the immutable-tag gate run: block, placeholders substituted."""
    lines = RELEASE.splitlines()
    start = next(i for i, line in enumerate(lines) if "imagetools inspect" in line)
    run_at = next(i for i in range(start, -1, -1) if lines[i].strip() == "run: |")
    script_lines: list[str] = []
    for line in lines[run_at + 1 :]:
        if line.startswith("          "):
            script_lines.append(line[10:])
        else:
            break
    script = "\n".join(script_lines)
    script = script.replace("${{ env.REGISTRY }}", "ghcr.io")
    script = script.replace("${{ steps.meta.outputs.image }}", "example/image")
    script = script.replace("${{ steps.meta.outputs.version }}", "9.9.9")
    return script


def test_action_pins_match_the_template() -> None:
    refs = _USES.findall(RELEASE)
    assert {ref.partition("@")[0] for ref in refs} == set(EXPECTED_PINS)
    # Per-occurrence: every uses: line (checkout appears in both jobs)
    # must carry the template SHA for that action, not just one of them.
    for ref in refs:
        action, _, pin = ref.partition("@")
        assert pin == EXPECTED_PINS[action], f"{action} pin drifted from template: {ref}"


def test_no_workflow_level_permissions() -> None:
    head = RELEASE.split("jobs:", 1)[0]
    assert not re.search(r"^permissions:", head, re.MULTILINE)


def test_no_contents_write_anywhere() -> None:
    assert not re.search(r"contents:\s*write", RELEASE)


def test_job_permissions_are_least_privilege() -> None:
    assert _job_permissions("test") == {"contents": "read"}
    assert _job_permissions("docker") == {
        "contents": "read",
        "packages": "write",
        "id-token": "write",
    }


def test_publish_is_not_cancellable_and_jobs_time_out() -> None:
    assert re.search(r"^  cancel-in-progress:\s*false\s*$", RELEASE, re.MULTILINE)
    assert "timeout-minutes: 15" in _job_block("test")
    assert "timeout-minutes: 20" in _job_block("docker")


def test_sbom_and_provenance_scoped_to_build_push_with_block() -> None:
    build_at = RELEASE.index("docker/build-push-action@")
    with_block = RELEASE[build_at:]
    assert re.search(r"^\s+sbom:\s*true\s*$", with_block, re.MULTILINE)
    assert re.search(r"^\s+provenance:\s*true\s*$", with_block, re.MULTILINE)
    # Exactly one occurrence each: they belong to build-push, nowhere else.
    assert len(re.findall(r"^\s+sbom:\s*true\s*$", RELEASE, re.MULTILINE)) == 1
    assert len(re.findall(r"^\s+provenance:\s*true\s*$", RELEASE, re.MULTILINE)) == 1


def test_immutable_version_tag_gate_between_login_and_build() -> None:
    login_at = RELEASE.index("docker/login-action@")
    gate_at = RELEASE.index("docker buildx imagetools inspect")
    build_at = RELEASE.index("docker/build-push-action@")
    assert login_at < gate_at < build_at
    gate = RELEASE[login_at:build_at]
    assert "${{ steps.meta.outputs.version }}" in gate
    assert "${{ steps.meta.outputs.image }}" in gate
    assert "id: tag_gate" in gate
    assert 'echo "publish=false" >> "$GITHUB_OUTPUT"' in gate
    assert 'echo "publish=true" >> "$GITHUB_OUTPUT"' in gate
    assert "::error::" in gate
    assert "exit 1" in gate
    # The floating :latest tag is retained by design.
    assert ":latest" in RELEASE


def test_build_push_is_gated_on_tag_gate_output() -> None:
    build_at = RELEASE.index("docker/build-push-action@")
    build_step = RELEASE[build_at : RELEASE.index("with:", build_at)]
    assert "if: steps.tag_gate.outputs.publish == 'true'" in build_step


def test_immutable_version_tag_gate_fails_closed() -> None:
    gate = _gate_block()
    # stderr is captured to a file, never discarded to /dev/null.
    assert "mktemp" in gate
    assert '2>"$err_file"' in gate
    assert ">/dev/null 2>&1" not in gate
    inspect_at = gate.index("docker buildx imagetools inspect")
    elif_at = gate.index("elif grep")
    else_at = gate.index("else")
    already_at = gate.index("already exists")
    assert inspect_at < already_at < elif_at
    # Success => tag exists: graceful skip (publish=false), no error/exit 1,
    # and the branch cannot fall through into the not-found branch.
    success_branch = gate[inspect_at:elif_at]
    assert 'echo "publish=false" >> "$GITHUB_OUTPUT"' in success_branch
    assert "skipping image publish" in success_branch
    assert "exit 1" not in success_branch
    assert "::error::" not in success_branch
    # Only recognised not-found evidence proceeds and sets publish=true.
    assert re.search(r"grep -Eiq 'not found\|manifest unknown\|404'", gate)
    assert elif_at < else_at
    elif_branch = gate[elif_at:else_at]
    assert 'echo "publish=true" >> "$GITHUB_OUTPUT"' in elif_branch
    else_branch = gate[else_at:]
    assert "could not verify tag absence" in else_branch
    assert 'cat "$err_file"' in else_branch
    assert "::error::" in else_branch
    assert "exit 1" in else_branch


_STUB_DOCKER = """#!/bin/sh
# Stub of docker buildx imagetools inspect <image> driven by $STUB_MODE.
case "$STUB_MODE" in
  exists)
    echo "Name: ghcr.io/example/image:9.9.9"
    echo "Digest: sha256:deadbeef"
    exit 0
    ;;
  notfound)
    echo "ERROR: ghcr.io/example/image:9.9.9: not found" >&2
    exit 1
    ;;
  manifest)
    echo "ERROR: unknown: manifest unknown" >&2
    exit 1
    ;;
  http404)
    echo "unexpected status from registry: 404 Not Found" >&2
    exit 1
    ;;
  *)
    echo "denied: requested access to the resource is denied (unauthorized)" >&2
    exit 1
    ;;
esac
"""


def _run_gate(tmp_path: Path, mode: str) -> tuple[subprocess.CompletedProcess[str], str]:
    stub_dir = tmp_path / "stubbin"
    stub_dir.mkdir(exist_ok=True)
    stub = stub_dir / "docker"
    stub.write_text(_STUB_DOCKER, encoding="utf-8")
    stub.chmod(0o755)
    script_path = tmp_path / "gate.sh"
    script_path.write_text(_gate_script(), encoding="utf-8")
    github_output = tmp_path / "github_output"
    github_output.write_text("", encoding="utf-8")
    env = {
        **os.environ,
        "STUB_MODE": mode,
        "GITHUB_OUTPUT": str(github_output),
        "PATH": f"{stub_dir}{os.pathsep}{os.environ.get('PATH', '')}",
    }
    bash = shutil.which("bash")
    assert bash is not None
    result = subprocess.run(
        [bash, str(script_path)],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
        check=False,
    )
    return result, github_output.read_text(encoding="utf-8")


@pytest.mark.skipif(
    os.name != "posix" or shutil.which("bash") is None,
    reason="gate exercise needs bash on a POSIX host (runs in ubuntu CI)",
)
@pytest.mark.parametrize("mode", ["notfound", "manifest", "http404"])
def test_gate_proceeds_only_on_recognised_not_found(tmp_path: Path, mode: str) -> None:
    result, output = _run_gate(tmp_path, mode)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "not found; proceeding" in result.stdout
    assert output.splitlines() == ["publish=true"]


@pytest.mark.skipif(
    os.name != "posix" or shutil.which("bash") is None,
    reason="gate exercise needs bash on a POSIX host (runs in ubuntu CI)",
)
def test_gate_skips_publish_when_tag_exists(tmp_path: Path) -> None:
    result, output = _run_gate(tmp_path, "exists")
    assert result.returncode == 0
    assert "::error::" not in result.stdout
    assert "already exists" in result.stdout
    assert "skipping image publish" in result.stdout
    assert output.splitlines() == ["publish=false"]


@pytest.mark.skipif(
    os.name != "posix" or shutil.which("bash") is None,
    reason="gate exercise needs bash on a POSIX host (runs in ubuntu CI)",
)
def test_gate_fails_closed_on_unrecognised_error(tmp_path: Path) -> None:
    result, output = _run_gate(tmp_path, "unauthorized")
    assert result.returncode == 1
    assert "could not verify tag absence" in result.stdout
    assert "unauthorized" in result.stdout
    assert output == ""
