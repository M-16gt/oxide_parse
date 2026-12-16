# Publishing to PyPI

Workflow `.github/workflows/publish.yml` builds release/full wheels and the source distribution (`sdist`). Pushing a `v<version>` tag to the private source repository triggers builds, tests, and publishing to PyPI. The tag must match `[project].version` in `pyproject.toml`. Running the workflow manually from a branch builds and tests artifacts without publishing.

## Platforms

| OS | Architectures | Wheel Tag |
|---|---|---|
| Linux glibc 2.17+ | x86_64, aarch64 | manylinux2014 |
| Linux musl 1.2+ / Alpine | x86_64, aarch64 | musllinux_1_2 |
| macOS | Intel x86_64, Apple Silicon arm64 | per-architecture wheel |
| Windows | x86_64, ARM64 | MSVC wheel |

Wheels target PyO3 `abi3-py310` for CPython 3.10+ portability (CPython 3.9 remains supported via source builds or the optional `abi3-py39` feature). Maturin embeds the minimum macOS deployment target (ARM64 requires macOS 11+). Every target installs the built wheel and runs the Python test suite; `musllinux` is verified in Alpine, Rust tests and `sdist` wheel builds run before publishing, and Linux wheels are tested on CPython 3.10 and 3.14 (source builds on CPython 3.9 are verified in CI). PyPy and free-threaded CPython require separate support.

## API Token and Trusted Publishing

Publish via PyPI Trusted Publishing (OIDC) by configuring the `pypi` GitHub Actions environment and publisher in your PyPI project settings (preferred — no long-lived token required). When `PYPI_API_TOKEN` is stored in GitHub Secrets instead, `publish.yml` uses it automatically. To store a fallback local token, create a PyPI API token scoped to `oxide-parse` in `.secrets/pypi-token.txt` (gitignored, excluded from maturin archives, and restricted via owner-only ACLs with inheritance disabled). GitHub Actions reads the repository secret `PYPI_API_TOKEN`.

Install and authenticate the GitHub CLI, then run from the repository root:

```powershell
winget install GitHub.cli
gh auth login
./scripts/configure_pypi_secret.ps1
```

The script feeds the token to GitHub CLI over stdin without echoing it. Alternatively, configure `PYPI_API_TOKEN` under **GitHub -> Settings -> Secrets and variables -> Actions**.

## Releasing a Version

Use the 0.9 release series. Python version `0.9.1.10` corresponds to Cargo `0.9.1+10`. The publication check rejects a missing leading zero. Review that check explicitly before changing the release series.

Update the version in `pyproject.toml`, `python/oxide_parse/__init__.py`, Cargo manifests, lockfiles, and this document, then commit and tag:

```powershell
git push origin main
git tag v0.9.1.10
git push origin v0.9.1.10
```

Publishing runs after all platform builds and test jobs pass.

## Bilingual Documentation Site (GitHub Pages)

Workflow `.github/workflows/docs.yml` validates all Markdown examples (`pytest tests/test_docs_examples.py`) and builds the bilingual EN/RU MkDocs Material site (`mkdocs build --strict`). Deployment to `https://m-16gt.github.io/oxide_parse/` runs only from the public mirror on release tags (`v*`) or manual dispatch, so published docs always match the released PyPI version (`pip install oxide-parse==0.9.1.10`).

In the public GitHub repository **About** panel, set the Website URL to `https://m-16gt.github.io/oxide_parse/`.

References: [maturin distribution](https://www.maturin.rs/distribution), [PyPA GitHub Actions publishing guide](https://packaging.python.org/en/latest/guides/publishing-package-distribution-releases-using-github-actions-ci-cd-workflows/).
