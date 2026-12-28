# Security Policy

## Supported Versions

This project is currently maintained on the default branch only.

## Reporting a Vulnerability

Please do not open public issues for security vulnerabilities.

Open a private report with:

1. Clear description of the issue
2. Reproduction steps
3. Impact assessment
4. Suggested remediation (if known)

## Secret Management Rules

1. Keep keys in .NET User Secrets or environment variables, never in a file in this repository.
2. Never commit API keys, access tokens, or private keys.
3. Rotate credentials immediately if exposed.

## Pre-Publish Safety Checks

Run a secret/path scan before pushing changes:

```bash
rg -n --hidden -S "(API_KEY|sk-|BEGIN RSA PRIVATE KEY|BEGIN OPENSSH PRIVATE KEY|C:\\Users\\)" -g '!**/.git/**'
```

If any real secret appears in output:

1. Remove it from files
2. Rotate the credential
3. Rewrite git history if it was committed

## Running It Safely

TradeWatch is made for one person per copy and has no login. Don't put it on the public internet
without one: anyone who can open it can spend your AI credits and read the posts you paste.

## Hardening Recommendations

- Use least-privilege API keys
- Keep local services bound to localhost when possible
- Use separate dev/prod credentials
- Avoid sharing logs containing request payloads
