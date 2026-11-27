# Security

Please report security problems privately, not in a public issue: email agents@xpenvo.com
(see also https://agents.xpenvo.com/.well-known/security.txt). We reply within 3 working days.

## What these packages do

- They have **no dependencies** and **no install scripts**: installing them runs nothing.
- They only talk to `https://agents.xpenvo.com` (or the base URL you set), and only when your code
  calls them. They never read your prompts for themselves, never send your AI provider key anywhere
  except to your provider through Xpenvo, and never write keys to logs or disk.
- Every release from 0.1.1 on is built and published by the `Publish` workflow in this repository,
  with no tokens stored anywhere (trusted publishing). npm shows a **Provenance** badge and PyPI shows
  an attestation that link each release to the exact commit it was built from.

## Checking a release yourself

    npm audit signatures            # in a project that installed xpenvo, n8n-nodes-xpenvo or xpenvo-mcp
    npm view xpenvo dist.attestations

On PyPI, open https://pypi.org/project/xpenvo/#files and look for "Verified details" and the
attestation for each file.
