#!/usr/bin/env python3
"""Zero-dependency secret and PII scanner for ILLIMMI.

Usage:
  python scripts/security/scan_secrets.py --staged
  python scripts/security/scan_secrets.py --all
  python scripts/security/scan_secrets.py path/to/file [path/to/dir ...]

Exit codes:
  0  No findings
  1  One or more findings detected
  2  CLI or git error
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple

MAX_CONTENT_BYTES = 10 * 1024 * 1024  # 10 MiB
INLINE_IGNORE_MARKER = "secret-scan:ignore"


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    rule: str
    masked: str
    detail: str = ""


@dataclass(frozen=True)
class IgnoreRule:
    rule_id: Optional[str]
    path_glob: str


# Forbidden tracked filenames (matched against basename, case-insensitive).
FORBIDDEN_FILENAME_PATTERNS: Tuple[Tuple[str, str], ...] = (
    ("forbidden-env-file", ".env"),
    ("forbidden-env-file", ".env.*"),
    ("forbidden-credentials-file", "credentials.json"),
    ("forbidden-credentials-file", "token.json"),
    ("forbidden-credentials-file", "client_secret*.json"),
    ("forbidden-credentials-file", "service-account*.json"),
    ("forbidden-credentials-file", "google-services.json"),
    ("forbidden-credentials-file", "GoogleService-Info.plist"),
    ("forbidden-key-file", "*.pem"),
    ("forbidden-key-file", "*.key"),
    ("forbidden-key-file", "*.p12"),
    ("forbidden-key-file", "*.pfx"),
    ("forbidden-key-file", "*.jks"),
    ("forbidden-key-file", "*.keystore"),
    ("forbidden-key-file", "key.properties"),
)

ALLOWED_ENV_FILENAMES = frozenset({".env.example", ".env.sample"})

# Provider API keys, tokens, private keys, and JWT/Bearer credentials.
SECRET_REGEX_RULES: Tuple[Tuple[str, re.Pattern[str], str], ...] = (
    ("google-api-key", re.compile(r"AIza[0-9A-Za-z_-]{35}"), "secret"),
    ("google-oauth-secret", re.compile(r"GOCSPX-[0-9A-Za-z_-]{20,}"), "secret"),
    ("anthropic-api-key", re.compile(r"sk-ant-[0-9A-Za-z_-]{20,}"), "secret"),
    ("openai-project-key", re.compile(r"sk-proj-[0-9A-Za-z_-]{20,}"), "secret"),
    ("openai-api-key", re.compile(r"(?<![A-Za-z0-9_-])sk-(?!ant-|proj-|live-)[A-Za-z0-9]{20,}"), "secret"),
    ("github-token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "secret"),
    ("github-pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "secret"),
    ("huggingface-token", re.compile(r"\bhf_[A-Za-z0-9]{20,}\b"), "secret"),
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "secret"),
    ("slack-token", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b"), "secret"),
    ("stripe-live-key", re.compile(r"\b(?:sk|rk)_live_[0-9A-Za-z]{20,}\b"), "secret"),
    ("groq-api-key", re.compile(r"\bgsk_[0-9A-Za-z]{20,}\b"), "secret"),
    (
        "private-key-block",
        re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"),
        "marker",
    ),
    (
        "hardcoded-jwt",
        re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
        "secret",
    ),
    (
        "hardcoded-bearer-token",
        re.compile(r"(?i)\bBearer\s+([A-Za-z0-9._~+/=-]{24,})"),
        "bearer",
    ),
)

# Generic credential assignments.
GENERIC_ASSIGNMENT_RE = re.compile(
    r"""(?i)\b(?P<name>(?:[a-z0-9]+_)*(?:api_?key|jwt_?secret|access_?token|private_?key|client_?secret|password|passwd|secret))\b"""
    r"""\s*(?:[:=])\s*(?P<quote>['"])(?P<value>[^'"\r\n]{6,})(?P=quote)"""
)

# Hardcoded local user home paths.
WIN_HOME_PATH_RE = re.compile(
    r"""(?i)(?<![A-Za-z0-9])[A-Za-z]:(?:\\+|/+)Users(?:\\+|/+)([^\\/:*?"<>|\r\n'"]+)"""
)
POSIX_HOME_PATH_RE = re.compile(
    r"""(?<![A-Za-z0-9_.:/-])/(Users|home)/([A-Za-z0-9._-]+)"""
)

# Personal email domains.
PERSONAL_EMAIL_RE = re.compile(
    r"""(?i)\b([A-Za-z0-9._%+-]+)@((?:gmail\.com|googlemail\.com|yahoo\.[A-Za-z.]+|hotmail\.[A-Za-z.]+|outlook\.[A-Za-z.]+|live\.[A-Za-z.]+|icloud\.com|me\.com|protonmail\.com|proton\.me|aol\.com|yandex\.[A-Za-z.]+|mail\.com|zoho\.com|gmx\.[A-Za-z.]+))\b"""
)

GENERIC_USER_NAMES = frozenset(
    {
        "user",
        "username",
        "yourname",
        "your-name",
        "your_name",
        "you",
        "youruser",
        "your_user",
        "your-user",
        "me",
        "name",
        "runner",
        "ubuntu",
        "admin",
        "administrator",
        "root",
        "app",
        "node",
        "vscode",
        "codespace",
        "dev",
        "developer",
        "student",
        "alice",
        "bob",
        "john",
        "jane",
        "doe",
        "example",
        "home",
        "public",
        "default",
        "default user",
        "all users",
        "myuser",
        "test",
        "testuser",
        "ci",
        "actions",
        "github",
        "runneradmin",
        "colab",
        "content",
    }
)

GENERIC_EMAIL_LOCALS = frozenset(
    {
        "example",
        "user",
        "username",
        "test",
        "your",
        "you",
        "yourname",
        "your.name",
        "your_email",
        "your-email",
        "email",
        "name",
        "noreply",
        "no-reply",
        "do-not-reply",
        "john",
        "john.doe",
        "jane",
        "jane.doe",
        "alice",
        "bob",
        "foo",
        "bar",
        "dummy",
        "placeholder",
        "someone",
        "me",
        "license",
        "info",
        "admin",
    }
)

PLACEHOLDER_SUBSTRINGS = (
    "your_",
    "your-",
    "your ",
    "replace_",
    "replace-",
    "replace ",
    "change_me",
    "changeme",
    "change-me",
    "change me",
    "placeholder",
    "example",
    "dummy",
    "fake_",
    "fake-",
    "mock_",
    "sample",
    "todo",
    "fixme",
    "insert_",
    "enter_",
    "put_your",
    "my_",
    "xxx",
    "***",
    "...",
    "sk-...",
    "aiza...",
    "not_a_real",
    "redacted",
    "<your",
    "<api",
    "<key",
    "<secret",
    "<token",
    "<pass",
    "os.environ",
    "process.env",
    "platform.environment",
)

# Strings that are clearly non-secret code tokens/keys/field labels rather than literal secrets.
NON_SECRET_LITERAL_RE = re.compile(
    r"""(?i)^(?:"""
    r"""<[^>]+>|\$\{[^}]+\}|\$[A-Za-z_][A-Za-z0-9_]*|%[A-Za-z0-9_]+%|\{\{[^}]+\}\}|"""
    r"""none|null|nil|true|false|undefined|empty|disabled|enabled|optional|required|"""
    r"""password|passwd|secret|api_?key|access_?token|private_?key|client_?secret|jwt_?secret|"""
    r"""bearer|basic|token|string|text|object|bytes|hex|base64|utf-?8|"""
    r"""[A-Z][A-Z0-9_]{3,}(?:_KEY|_SECRET|_TOKEN|_PASSWORD|_URL|_ID)|"""
    r"""[0*xX._-]{6,}|"""
    r"""test(?:[_-][a-z0-9]+)*"""
    r""")$"""
)


def mask_secret(value: str) -> str:
    n = len(value)
    if n <= 4:
        return "***"
    if n <= 10:
        return f"{value[:2]}***{value[-1:]}"
    return f"{value[:6]}...{value[-3:]}"


def mask_email(local: str, domain: str) -> str:
    if len(local) <= 1:
        return f"***@{domain}"
    return f"{local[0]}***@{domain}"


def mask_username(name: str) -> str:
    if len(name) <= 2:
        return "***"
    return f"{name[0]}***{name[-1]}"


def to_posix_rel(path: str, repo_root: Path) -> str:
    p = path.replace("\\", "/")
    if os.path.isabs(path):
        try:
            p = Path(path).resolve().relative_to(repo_root.resolve()).as_posix()
        except ValueError:
            p = Path(path).as_posix()
    return p.lstrip("./")


def get_repo_root() -> Optional[Path]:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--show-toplevel"],
            stderr=subprocess.DEVNULL,
        )
        return Path(out.decode("utf-8", errors="replace").strip())
    except (subprocess.SubprocessError, OSError):
        return None


def git_paths_z(args: Sequence[str], cwd: Path) -> List[str]:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git {' '.join(args)} failed: {err}")
    raw = proc.stdout.decode("utf-8", errors="replace")
    return [entry for entry in raw.split("\x00") if entry]


def read_staged_blob(rel_path: str, cwd: Path) -> Optional[bytes]:
    proc = subprocess.run(
        ["git", "show", f":{rel_path}"],
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if proc.returncode != 0:
        return None
    return proc.stdout


def load_ignore_rules(ignore_file: Path) -> List[IgnoreRule]:
    rules: List[IgnoreRule] = []
    if not ignore_file.is_file():
        return rules
    for raw_line in ignore_file.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        # Allow trailing inline comment separated by whitespace + #
        if " #" in line:
            line = line.split(" #", 1)[0].strip()
        if not line:
            continue
        # Format: rule_id:path_glob  OR  path_glob
        # Avoid splitting Windows drive letters (e.g. C:/...)
        rule_id: Optional[str] = None
        path_glob = line
        if ":" in line:
            prefix, rest = line.split(":", 1)
            if len(prefix) > 1 and "/" not in prefix and "\\" not in prefix and rest:
                rule_id = prefix.strip()
                path_glob = rest.strip()
        rules.append(IgnoreRule(rule_id=rule_id, path_glob=path_glob.replace("\\", "/")))
    return rules


def is_ignored(rel_path: str, rule: str, ignore_rules: Sequence[IgnoreRule]) -> bool:
    for entry in ignore_rules:
        if entry.rule_id and entry.rule_id != rule:
            continue
        if fnmatch.fnmatch(rel_path, entry.path_glob):
            return True
    return False


def has_inline_ignore(line: str, rule: str) -> bool:
    idx = line.find(INLINE_IGNORE_MARKER)
    if idx == -1:
        return False
    tail = line[idx + len(INLINE_IGNORE_MARKER) :]
    if tail.startswith("["):
        end = tail.find("]")
        if end != -1:
            scoped = [r.strip() for r in tail[1:end].split(",") if r.strip()]
            return rule in scoped
    return True


def is_binary_bytes(data: bytes) -> bool:
    return b"\x00" in data[:8192]


def is_placeholder_secret(value: str) -> bool:
    stripped = value.strip()
    if not stripped or len(stripped) < 6:
        return True
    # Contains Dart/JS/shell variable interpolation like $foo or ${foo}
    if "${" in stripped or re.search(r"(?<![\\])\$[A-Za-z_]", stripped):
        return True
    if NON_SECRET_LITERAL_RE.match(stripped):
        return True
    low = stripped.lower()
    if any(tok in low for tok in PLACEHOLDER_SUBSTRINGS):
        return True
    # Obvious repeated single char like "aaaaaaaa"
    if len(set(low)) <= 2:
        return True
    # Environment variable lookups or format strings
    if stripped.startswith(("{", "[")) and stripped.endswith(("}", "]")):
        return True
    # Paths, URLs without credentials, or identifiers with spaces (likely error messages/labels)
    if " " in stripped and len(stripped.split()) >= 2:
        return True
    if stripped.endswith((".dart", ".py", ".json", ".yaml", ".yml", ".md", ".txt", ".pem", ".key")):
        return True
    return False


def is_generic_username(name: str) -> bool:
    cleaned = name.strip().rstrip(".,;:)]}").strip()
    low = cleaned.lower()
    if not cleaned:
        return True
    if low in GENERIC_USER_NAMES:
        return True
    if cleaned.startswith(("<", "$", "%", "{", "[", "*", ".")):
        return True
    if "..." in cleaned or "xxx" in low or "example" in low or "placeholder" in low:
        return True
    if re.fullmatch(r"[A-Z0-9_]+", cleaned) and len(cleaned) >= 3:
        # e.g. USERNAME, USER, HOME_DIR
        return True
    return False


def check_filename(rel_path: str, ignore_rules: Sequence[IgnoreRule]) -> List[Finding]:
    findings: List[Finding] = []
    name = os.path.basename(rel_path)
    low_name = name.lower()
    if low_name in ALLOWED_ENV_FILENAMES:
        return findings
    for rule, pattern in FORBIDDEN_FILENAME_PATTERNS:
        if fnmatch.fnmatch(low_name, pattern.lower()):
            if not is_ignored(rel_path, rule, ignore_rules):
                findings.append(
                    Finding(
                        path=rel_path,
                        line=0,
                        rule=rule,
                        masked=name,
                        detail="forbidden tracked filename",
                    )
                )
            break
    return findings


def scan_text(rel_path: str, text: str, ignore_rules: Sequence[IgnoreRule]) -> List[Finding]:
    findings: List[Finding] = []
    lines = text.splitlines()
    for lineno, line in enumerate(lines, start=1):
        if len(line) > 50_000:
            # Skip pathological minified/data lines after checking high-signal keys quickly
            pass

        matched_spans: List[Tuple[int, int]] = []

        # 1. Provider keys, tokens, private keys, JWT, Bearer
        for rule, pattern, kind in SECRET_REGEX_RULES:
            if is_ignored(rel_path, rule, ignore_rules):
                continue
            if has_inline_ignore(line, rule):
                continue
            for m in pattern.finditer(line):
                if kind == "bearer":
                    token = m.group(1)
                    if is_placeholder_secret(token):
                        continue
                    # Skip common base64-less prose or template tokens
                    if re.fullmatch(r"[A-Za-z]+", token):
                        continue
                    masked = f"Bearer {mask_secret(token)}"
                elif kind == "marker":
                    masked = "-----BEGIN ... PRIVATE KEY-----"
                else:
                    masked = mask_secret(m.group(0))
                findings.append(Finding(path=rel_path, line=lineno, rule=rule, masked=masked))
                matched_spans.append(m.span())

        # 2. Generic hardcoded credential assignments
        gen_rule = "hardcoded-credential"
        if not is_ignored(rel_path, gen_rule, ignore_rules) and not has_inline_ignore(line, gen_rule):
            for m in GENERIC_ASSIGNMENT_RE.finditer(line):
                val = m.group("value")
                # Skip if already caught by a more specific provider rule on this line
                v_start, v_end = m.span("value")
                if any(s <= v_start < e or s < v_end <= e for s, e in matched_spans):
                    continue
                if is_placeholder_secret(val):
                    continue
                name = m.group("name")
                # Skip JSON schema / UI translation / label lines like "password": "Mot de passe"
                if name.lower() in {"password", "passwd"} and val.lower() in {
                    "password",
                    "mot de passe",
                    "confirm password",
                }:
                    continue
                findings.append(
                    Finding(
                        path=rel_path,
                        line=lineno,
                        rule=gen_rule,
                        masked=f"{name}={mask_secret(val)}",
                    )
                )

        # 3. Hardcoded local home paths
        path_rule = "hardcoded-home-path"
        if not is_ignored(rel_path, path_rule, ignore_rules) and not has_inline_ignore(line, path_rule):
            for m in WIN_HOME_PATH_RE.finditer(line):
                username = m.group(1)
                if is_generic_username(username):
                    continue
                masked = m.group(0).replace(username, mask_username(username), 1)
                findings.append(Finding(path=rel_path, line=lineno, rule=path_rule, masked=masked))
            for m in POSIX_HOME_PATH_RE.finditer(line):
                root_dir, username = m.group(1), m.group(2)
                if is_generic_username(username):
                    continue
                # Avoid matching Dart/JS/API route patterns like /Users/profile or /home/page
                if username.lower() in {
                    "page",
                    "index",
                    "profile",
                    "settings",
                    "dashboard",
                    "login",
                    "register",
                    "me",
                    "api",
                    "v1",
                    "v2",
                    "courses",
                    "course",
                    "assets",
                    "static",
                }:
                    continue
                masked = f"/{root_dir}/{mask_username(username)}"
                findings.append(Finding(path=rel_path, line=lineno, rule=path_rule, masked=masked))

        # 4. Personal email addresses
        email_rule = "personal-email"
        if not is_ignored(rel_path, email_rule, ignore_rules) and not has_inline_ignore(line, email_rule):
            for m in PERSONAL_EMAIL_RE.finditer(line):
                local, domain = m.group(1), m.group(2)
                if local.lower() in GENERIC_EMAIL_LOCALS:
                    continue
                if any(tok in local.lower() for tok in ("example", "placeholder", "noreply", "no-reply")):
                    continue
                findings.append(
                    Finding(
                        path=rel_path,
                        line=lineno,
                        rule=email_rule,
                        masked=mask_email(local, domain),
                    )
                )

    return findings


def iter_explicit_files(paths: Sequence[str]) -> Iterable[str]:
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            for child in sorted(p.rglob("*")):
                if child.is_file():
                    yield str(child)
        elif p.is_file():
            yield str(p)
        else:
            raise FileNotFoundError(f"Path not found: {raw}")


def scan_entry(
    rel_path: str,
    data: Optional[bytes],
    ignore_rules: Sequence[IgnoreRule],
) -> List[Finding]:
    findings = check_filename(rel_path, ignore_rules)
    if data is None:
        return findings
    if len(data) > MAX_CONTENT_BYTES:
        return findings
    if is_binary_bytes(data):
        return findings
    text = data.decode("utf-8", errors="replace")
    findings.extend(scan_text(rel_path, text, ignore_rules))
    return findings


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Scan files for leaked secrets, credentials, and personal information."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--staged",
        action="store_true",
        help="Scan staged git files (for pre-commit hooks).",
    )
    mode.add_argument(
        "--all",
        action="store_true",
        help="Scan all git-tracked files (git ls-files).",
    )
    parser.add_argument(
        "--ignore-file",
        default=".secret-scan-ignore",
        help="Optional ignore file path relative to repo root (default: .secret-scan-ignore).",
    )
    parser.add_argument(
        "--no-ignore",
        action="store_true",
        help="Disable .secret-scan-ignore rules.",
    )
    parser.add_argument(
        "paths",
        nargs="*",
        help="Explicit file or directory paths to scan.",
    )
    args = parser.parse_args(argv)

    if not args.staged and not args.all and not args.paths:
        parser.error("Specify --staged, --all, or one or more file/directory paths.")
    if (args.staged or args.all) and args.paths:
        parser.error("Cannot combine --staged/--all with explicit paths.")

    repo_root = get_repo_root() or Path.cwd()
    ignore_rules: List[IgnoreRule] = []
    if not args.no_ignore:
        ignore_path = Path(args.ignore_file)
        if not ignore_path.is_absolute():
            ignore_path = repo_root / ignore_path
        ignore_rules = load_ignore_rules(ignore_path)

    all_findings: List[Finding] = []
    scanned_count = 0

    try:
        if args.staged:
            staged_files = git_paths_z(
                ["diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR"],
                cwd=repo_root,
            )
            for rel_path in staged_files:
                blob = read_staged_blob(rel_path, cwd=repo_root)
                all_findings.extend(scan_entry(rel_path, blob, ignore_rules))
                scanned_count += 1
        elif args.all:
            tracked_files = git_paths_z(["ls-files", "-z"], cwd=repo_root)
            for rel_path in tracked_files:
                full_path = repo_root / rel_path
                data: Optional[bytes] = None
                if full_path.is_file():
                    data = full_path.read_bytes()
                all_findings.extend(scan_entry(rel_path, data, ignore_rules))
                scanned_count += 1
        else:
            for file_path in iter_explicit_files(args.paths):
                p = Path(file_path)
                rel_path = to_posix_rel(str(p), repo_root)
                data = p.read_bytes()
                all_findings.extend(scan_entry(rel_path, data, ignore_rules))
                scanned_count += 1
    except (RuntimeError, FileNotFoundError, OSError) as exc:
        print(f"[secret-scan] ERROR: {exc}", file=sys.stderr)
        return 2

    if not all_findings:
        print(f"[secret-scan] OK: {scanned_count} file(s) scanned, 0 findings.")
        return 0

    print(
        f"[secret-scan] FAIL: {len(all_findings)} finding(s) across {scanned_count} file(s):",
        file=sys.stderr,
    )
    for f in all_findings:
        loc = f"{f.path}:{f.line}" if f.line > 0 else f.path
        suffix = f" ({f.detail})" if f.detail else ""
        print(f"  - {loc} [{f.rule}] {f.masked}{suffix}", file=sys.stderr)
    print(
        "[secret-scan] Remove or redact the value(s), or suppress legitimate non-secrets "
        f"with '{INLINE_IGNORE_MARKER}' or .secret-scan-ignore.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
