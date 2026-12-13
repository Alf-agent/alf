# Releasing Alf

Releases follow [Semantic Versioning](https://semver.org/): `MAJOR.MINOR.PATCH`, with pre-releases such as `0.2.0rc1`. While the major version is 0, minor releases may change behaviour. The single source of the version is `__version__` in `alf/__init__.py`; the Git tag is `v<version>`.

## Phases

| Phase | Where | What happens |
|---|---|---|
| 1. Develop | local | work on a branch, describe every user-visible change under `## [Unreleased]` in `CHANGELOG.md` |
| 2. Verify | CI + local | tests on Linux and macOS (Python 3.10 to 3.13), `python -m alf --help`, build and `twine check` |
| 3. Build | local | `python -m build` creates `dist/*.tar.gz` and `dist/*.whl`; install the wheel in a clean virtual environment and run `alf --help` |
| 4. Release | local | `python3 scripts/release.py patch` (or `minor`, `major`, `--version X.Y.Z`) bumps the version, closes the changelog section, builds, commits and tags |
| 5. Publish | CI | pushing the tag starts `.github/workflows/release.yml`: builds again, checks that tag and version match, creates the GitHub release with the wheel and sdist, and optionally uploads to PyPI |
| 6. After | local | install from the release in a clean environment, check the version with `python -c "import alf; print(alf.__version__)"`, start the next changes under `[Unreleased]` |

## Step by step

```bash
git switch main && git pull
python3 scripts/release.py minor --dry-run      # shows the version change and the changelog text, runs the tests
python3 scripts/release.py minor                # bumps, builds, commits, tags (nothing is pushed)
git push && git push origin v0.2.0              # the tag push starts the release workflow
```

`--push` does the last line for you. Use `--skip-tests` or `--skip-build` only for experiments. A tag with a letter suffix (for example `v0.2.0rc1`) is published as a GitHub pre-release.

## One-time setup

1. Push the repository to GitHub; the workflows need no secrets for the GitHub release (they use the built-in token).
2. Optional, PyPI: create the project on PyPI, add a trusted publisher for this repository with workflow `release.yml` and environment `pypi`, create the `pypi` environment in the repository settings, and set the repository variable `PUBLISH_PYPI` to `true`. No API token is stored. Check that the name `alf-agent` is free before the first upload.
3. Choose a license and add `LICENSE` plus the `license` field in `pyproject.toml` before the first public release.

## If something goes wrong

- The release workflow fails before publishing: fix the problem, delete the tag (`git tag -d vX.Y.Z && git push origin :refs/tags/vX.Y.Z`), and run the release again.
- A bad version was already published: PyPI never allows re-uploading a version. Yank it and release the next patch version.