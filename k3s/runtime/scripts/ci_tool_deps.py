#!/usr/bin/env python3
"""Which external tools a CI job needs, and which its image/before_script provides.

Used by test-ci-tool-dependencies.py. A job needs every command it runs in
command position - in its before_script/script and, recursively, in every
repository script those call (bash/sh/./path, source/., python3 path,
python3 heredocs) - plus the python modules (yaml) imported by the python
code it runs. It provides what its image contains (IMAGE_TOOLS, probed from
the real images) plus what `apk add` adds.

Deliberately small shell scanning: quoted text is dropped except script
paths and $(...) substitutions, heredoc bodies are skipped (python bodies
are scanned for imports), test expressions, arithmetic and case labels are
removed. Unknown words are treated as required commands, so a scanner gap
shows up as a test failure, never as a silent pass.
"""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]

# `command -v` probes of the real images (test-ci-tool-dependencies.py
# --probe re-checks them with docker). BusyBox applets used by our scripts.
BUSYBOX = {
    "awk", "base64", "basename", "cat", "chmod", "comm", "cp", "cut", "date", "diff", "dirname", "env",
    "find", "grep", "gzip", "head", "id", "install", "ln", "ls", "mkdir", "mktemp", "mv", "od", "printf",
    "readlink", "realpath", "rm", "rmdir", "sed", "seq", "sh", "sha256sum", "sleep", "sort", "stat",
    "tac", "tail", "tar", "tee", "timeout", "touch", "tr", "uname", "uniq", "wc", "wget", "xargs",
}
IMAGE_TOOLS = {
    "line/kubectl-kustomize:1.36.1-5.8.1@sha256:064f10f659382700e8c88ed0aa85c29fcaf0b295c910c797cf95f7036e5b5bd5": BUSYBOX | {"apk", "kubectl", "kustomize"},
    "alpine:3.20@sha256:d9e853e87e55526f6b2917df91a2115c36dd7c696a35be12163d44e6e2a4b6bc": BUSYBOX | {"apk"},
    # Ubuntu (temurin): coreutils, bash, curl, wget, the JDK; no git, python3.
    "eclipse-temurin:17-jdk@sha256:bc033b57e11b773c3043babfd664e7a5ef110805548b921cbfc3e8c67a0725d6":
        BUSYBOX | {"bash", "curl", "java", "apt-get"},
    # Debian trixie + Python 3.14 + uv (agent-test, mcp-test).
    "ghcr.io/astral-sh/uv:0.12.19-python3.14-trixie-slim@sha256:a2657d5b8da6a702204e49b2ed2467597da15fb45eb9fee00304c127dad4b1e9":
        (BUSYBOX - {"wget"}) | {"bash", "python3", "uv"},
    # Debian bookworm (buildpack-deps): coreutils, bash, git, curl, python3; no PyYAML, no kubectl.
    "python:3.13-bookworm@sha256:227b6570d6ee07061ae6ca2eb04dedfb6d2b34045835f343065b9869e4d427ea": BUSYBOX | {"bash", "git", "curl", "python3", "apt-get", "pip"},
}
APK_PROVIDES = {
    "bash": {"bash"}, "git": {"git"}, "python3": {"python3"}, "py3-yaml": {"pymod:yaml"},
    "curl": {"curl"}, "jq": {"jq"},
}
BUILTINS = {
    "if", "then", "else", "elif", "fi", "for", "in", "while", "until", "do", "done", "case", "esac",
    "function", "local", "declare", "readonly", "export", "return", "exit", "set", "shift", "trap",
    "echo", "printf", "read", "cd", "pwd", "test", "true", "false", "eval", "mapfile", "readarray",
    "command", "type", "unset", "wait", "break", "continue", ":", "umask", "exec", "time", "let",
    "shopt", "getopts", "hash", "!", "builtin", "kill", "ulimit",
}
# Build-tool wrappers committed to the repository and what they need to run.
WRAPPERS = {"./gradlew": {"java"}}
SEPARATORS = re.compile(r"\|\||&&|;;|[;|&(){}`]")
KEYWORD_PREFIX = re.compile(r"^(?:then|do|else|elif|if|while|until|time|exec|!|in)\s+")
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\[[^\]]*\])?\+?=\S*$")
HEREDOC = re.compile(r"(?<!<)<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")
SCRIPT_PATH = re.compile(r"^[^\s;|&()]*\.(?:sh|py)$")


class ToolError(Exception):
    pass


_TRACKED = None


def resolve(word, current_dir):
    """Map a script reference (with ${VAR}/, $VAR/ or $(...)/ prefix) to a tracked file, or None."""
    global _TRACKED
    if _TRACKED is None:
        out = subprocess.run(["git", "-c", "safe.directory=*", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, check=True, capture_output=True, text=True).stdout
        _TRACKED = [line for line in out.splitlines() if line]
    path = re.split(r"[})]|\$[A-Za-z_][A-Za-z0-9_]*", word)[-1].lstrip("/").removeprefix("./")
    if not path or "$" in path:
        return None
    parts = path.split("/")
    for start in range(len(parts)):  # "tree/k3s/x.sh" in a test copy -> "k3s/x.sh"
        suffix = "/".join(parts[start:])
        candidates = [f for f in _TRACKED if f == suffix or f.endswith("/" + suffix)]
        if current_dir is not None:
            local = [f for f in candidates if (ROOT / f).parent == current_dir]
            if len(local) == 1:
                return ROOT / local[0]
        if len(candidates) == 1:
            return ROOT / candidates[0]
        if candidates:
            raise ToolError(f"ambiguous script reference {word}: {candidates}")
    return None


# ------------------------------------------------------------------ scanning
def _skip_single(line, i):
    j = line.find("'", i + 1)
    return -1 if j < 0 else j + 1


def _dollar_paren_end(line, i):
    """i points at '$(' ; index after its matching ')', or -1 if unterminated (quote aware)."""
    depth, j = 0, i + 1
    while j < len(line):
        ch = line[j]
        if ch == "\\":
            j += 2; continue
        if ch == "'" or ch == '"':
            j = _skip_single(line, j) if ch == "'" else _double_end(line, j)
            if j < 0:
                return -1
            continue
        if line.startswith("$(", j):
            j = _dollar_paren_end(line, j)
            if j < 0:
                return -1
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            if depth == 1:
                return j + 1
            depth -= 1
        j += 1
    return -1


def _double_end(line, i):
    j = i + 1
    while j < len(line):
        if line[j] == "\\":
            j += 2; continue
        if line.startswith("$(", j):
            j = _dollar_paren_end(line, j)
            if j < 0:
                return -1
            continue
        if line[j] == '"':
            return j + 1
        j += 1
    return -1


def _end(value, line):
    return len(line) if value < 0 else value


def _substitutions(text):
    """Bodies of the top-level $(...) in text (quote aware)."""
    subs, j = [], 0
    while j < len(text):
        if text[j] == "'":
            j = _end(_skip_single(text, j), text); continue
        if text.startswith("$(", j):
            end = _end(_dollar_paren_end(text, j), text)
            subs.append(text[j + 2:end - 1]); j = end; continue
        j += 1
    return subs


def strip_quotes(line):
    """Drop comments and quoted text; keep quoted script paths.

    Every $(...) body is replaced by a placeholder word and appended, scanned
    the same way, as its own command segment after the line.
    """
    out, subs = _strip(line)
    return " ".join(out_part for out_part in ["".join(out)] + [f" ; {sub} ; " for sub in subs])


def _strip(line):
    out, subs, i, n = [], [], 0, len(line)
    while i < n:
        ch = line[i]
        if ch == "#" and (i == 0 or line[i - 1] in " \t;|&("):
            break
        if ch == "\\":
            out.append("Q"); i += 2; continue
        if ch == "'":
            out.append("Q"); i = _end(_skip_single(line, i), line); continue
        if line.startswith("$((", i):  # arithmetic
            depth, j = 0, i + 1
            while j < n:
                depth += line[j] == "("
                depth -= line[j] == ")"
                j += 1
                if depth == 0:
                    break
            out.append("Q"); i = j; continue
        if line.startswith("$(", i):
            end = _end(_dollar_paren_end(line, i), line)
            subs.append(strip_quotes(line[i + 2:end - 1])); out.append("Q"); i = end; continue
        if ch == '"':
            end = _end(_double_end(line, i), line)
            content = line[i + 1:end - 1]
            subs.extend(strip_quotes(sub) for sub in _substitutions(content))
            tail = re.split(r"[})]|\$[A-Za-z_][A-Za-z0-9_]*", content)[-1]
            if re.fullmatch(r"[^\s;|&()$]*\.(?:sh|py)", tail.strip()) and ("/" in tail or tail == content):
                # "${DIR}/x.sh", "$(cd ...)/x.sh", "x.sh": keep a resolvable path word.
                out.append("$D" + tail.strip() if tail != content else tail.strip())
            else:
                out.append("Q")
            i = end; continue
        out.append(ch); i += 1
    return out, subs


def _open_quote(line):
    """True while a quote or $( ... ) opened on this (joined) line is unterminated."""
    i = 0
    while i < len(line):
        ch = line[i]
        if ch == "#" and (i == 0 or line[i - 1] in " \t"):
            return False
        if ch == "\\":
            i += 2; continue
        if ch in "'\"" or line.startswith("$(", i):
            j = _skip_single(line, i) if ch == "'" else _double_end(line, i) if ch == '"' else _dollar_paren_end(line, i)
            if j < 0:
                return True
            i = j; continue
        i += 1
    return False


def logical_lines(text):
    """Yield (line, heredoc_bodies): continuations and open quotes joined, heredoc bodies cut out."""
    raw = text.split("\n")
    i = 0
    while i < len(raw):
        line, piece, bodies = raw[i], raw[i], []
        while True:
            for match in HEREDOC.finditer(strip_single_quoted(piece)):
                end, body = match.group(2), []
                i += 1
                while i < len(raw) and raw[i].strip() != end:
                    body.append(raw[i]); i += 1
                bodies.append("\n".join(body))
            if (line.endswith("\\") or _open_quote(line)) and i + 1 < len(raw):
                i += 1
                piece = raw[i]
                line = (line[:-1] + " " + piece.strip()) if line.endswith("\\") else (line + "\n" + piece)
                continue
            break
        yield line.replace("\n", " "), bodies
        i += 1


def strip_single_quoted(line):
    return re.sub(r"'[^']*'", lambda m: m.group(0) if re.fullmatch(r"'[A-Za-z_]+'", m.group(0)) else "Q", line)


def scan(text):
    """(commands, calls, python_bodies, defined_functions) of a shell text.

    calls: list of (kind, word) with kind in {"bash", "source", "exec", "python"}.
    """
    commands, calls, python_bodies = set(), [], []
    defined = set(re.findall(r"^\s*(?:function\s+)?([A-Za-z_][A-Za-z0-9_-]*)\s*\(\)", text, re.M))
    in_case = 0
    for line, bodies in logical_lines(text):
        stripped = re.sub(r"\$\{[^{}]*\}", "$V", strip_quotes(line))
        if re.search(r"(^|[\s;])case\s+\S+\s+in(\s|$)", stripped):
            in_case += 1
            stripped = re.sub(r"(^|[\s;])case\s+\S+\s+in(?=\s|$)", r"\1;", stripped)
        if in_case:
            label = r"\(?\s*[^\s();|]+(?:\s*\|\s*[^\s();|]+)*\s*\)"
            stripped = re.sub(r"(^|;;|;)\s*" + label, r"\1 ; ", stripped)
        if re.search(r"(^|[\s;])esac(\s|;|$)", stripped):
            in_case = max(0, in_case - 1)
        if bodies and re.search(r"(^|[\s;(])python3\s+-(\s|$)", stripped):
            python_bodies.extend(bodies)
        stripped = re.sub(r"\[\[.*?\]\]", " ", stripped)                   # test expressions
        stripped = re.sub(r"(^|[\s;&|!])\[\s.*?\s\](?=\s|;|$)", r"\1 ", stripped)
        stripped = re.sub(r"\(\(.*?\)\)", " ", stripped)                    # arithmetic
        stripped = re.sub(r"-exec\s+", "; ", stripped)                      # find -exec CMD
        stripped = re.sub(r"\{\}\s*(\+|Q)?", " ", stripped)
        stripped = re.sub(r"[A-Za-z_][A-Za-z0-9_]*\+?=\([^)]*\)", " ", stripped)  # array assignment
        stripped = re.sub(r"<<-?\s*[A-Za-z_Q]*", " ", stripped)
        stripped = re.sub(r"\d*[<>]{1,2}&?\s*[^\s;|&()]+", " ", stripped)   # redirections
        for segment in SEPARATORS.split(stripped):
            segment = segment.strip()
            while True:
                new = KEYWORD_PREFIX.sub("", segment)
                if new == segment:
                    break
                segment = new
            words = segment.split()
            while words and ASSIGNMENT.match(words[0]):
                words = words[1:]
            if not words:
                continue
            word = words[0]
            if word in BUILTINS or word in defined or word in ("Q", "fi", "done", "esac", "then", "else"):
                continue
            if word.startswith("$") and not SCRIPT_PATH.match(word):
                continue  # a command held in a variable, e.g. "$@"
            if word in ("bash", "sh", "source", ".", "python3"):
                args = [w for w in words[1:] if not w.startswith("-")]
                if word in ("bash", "python3"):
                    commands.add(word)
                if args and SCRIPT_PATH.match(args[0]):
                    kind = {"bash": "bash", "sh": "bash", "source": "source", ".": "source", "python3": "python"}[word]
                    calls.append((kind, args[0]))
                continue
            if SCRIPT_PATH.match(word):
                calls.append(("python" if word.endswith(".py") else "exec", word))
                continue
            if word in WRAPPERS:
                commands |= WRAPPERS[word]
                continue
            if not re.fullmatch(r"[A-Za-z0-9_.+-]+", word):
                raise ToolError(f"unparsed command word {word!r} in: {line.strip()[:160]}")
            commands.add(word)
    return commands, calls, python_bodies, defined


def python_needs(text, current_dir, seen):
    needs = {"python3"}
    if re.search(r"^\s*(import|from)\s+yaml\b", text, re.M):
        needs.add("pymod:yaml")
    for module in re.findall(r"^\s*(?:from|import)\s+([A-Za-z_][A-Za-z0-9_]*)", text, re.M):
        local = (current_dir / f"{module}.py") if current_dir else None
        if local is not None and local.exists() and local not in seen:
            seen.add(local)
            needs |= python_needs(local.read_text(encoding="utf-8"), local.parent, seen)
    return needs


def _sourced_functions(text, current_dir, depth=0):
    """Functions defined by a script and every file it sources."""
    _, calls, _, defined = scan(text)
    for kind, word in calls:
        if kind == "source" and depth < 5:
            path = resolve(word, current_dir)
            if path is not None:
                defined |= _sourced_functions(path.read_text(encoding="utf-8"), path.parent, depth + 1)
    return defined


def fakes_of(text):
    """Tools a test script writes into its own bin directory (fake kubectl etc.)."""
    return set(re.findall(r"/bin/([A-Za-z0-9_.-]+)\"?\s*<<", text)) | set(
        re.findall(r"printf [^\n]*> \"\$\{?[A-Za-z_]+\}?/bin/([A-Za-z0-9_.-]+)\"", text))


def inline_script_vars(text):
    """Replace ${NAME}/$NAME by NAME's value when NAME holds a script path."""
    values = {}
    for name, value in re.findall(r"^\s*(?:local\s+|readonly\s+)?([A-Za-z_][A-Za-z0-9_]*)=\"?([^\"\s]*\.(?:sh|py))\"?\s*$", text, re.M):
        values[name] = value
    for name, value in values.items():
        text = re.sub(r"\$\{" + name + r"\}|\$" + name + r"\b", lambda _m, v=value: v, text)
    return text


def needs_of_shell(text, current_dir, seen, inherited=frozenset(), faked=frozenset()):
    text = inline_script_vars(text)
    commands, calls, bodies, _ = scan(text)
    functions = _sourced_functions(text, current_dir) | set(inherited)
    faked = set(faked) | fakes_of(text)
    needs = commands - functions - faked
    for body in bodies:
        needs |= python_needs(body, current_dir, seen)
    for kind, word in calls:
        path = resolve(word, current_dir)
        if path is None:
            if "/" in word:
                raise ToolError(f"cannot resolve script {word}")
            needs.add(word)  # an image tool such as buildctl-daemonless.sh
            continue
        key = (path, kind == "source")
        if key in seen:
            continue
        seen.add(key)
        if path.suffix == ".py":
            needs |= python_needs(path.read_text(encoding="utf-8"), path.parent, seen)
            continue
        needs.add("bash")  # repository shell scripts are bash
        # A sourced file runs in the caller's shell and sees its functions.
        passed = functions if kind == "source" else frozenset()
        needs |= needs_of_shell(path.read_text(encoding="utf-8"), path.parent, seen, passed, faked) - faked
    return needs


# ---------------------------------------------------------------- CI jobs
def image_name(job):
    image = job.get("image")
    return image.get("name") if isinstance(image, dict) else image


def in_scope(job):
    """Jobs on an inventoried image are checked; others must not call repository scripts."""
    return image_name(job) in IMAGE_TOOLS


def mentions_repo_scripts(job):
    text = "\n".join(list(job.get("before_script") or []) + list(job.get("script") or []))
    return bool(re.search(r"(k3s|database|AI)/[^\s\"']+\.(sh|py)\b", text))


def provided_by(job):
    image = image_name(job)
    if image not in IMAGE_TOOLS:
        raise ToolError(f"image {image} has no probed tool inventory")
    tools = set(IMAGE_TOOLS[image])
    for line in list(job.get("before_script") or []) + list(job.get("script") or []):
        for match in re.finditer(r"apk add(?:\s+--[a-z-]+)*\s+([^\n;&|]+)", line):
            for package in match.group(1).split():
                if package not in APK_PROVIDES:
                    raise ToolError(f"unknown apk package {package}; add it to APK_PROVIDES")
                tools |= APK_PROVIDES[package]
    return tools


def job_needs(job):
    text = "\n".join(list(job.get("before_script") or []) + list(job.get("script") or []))
    return needs_of_shell(text, None, set())


def missing_tools(job):
    return job_needs(job) - provided_by(job)
