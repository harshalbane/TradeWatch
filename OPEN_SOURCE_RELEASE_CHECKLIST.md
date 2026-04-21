# Open Source Release Checklist

Use this checklist before publishing TradeWatch.

## 1. Secret Hygiene

1. Confirm `.env` is ignored and not tracked
2. Confirm no API keys in tracked files
3. Rotate any keys previously stored in local files

## 2. Privacy / Identity Hygiene

1. Remove local machine paths from docs or configs
2. Remove local editor/tooling state if not needed
3. Use non-personal git identity for first public commit if desired

Example git identity setup:

```bash
git config user.name "tradewatch-maintainer"
git config user.email "you@users.noreply.github.com"
```

## 3. Repo Content Hygiene

1. Keep `.env.example` placeholders only
2. Exclude runtime artifacts (`capture/`, `scratchpad/`, caches)
3. Verify nested projects have their own secret-ignore policy

## 4. Documentation Completeness

1. Verify setup instructions work from a clean clone
2. Verify all optional integrations are clearly marked optional
3. Verify key requirements are described by provider mode

## 5. License and Attribution

1. Confirm top-level license exists and matches your intent
2. Preserve `MiroFish-Offline` upstream attribution and license terms

## 6. Final Safety Commands

Run from repository root:

```bash
rg -n --hidden -S "(API_KEY|sk-|BEGIN RSA PRIVATE KEY|BEGIN OPENSSH PRIVATE KEY|C:\\Users\\|@gmail.com|@outlook.com)" -g '!**/.git/**'
```

If this finds sensitive material:

1. Remove sensitive content
2. Rotate compromised credentials
3. If committed: clean history with `git filter-repo` or BFG before publishing
