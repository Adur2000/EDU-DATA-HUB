---
name: GitHub connector pushes
description: Safe publishing when the GitHub connector works but the local Git credential helper does not.
---

An attached GitHub connector can provide authenticated repository API access
without making `git push` or `gh auth` work in the shell.

**Why:** In this environment, the connector had full repository permissions
while HTTPS Git operations still returned an invalid-credential error.

**How to apply:** Prefer normal Git pushes when credentials work. Otherwise,
use the Git Database API without force: verify the live branch parent has not
moved, construct the target tree, require its SHA to equal the local committed
tree, update the branch, and read the remote commit back to verify it.