# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This repository manages GitHub Actions workflows for building compilers used by Compiler Explorer (godbolt.org). It generates workflow YAML files from a central configuration file.

## Key Commands

```bash
make deps              # Install dependencies (Poetry + Python packages)
make build-yamls       # Regenerate workflow YAML files from compilers.yaml
make test              # Run tests
make pre-commit        # Run all pre-commit hooks
make install-pre-commit # Install pre-commit hooks
```

## Architecture

### Configuration Flow

1. **compilers.yaml** - Central configuration defining all compiler builds
2. **make_builds.py** - Python script that reads compilers.yaml and generates:
   - Individual workflow files in `.github/workflows/build-daily-*.yml`
   - Status badges in `build-status.md`
3. **pre-commit hook** - Automatically runs `make build-yamls` when Python/YAML files change

### Workflow Structure

- `.github/actions/daily-build/action.yml` - Reusable composite action for all builds
- `.github/workflows/build-daily-*.yml` - Auto-generated (DO NOT EDIT directly)
- `.github/workflows/install-compilers.yml` - Reusable workflow installing compilers via `ce_install`; called by install-enabled build workflows, or dispatched by hand
- `.github/workflows/ci.yml` - CI for this repo itself

### Adding a New Compiler

1. Add entry to `compilers.yaml` under `compilers.daily`:
   ```yaml
   - { image: <docker-image>, name: <unique-name>, args: <build-args> }
   # or with custom command:
   - { image: <docker-image>, name: <unique-name>, command: <script.sh>, args: <args> }
   # with repos (the nightly run skips it while their heads are unchanged since the last build):
   - { image: <docker-image>, name: <unique-name>, args: <args>, repos: ["https://github.com/owner/repo"] }
   # with specific branch:
   - { image: <docker-image>, name: <unique-name>, args: <args>, repos: ["https://github.com/owner/repo/tree/branch-name"] }
   # with one-click deploy (manual dispatches get an "install after build" tickbox, default on):
   - { image: <docker-image>, name: <unique-name>, args: <args>, install: <ce_install pattern, e.g. clang hana-clang-trunk> }
   ```
2. Run `make build-yamls` (or let pre-commit do it)
3. Add the matching `type: nightly` installable in the infra repository's YAML; old dated builds are then pruned automatically by `ce_install prune-nightlies` (see infra's `docs/nightly_pruning.md`)

### Nightly Builds and `repos`

The workflows have no `schedule:`: GitHub's scheduler fired them hours late. The infra admin node's crontab dispatches
`nightly.yml` at 00:15 UTC. It runs `nightly_builds.py`, which dispatches only the builds that need it and lists every
build/skip decision in the run's summary. A build with a `repos` field is left out when every listed repo still has its
head commit in the revision of the last build (`s3://compiler-explorer/opt/.buildrevs/<name>`), as the build would only
report SKIPPED. Builds without `repos` always run. Dispatch `nightly.yml` with `dry_run`, or run
`uv run python nightly_builds.py --dry-run`, to see the decisions without starting anything.

- Branch can be specified in URL: `https://github.com/owner/repo/tree/branch-name`; without one, the default branch
- List the repos whose commit ids the build revision records; a repo whose head never appears there builds every night
- A manual dispatch always builds

### Build Process

Builds run on self-hosted runners. The daily-build action:
- Pulls previous build revision from S3
- Runs Docker container with `compilerexplorer/<image>-builder`
- Uploads artifacts to `s3://compiler-explorer/opt/`
- Logs build status to DynamoDB `compiler-builds` table

### Shell Scripts

- `pre-run.sh` - Records start timestamp
- `post-run.sh` - Records build result to DynamoDB
