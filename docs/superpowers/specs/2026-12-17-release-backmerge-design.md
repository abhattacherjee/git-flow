# Release back-merge

Issue #62 requires every commit on the published `main` to be reachable from `develop` after the back-merge. This applies to releases and hotfixes, including when the release PR to `main` used a squash merge.

Use the freshly fetched `origin/main` as the merge input. A direct back-merge uses a merge commit when it adds history. If branch protection requires a PR, use `main` as its head and `develop` as its explicit base. Use GitHub's merge-commit method. Reuse an existing open PR for that exact branch pair.

Strict required checks can report the PR as `BEHIND`. Stop and print its URL for the maintainer. Leave the source branch available and leave the next version bump pending. A temporary PR branch could satisfy strict checks, but it adds a branch to manage and changes the PR head. The approved design uses the direct PR and stops when protection blocks it.

Treat a fetch failure, conflict, rejected merge, or missing ancestry as an incomplete back-merge. Verify the published commit graph before reporting success. Use local remotes and a stub GitHub CLI for tests.
