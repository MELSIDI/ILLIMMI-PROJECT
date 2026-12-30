# Security Guardrails

## Secret & PII Scanner

`scripts/security/scan_secrets.py` is a zero-dependency Python 3 scanner that checks for:
- Provider API keys & tokens (Google, OpenAI, Anthropic, GitHub, HuggingFace, AWS, Slack, Stripe, Groq, Google OAuth, private key blocks, hardcoded JWT/Bearer tokens)
- Generic hardcoded credential assignments (`api_key`, `jwt_secret`, `password`, `access_token`, `private_key`, etc.)
- Hardcoded local user home paths and personal email addresses
- Forbidden tracked filenames (`.env`, `.env.*` except `.env.example`/`.env.sample`, `credentials.json`, `token.json`, `client_secret*.json`, `service-account*.json`, `*.pem`, `*.key`, `*.p12`, `*.pfx`, `*.jks`, `*.keystore`, `key.properties`, `google-services.json`, `GoogleService-Info.plist`)

### Usage

```bash
# Scan staged files (used by pre-commit)
python scripts/security/scan_secrets.py --staged

# Scan all git-tracked files (used by CI)
python scripts/security/scan_secrets.py --all

# Scan specific files or directories
python scripts/security/scan_secrets.py path/to/file
```

### Suppressions

- Inline: add `secret-scan:ignore` (or `secret-scan:ignore[rule-id]`) on the line with a brief justification.
- File-level: add entries to `.secret-scan-ignore` at the repo root (`rule-id:path/glob # reason` or `path/glob # reason`).

## Enabling the Pre-Commit Hook

This repository uses Git LFS hooks (`post-checkout`, `post-commit`, `post-merge`, `pre-push`) in `.git/hooks/`.

- **Recommended (preserves existing `.git/hooks/` Git LFS hooks):**
  ```bash
  cp .githooks/pre-commit .git/hooks/pre-commit
  chmod +x .git/hooks/pre-commit
  ```
- **Alternative (when you don't rely on `.git/hooks/` Git LFS scripts, or after copying them into `.githooks/`):**
  ```bash
  git config core.hooksPath .githooks
  ```

## CI Integration

`.github/workflows/secret-scan.yml` runs `python scripts/security/scan_secrets.py --all` on every `push` and `pull_request`.
