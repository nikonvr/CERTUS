# Security Policy

## Supported Versions

| Version | Supported |
|---|---|
| `26.05.x` (`master`) | Yes |
| Earlier snapshots | No |

## Reporting a Vulnerability

Please **do not** open a public issue for security vulnerabilities.

Instead, report vulnerabilities privately through **GitHub Security Advisories**
on `https://github.com/nikonvr/CERTUS/security/advisories/new`.

Include:
- Affected file(s), function(s), or CLI command;
- Reproduction steps or minimal proof-of-concept payload;
- Expected vs. actual impact.

## Security Practices

- External XML inputs (`.LPR`, `.TPR`, `.LMR`) are parsed through
  `certus.utils.certus_xml_safe.safe_parse_xml`, which enforces payload size
  limits and rejects `<!DOCTYPE` / `<!ENTITY` declarations.
- Runtime dependencies in `requirements.lock` are pinned with SHA-256 hashes.
- Continuous integration runs CodeQL, `pip-audit --strict`, and `gitleaks`.
- File exports are written atomically via `certus.utils.certus_atomic_io`.
