#!/usr/bin/env python3
"""Offline evaluator for this repository's GitLab CI rules.

It merges .gitlab-ci.yml with its local includes, resolves extends, and
evaluates workflow:rules and job rules for a scenario (pipeline source,
branch or MR target, variables, changed files). It covers the rule features
this repository uses: if expressions (==, !=, =~, !~, &&, ||, parentheses,
variable presence), changes globs, when, and needs/optional.

GitLab semantics modelled here:
- rules are evaluated in order; the first matching rule decides; no match
  excludes the job; `when` defaults to on_success.
- rules:changes is always true for pipelines that are neither push nor
  merge_request_event (web, schedule, ...).
- && binds tighter than ||.
- A pipeline with no jobs is not created.
"""

import copy
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
RESERVED = {
    "stages", "variables", "include", "workflow", "default",
    "image", "services", "cache", "before_script", "after_script",
}


def load_config(root=ROOT):
    root_ci = yaml.safe_load((root / ".gitlab-ci.yml").read_text(encoding="utf-8"))
    merged, variables = {}, {}
    for include in root_ci.get("include", []):
        document = yaml.safe_load((root / include["local"]).read_text(encoding="utf-8")) or {}
        for key, value in document.items():
            if key == "variables":
                variables.update(value)
                continue
            if key in merged:
                raise ValueError(f"duplicate top-level key {key} in {include['local']}")
            merged[key] = value
    variables.update(root_ci.get("variables", {}))
    return {"workflow": root_ci.get("workflow"), "variables": variables, "entries": merged}


def _deep_merge(base, override):
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def resolve_job(entries, name, seen=()):
    if name in seen:
        raise ValueError(f"extends cycle at {name}")
    job = entries[name]
    parents = job.get("extends", [])
    if isinstance(parents, str):
        parents = [parents]
    resolved = {}
    for parent in parents:
        resolved = _deep_merge(resolved, resolve_job(entries, parent, seen + (name,)))
    own = {key: value for key, value in job.items() if key != "extends"}
    return _deep_merge(resolved, own)


def jobs(config):
    return {
        name: resolve_job(config["entries"], name)
        for name in config["entries"]
        if not name.startswith(".") and name not in RESERVED
    }


# ---------------------------------------------------------------- if parser
_TOKEN = re.compile(
    r"\s*(?:(?P<var>\$[A-Za-z_][A-Za-z0-9_]*)|(?P<str>\"[^\"]*\"|'[^']*')"
    r"|(?P<regex>/(?:\\.|[^/])*/[a-z]*)|(?P<op>==|!=|=~|!~|&&|\|\||\(|\))|(?P<null>null))"
)


def _tokenize(expression):
    tokens, position = [], 0
    expression = expression.strip()
    while position < len(expression):
        match = _TOKEN.match(expression, position)
        if not match or match.end() == position:
            raise ValueError(f"cannot parse rules:if near {expression[position:]!r}")
        kind = match.lastgroup
        tokens.append((kind, match.group(kind)))
        position = match.end()
    return tokens


class _Parser:
    def __init__(self, expression, variables):
        self.tokens = _tokenize(expression)
        self.index = 0
        self.variables = variables

    def peek(self):
        return self.tokens[self.index] if self.index < len(self.tokens) else (None, None)

    def take(self):
        token = self.peek()
        self.index += 1
        return token

    def parse(self):
        value = self.parse_or()
        if self.index != len(self.tokens):
            raise ValueError(f"trailing tokens in rules:if: {self.tokens[self.index:]}")
        return value

    def parse_or(self):
        value = self.parse_and()
        while self.peek() == ("op", "||"):
            self.take()
            right = self.parse_and()
            value = value or right
        return value

    def parse_and(self):
        value = self.parse_atom()
        while self.peek() == ("op", "&&"):
            self.take()
            right = self.parse_atom()
            value = value and right
        return value

    def operand(self):
        kind, text = self.take()
        if kind == "var":
            return self.variables.get(text[1:])
        if kind == "str":
            return text[1:-1]
        if kind == "null":
            return None
        if kind == "regex":
            return text
        raise ValueError(f"unexpected token {text!r}")

    def parse_atom(self):
        if self.peek() == ("op", "("):
            self.take()
            value = self.parse_or()
            if self.take() != ("op", ")"):
                raise ValueError("missing )")
            return value
        left = self.operand()
        kind, op = self.peek()
        if kind == "op" and op in ("==", "!=", "=~", "!~"):
            self.take()
            right = self.operand()
            if op == "==":
                return left == right
            if op == "!=":
                return left != right
            pattern = right[1:right.rindex("/")]
            matched = left is not None and re.search(pattern, left) is not None
            return matched if op == "=~" else not matched
        # Bare variable: defined and non-empty.
        return bool(left)


def evaluate_if(expression, variables):
    return _Parser(expression, variables).parse()


# ------------------------------------------------------------------ changes
def _glob_to_regex(pattern):
    out, index = [], 0
    while index < len(pattern):
        if pattern.startswith("**/", index):
            out.append("(?:.*/)?")
            index += 3
        elif pattern.startswith("**", index):
            out.append(".*")
            index += 2
        elif pattern[index] == "*":
            out.append("[^/]*")
            index += 1
        elif pattern[index] == "?":
            out.append("[^/]")
            index += 1
        else:
            out.append(re.escape(pattern[index]))
            index += 1
    return re.compile("^" + "".join(out) + "$")


def changes_match(patterns, changed_files):
    if isinstance(patterns, dict):
        patterns = patterns.get("paths", [])
    compiled = [_glob_to_regex(pattern) for pattern in patterns]
    return any(regex.match(path) for regex in compiled for path in changed_files)


# ------------------------------------------------------------------- rules
def evaluate_rules(rules, scenario):
    """Return the resulting `when` (on_success/manual/...) or None if excluded."""
    variables = scenario["variables"]
    changes_always_true = variables.get("CI_PIPELINE_SOURCE") not in ("push", "merge_request_event")
    for rule in rules or []:
        if "if" in rule and not evaluate_if(rule["if"], variables):
            continue
        if "changes" in rule and not changes_always_true:
            if not changes_match(rule["changes"], scenario["changed_files"]):
                continue
        when = rule.get("when", "on_success")
        return None if when == "never" else when
    return None


def scenario(source, *, branch=None, mr_target=None, variables=None, changed_files=()):
    values = {"CI_PIPELINE_SOURCE": source}
    if source == "merge_request_event":
        values["CI_MERGE_REQUEST_TARGET_BRANCH_NAME"] = mr_target
        values["CI_MERGE_REQUEST_SOURCE_BRANCH_NAME"] = branch or "feature"
    else:
        values["CI_COMMIT_BRANCH"] = branch
    values.update(variables or {})
    return {"variables": values, "changed_files": list(changed_files)}


def simulate(config, scen):
    """Return {job: when} for the pipeline, or None when no pipeline is created.

    Raises ValueError when a created job has a non-optional need that is not
    in the pipeline (GitLab would refuse to create such a pipeline).
    """
    scen = copy.deepcopy(scen)
    scen["variables"] = {**{k: str(v) for k, v in config["variables"].items()}, **scen["variables"]}
    workflow = (config.get("workflow") or {}).get("rules")
    if workflow is not None and evaluate_rules(workflow, scen) is None:
        return None
    all_jobs = jobs(config)
    created = {}
    for name, job in all_jobs.items():
        if "rules" not in job:
            raise ValueError(f"job {name} has no rules; every job must declare when it runs")
        when = evaluate_rules(job["rules"], scen)
        if when is not None:
            created[name] = when
    for name in created:
        for need in all_jobs[name].get("needs", []) or []:
            need_name = need if isinstance(need, str) else need["job"]
            optional = isinstance(need, dict) and need.get("optional", False)
            if need_name not in created and not optional:
                raise ValueError(f"{name} needs {need_name}, which is not in the pipeline")
    return created or None


def stage_of(config, name):
    return jobs(config)[name].get("stage", "test")
