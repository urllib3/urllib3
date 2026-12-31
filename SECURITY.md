# Security Policy

## Reporting a Vulnerability

To report a security vulnerability privately, go to
[GitHub Security Advisories](https://github.com/urllib3/urllib3/security/advisories)
and select **Report a vulnerability**.

> [!WARNING]
> Please do **not** file a public GitHub issue for security reports.

When reporting, if possible, include:
- A clear description of the issue and potential impact
- Steps to reproduce or a proof of concept
- Affected urllib3 version(s) and environment details
- Any suggested mitigations

We typically acknowledge reports within a few business days.

We do not have a bug bounty program or pay for reports of bugs or security
vulnerabilities.


## Supported Versions

Only the main branch (the 2.x release line) receives updates, including
security fixes. Older release lines (e.g., 1.x) are not maintained. If you are
using an older version, please upgrade to the latest 2.x release to receive
fixes.

When reporting a potential vulnerability, confirm that it reproduces against
the latest 2.x version.


## Out of Scope Experimental Features

urllib3 contains two experimental modules: `emscripten` and `http2`.

- **http2**: We are actively working to bring experimental HTTP/2 support
  closer to stability. We know it still has issues, so please hold off on
  submitting bug reports, pull requests, or security reports about HTTP/2
  until we lift this pause.

  We expect many submissions to overlap with work already underway.
  Reviewing an influx of unsolicited AI-generated submissions would be
  especially disruptive and slow us down.
  We will lift the pause well before HTTP/2 support is stable to give people
  time to report issues and contribute.
- **emscripten**: Potential security issues in the `emscripten` module should
  be reported privately. Project maintainers will decide if they qualify as
  security issues to be handled through the standard flow or if they should be
  considered simple bugs and fixed publicly. Issues that would be considered
  security vulnerabilities in the core package may not qualify as such for the
  `emscripten` module.


## Our Process

- Intake and triage: We review private reports through GitHub Security Advisories
  to confirm the issue, find affected versions, and assess severity.
- Fix and review: We develop, review, and prepare patches (including backports
  to supported versions when appropriate) and mitigation guidance.
- Timeline and embargo: We agree on a reasonable disclosure timeline based on
  impact and fix complexity; timelines may be accelerated for active
  exploitation or extended for complex fixes.
- CVE and advisory: We request and manage CVE IDs via GitHub Security
  Advisories and prepare public guidance. If desired, we credit the reporter
  and involved maintainers in the advisory.
- Coordinated release: We publish patched releases and the advisory at the
  agreed time.


## Advisories and CVEs

We publish our security advisories on GitHub at [the following page](https://github.com/urllib3/urllib3/security/advisories).
We request and manage CVE IDs using GitHub Security Advisories, and published
advisories include CVE identifiers (when assigned) and severity information.

To receive notifications when new advisories are published, open the repository
page, choose *Watch* → *Custom*, and enable *Security alerts*. You can also
enable *Releases* to be notified when patched versions are published.
