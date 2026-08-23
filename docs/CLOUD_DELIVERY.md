# Cloud delivery loop

This repository is intentionally local-first. GitHub Actions only runs after a
remote has been chosen and this branch is pushed; it cannot copy unpushed local
work from a developer machine.

## One-time GitHub setup

1. Create an empty GitHub repository under the intended owner.
2. Add it as `origin` and publish this branch:

   ```bash
   git remote add origin git@github.com:<owner>/xobpm.git
   git push -u origin codex/cloud
   ```

3. On GitHub, set `main` as the default branch and require the **CI / Verify
   (Python 3.13)** check before merges.
4. Merge `codex/cloud` into `main` through a pull request. Future local work
   follows `git add <paths>`, `git commit`, and `git push` on a feature branch;
   the pull request is the remote synchronization boundary.

## Automation contract

`ci.yml` runs on pull requests to `main`, pushes to `main` and `codex/cloud`,
and manual dispatch. It recreates the locked development environment, runs the
test suite and Ruff, then retains a wheel and source distribution as a GitHub
Actions artifact.

`release.yml` runs only when a `v*` tag is pushed. It repeats verification,
builds both distributions, and creates a GitHub Release using the repository
`GITHUB_TOKEN`. A release is therefore an immutable, verified delivery unit:

```bash
git switch main
git pull --ff-only
git tag -a v0.1.0 -m 'xobpm v0.1.0'
git push origin v0.1.0
```

Publishing to PyPI is deliberately not configured: it requires an explicit
registry account, trusted-publishing policy, and package ownership decision.
Until then, the GitHub Release assets are the CD output.
