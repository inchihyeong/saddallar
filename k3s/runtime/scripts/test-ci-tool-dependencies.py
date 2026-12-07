#!/usr/bin/env python3
"""Every CI job's tools are provided by its image or its before_script.

Regression: after Phase 7, backend-deploy called verify-app-rollout.sh
(python3) while .runtime-bash-deploy installed only bash and git on the
BusyBox image; the job failed with "python3 is required" (before any apply).

    test-ci-tool-dependencies.py           offline contract (ci-policy-check)
    test-ci-tool-dependencies.py --probe   also re-probe IMAGE_TOOLS with docker
"""

import copy
import re
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ci_tool_deps as deps  # noqa: E402
from ci_pipeline_sim import jobs, load_config  # noqa: E402

CONFIG = load_config()
JOBS = jobs(CONFIG)
RUNTIME_DEPLOYS = ("backend-deploy", "backend-config-deploy", "agent-deploy", "mcp-deploy")


class JobToolContractTest(unittest.TestCase):
    def test_every_in_scope_job_has_its_tools(self):
        checked = 0
        for name, job in sorted(JOBS.items()):
            if not deps.in_scope(job):
                continue
            checked += 1
            self.assertEqual(set(), deps.missing_tools(job), f"{name}: tools used but not installed")
        self.assertGreaterEqual(checked, 20)

    def test_other_images_do_not_run_repository_scripts(self):
        # buildkit, JDK and python-slim jobs run their own toolchains only;
        # a repository script there needs an IMAGE_TOOLS inventory first.
        for name, job in JOBS.items():
            if not deps.in_scope(job):
                self.assertFalse(deps.mentions_repo_scripts(job), f"{name} ({deps.image_name(job)})")

    def test_regression_runtime_deploy_without_python3(self):
        # The 7d01f90c failure, as configured then: bash and git only.
        for name in RUNTIME_DEPLOYS:
            job = copy.deepcopy(JOBS[name])
            job["before_script"] = [
                line.replace("apk add --no-cache bash git python3", "apk add --no-cache bash git")
                for line in job["before_script"]
            ]
            self.assertIn("python3", deps.missing_tools(job), name)

    def test_removing_an_install_is_detected(self):
        for name, package, tool in (("cnpg-deploy", "py3-yaml", "pymod:yaml"), ("db-change-guard", "git", "git"),
                                    ("ci-policy-check", "python3", "python3"), ("kafka-validate", "py3-yaml", "pymod:yaml")):
            job = copy.deepcopy(JOBS[name])
            job["before_script"] = [line.replace(f" {package}", "") if "apk add" in line else line
                                    for line in job["before_script"]]
            self.assertIn(tool, deps.missing_tools(job), name)

    def test_known_needs_are_found(self):
        # Canaries against a scanner that silently finds nothing.
        expected = {
            "backend-deploy": {"bash", "git", "python3", "kubectl", "kustomize", "awk", "sed", "mktemp"},
            "agent-deploy": {"bash", "git", "python3", "kubectl", "kustomize"},
            "cnpg-deploy": {"bash", "git", "python3", "pymod:yaml", "kubectl", "sleep"},
            "database-migrate": {"bash", "git", "python3", "pymod:yaml", "kubectl"},
            "db-schema-check": {"python3", "pymod:yaml", "kubectl"},
            "cnpg-switchover": {"wget", "sha256sum", "tar", "install", "python3", "kubectl"},
            "ci-policy-check": {"python3", "pymod:yaml", "git", "bash", "awk"},
            "kafka-deploy": {"bash", "git", "kubectl"},
            "runtime-validate": {"bash", "python3"},
        }
        for name, tools in expected.items():
            needs = deps.job_needs(JOBS[name])
            self.assertTrue(tools <= needs, f"{name}: {sorted(tools - needs)} not found")

    def test_runtime_image_really_lacks_what_before_script_installs(self):
        image = next(tools for ref, tools in deps.IMAGE_TOOLS.items() if ref.startswith("line/kubectl-kustomize:"))
        self.assertFalse({"bash", "git", "python3", "curl", "jq"} & image)


class ImagePinTest(unittest.TestCase):
    """Every job and service image is pinned by digest (tags move)."""

    def refs(self):
        for name, job in JOBS.items():
            yield name, deps.image_name(job)
            for service in job.get("services") or []:
                yield name, service["name"] if isinstance(service, dict) else service

    def test_all_images_are_digest_pinned(self):
        for name, ref in self.refs():
            self.assertRegex(ref or "", r"@sha256:[0-9a-f]{64}$", f"{name}: image {ref!r} is not pinned by digest")

    def test_inventory_has_no_stale_images(self):
        used = {ref for _, ref in self.refs()}
        self.assertEqual(set(), set(deps.IMAGE_TOOLS) - used)


DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")


def dockerfile_problems(text):
    """Unpinned external images and duplicate stage names in a Dockerfile."""
    problems, stages = [], set()
    lines = text.splitlines()
    for number, line in enumerate(lines, start=1):
        syntax = re.match(r"^#\s*syntax\s*=\s*(\S+)", line)
        if syntax and not DIGEST.search(syntax.group(1)):
            problems.append(f"line {number}: syntax {syntax.group(1)} is not pinned")
        match = re.match(r"^\s*FROM\s+(?:--platform=\S+\s+)?(\S+)(?:\s+AS\s+(\S+))?\s*$", line, re.I)
        if match:
            ref, alias = match.group(1), (match.group(2) or "").lower()
            if ref.lower() not in stages and ref != "scratch" and not DIGEST.search(ref):
                problems.append(f"line {number}: FROM {ref} is not pinned")
            if alias:
                if alias in stages:
                    problems.append(f"line {number}: duplicate stage name {alias}")
                stages.add(alias)
        for ref in re.findall(r"--from=(\S+)", line) if re.match(r"^\s*(COPY|RUN)\b", line, re.I) else []:
            ref = ref.split(",")[0]
            if ref.lower() not in stages and not ref.isdigit() and not DIGEST.search(ref):
                problems.append(f"line {number}: --from={ref} is not pinned")
    return problems


class DockerfilePinTest(unittest.TestCase):
    """Test = deploy: every base image a Dockerfile builds on is pinned by digest."""

    def dockerfiles(self):
        out = subprocess.run(["git", "-c", "safe.directory=*", "ls-files", "-co", "--exclude-standard"],
                             cwd=deps.ROOT, check=True, capture_output=True, text=True).stdout.split()
        return [deps.ROOT / f for f in out if re.search(r"(^|/)(Docker|Container)file[^/]*$", f)]

    def test_all_dockerfiles_pin_their_bases(self):
        files = self.dockerfiles()
        self.assertGreaterEqual(len(files), 4, files)
        for path in files:
            self.assertEqual([], dockerfile_problems(path.read_text(encoding="utf-8")), path)

    def test_every_built_dockerfile_is_checked(self):
        checked = {str(p.relative_to(deps.ROOT)) for p in self.dockerfiles()}
        for name, job in JOBS.items():
            for line in job.get("script") or []:
                match = re.search(r"--local dockerfile=(\S+)", line)
                if match:
                    self.assertIn(f"{match.group(1)}/Dockerfile", checked, name)

    def test_checker_rejects_unpinned_and_duplicate(self):
        pinned = "python:3.14-slim@sha256:" + "a" * 64
        bad = textwrap.dedent(f"""\
            # syntax=docker/dockerfile:1.7
            FROM python:3.14-slim AS builder
            COPY --from=ghcr.io/astral-sh/uv:0.12.19 /uv /uv
            FROM {pinned} AS builder
            FROM builder
            COPY --from=builder /a /a
            """)
        problems = dockerfile_problems(bad)
        self.assertEqual(4, len(problems), problems)  # syntax, FROM, --from, duplicate stage
        self.assertEqual([], dockerfile_problems(f"FROM {pinned} AS b\nFROM b\nCOPY --from=b /x /x\nCOPY --from=0 /y /y\n"))


class ScannerTest(unittest.TestCase):
    def needs(self, text):
        return deps.needs_of_shell(textwrap.dedent(text), deps.ROOT / "k3s" / "runtime" / "scripts", set())

    def test_follows_scripts_through_variables_and_substitutions(self):
        needs = self.needs('''
            SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
            bash "${SCRIPT_DIR}/verify-app-rollout.sh" --preflight
        ''')
        self.assertTrue({"bash", "python3", "kubectl", "dirname"} <= needs, needs)

    def test_python_heredoc_inside_substitution(self):
        needs = self.needs('''
            value="$(python3 - "$1" <<'PY'
            import yaml
            print(1)
            PY
            )"
            jq . file
        ''')
        self.assertTrue({"python3", "pymod:yaml", "jq"} <= needs, needs)

    def test_quotes_tests_case_labels_and_arithmetic_are_not_commands(self):
        needs = self.needs('''
            case "${mode}" in low-cost|ha) ;; *) echo "curl is only text" ;; esac
            [[ "$(tr -d x < f)" == "yes" ]] || count=$((count + 1))
            echo 'wget in quotes'; find . -name x -exec rm -rf {} +
        ''')
        self.assertEqual({"tr", "find", "rm"}, needs)

    def test_unknown_syntax_fails_loudly(self):
        with self.assertRaises(deps.ToolError):
            deps.scan("/opt/tool/run --flag")  # absolute tool path: not in any inventory


def probe():
    """Re-check IMAGE_TOOLS against the real images (needs docker)."""
    failures = 0
    absent = {"bash", "git", "python3", "curl", "jq", "kubectl", "kustomize", "java", "uv", "wget"}
    for image, tools in deps.IMAGE_TOOLS.items():
        candidates = sorted(tools | absent)
        script = "for c in " + " ".join(candidates) + '; do command -v "$c" >/dev/null && echo "$c"; done'
        found = set(subprocess.run(["docker", "run", "--rm", "--entrypoint", "", image, "sh", "-c", script],
                                   check=True, capture_output=True, text=True).stdout.split())
        missing, extra = tools - found, (found & absent) - tools
        print(f"{image}: {'OK' if not (missing or extra) else f'missing {sorted(missing)}, undeclared {sorted(extra)}'}")
        failures += bool(missing or extra)
    return failures


if __name__ == "__main__":
    if "--probe" in sys.argv:
        sys.argv.remove("--probe")
        if probe():
            raise SystemExit(1)
    unittest.main()
