# Security policy

## Reporting a vulnerability

Please do not open a public issue. Use **Security → Report a vulnerability** on the GitHub
repository, which is private to the maintainer. Include the version or commit, the steps to
reproduce and what an attacker gains.

This is a volunteer project, so there is no guaranteed response time. Fixes go into `main`.

## Scope

The design and its limits are described under [Security](README.md#security) in the README.
Of most interest: reading or acting as another agent, getting past token or scope checks,
exposure beyond the tailnet, and ways for bridge content to run commands on a machine.
