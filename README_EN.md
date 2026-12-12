# ai_docs — technical documentation generator

 [Русская версия](README.md) | [English version](README_EN.md)

## Overview
`ai_docs` is a CLI tool for generating technical documentation from code and configuration files.
It supports local folders, local git projects, and remote git repositories.
It generates a `README.md` and a MkDocs site (with automatic build).
Requires Python 3.10 or newer.

Key features:
- Automatic detection of infrastructure domains (Kubernetes, Helm, Terraform, Ansible, Docker, CI/CD, Observability, Service Mesh / Ingress, Data / Storage)
- Incremental generation and caching
- Respects `.gitignore` and filters files without writing service files during scan
- Parallel scanning and LLM summarization with a global cap on concurrent LLM requests (`--threads` / `AI_DOCS_THREADS`)
- Change report in `.ai-docs/changes.md`

## Quick start

1) Install dependencies:
```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
```

Alternative (install as a package):
```bash
python3 -m venv .venv
. .venv/bin/activate
pip install ai-docs-gen
```

Local editable install:
```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e .
```

For the `watch` command, install the optional extra:
```bash
pip install -e ".[watch]"
```

2) Configure environment variables (example — `.env.example`):
```env
OPENAI_API_KEY=your_api_key_here
OPENAI_BASE_URL=
OPENAI_MODEL=gpt-4o-mini
OPENAI_MAX_TOKENS=1200
OPENAI_CONTEXT_TOKENS=8192
OPENAI_TEMPERATURE=0.2
AI_DOCS_THREADS=5
AI_DOCS_LOCAL_SITE=false
AI_DOCS_INSECURE_SSL=false
```

If the tool is installed as a package, you can set environment variables like this:
```bash
export OPENAI_API_KEY="your_api_key_here"
export OPENAI_BASE_URL=""
export OPENAI_MODEL="gpt-4o-mini"
export OPENAI_MAX_TOKENS="1200"
export OPENAI_CONTEXT_TOKENS="8192"
export OPENAI_TEMPERATURE="0.2"
export AI_DOCS_THREADS="5"
export AI_DOCS_LOCAL_SITE="false"
export AI_DOCS_INSECURE_SSL="false"
```

3) Generate README and MkDocs:
```bash
python -m ai_docs --source .
```

Alternative:
```bash
python ai_docs --source .
```

If installed as a package:
```bash
ai-docs --source .
```

Windows note:
- Paths are handled correctly, but internally normalized to `/`.
- If you use PowerShell, example venv activation and env vars:
```powershell
python -m venv .venv
.\\.venv\\Scripts\\Activate.ps1
$env:OPENAI_API_KEY="your_api_key_here"
$env:OPENAI_BASE_URL=""
$env:OPENAI_MODEL="gpt-4o-mini"
$env:OPENAI_MAX_TOKENS="1200"
$env:OPENAI_CONTEXT_TOKENS="8192"
$env:OPENAI_TEMPERATURE="0.2"
$env:AI_DOCS_THREADS="5"
$env:AI_DOCS_LOCAL_SITE="false"
$env:AI_DOCS_INSECURE_SSL="false"
```

## CLI subcommands

`ai-docs` exposes several subcommands:

| Command | Purpose |
| --- | --- |
| `gen` | Generate/update docs (default behavior) |
| `lint` | Check whether any files changed since the last docs build. Exits with a non-zero code if there are stale files |
| `watch` | Watch the source tree and regenerate docs on change (requires the `watchdog` package) |
| `pr-diff` | Regenerate docs only for files changed vs a base branch (`--base`) |

Examples:
```bash
ai-docs gen --source . --mkdocs
ai-docs lint --source . --output ./docs-out
ai-docs watch --source . --mkdocs --debounce 3.0
ai-docs pr-diff --source . --base main
```

Running `ai-docs --source .` (without an explicit subcommand) is still supported for backward compatibility and is equivalent to `ai-docs gen --source .`.

Use `ai-docs --help` for the command list and, for example, `ai-docs watch --help` for command options. CLI messages are in English. `--language` selects the documentation and site navigation language.

After generation, the summary shows selected, added, modified and deleted files, reused summaries, updated sections, elapsed generation time and output paths. The request count includes each call to the model client and retries made by ai-docs. Cache hits are excluded. Use `--quiet` to hide the summary.

## Usage examples

Local folder:
```bash
python -m ai_docs --source /path/to/project
```

Local git project:
```bash
python -m ai_docs --source ~/projects/my-repo
```

Remote repository:
```bash
python -m ai_docs --source https://github.com/org/repo.git
```

README only:
```bash
python -m ai_docs --source . --readme
```

MkDocs only:
```bash
python -m ai_docs --source . --mkdocs
```

Local mode for MkDocs:
```bash
python -m ai_docs --source . --mkdocs --local-site
```

## CI/CD integration

Ready-to-use pipeline templates live under `examples/ci/`:
- `examples/ci/github-actions.yml` — GitHub Actions: `lint` on PR, `gen` on push to `main`, auto-commit regenerated docs.
- `examples/ci/gitlab-ci.yml` — GitLab CI with separate `lint` and `docs` stages.

Minimal GitHub Actions example:
```yaml
- name: Generate Docs
  run: |
    pip install ai-docs-gen
    ai-docs gen --source . --mkdocs --readme --language en --force
  env:
    OPENAI_API_KEY: ${{ secrets.OPENAI_API_KEY }}
```

### Pre-commit hook

The repo ships a `.pre-commit-hooks.yaml` with two hooks:
- `ai-docs-lint` — runs on `pre-commit` and fails if docs are stale.
- `ai-docs-regen` — runs on `pre-push` and regenerates docs.

Enable in a consumer project:
```yaml
repos:
  - repo: https://github.com/<your>/ai-docs
    rev: main
    hooks:
      - id: ai-docs-lint
      - id: ai-docs-regen
```

## What gets generated
- `README.md` — short project description
- `.ai-docs/` — documentation pages
- `.ai-docs/overview.md` — saved project overview (used for README and MkDocs)
- `.ai-docs/changes.md` — changes since the last generation
- `.ai-docs/modules/` — detailed module docs (one page per module, Doxygen‑like descriptions of functions/classes/params)
- `.ai-docs/configs/` — project config docs (overview + per‑config pages in a unified style)
- `.ai-docs/_index.json` — documentation navigation index (routing rules, list of sections/modules)
- `mkdocs.yml` — build configuration when this name is available or the file carries the ai-docs marker
- `ai_docs_site/` — built MkDocs site
- `.ai_docs_cache/` — cache and intermediate summary files

## Supported languages and extensions
Support is based on code extensions in `ai_docs/domain.py`:
`.py`, `.pyi`, `.pyx`, `.js`, `.jsx`, `.ts`, `.tsx`, `.go`, `.java`, `.c`, `.cc`, `.cpp`, `.h`, `.hpp`, `.rs`, `.rb`, `.php`, `.cs`, `.kt`, `.kts`, `.swift`, `.m`, `.mm`, `.vb`, `.bas`, `.sql`, `.pas`, `.dpr`, `.pp`, `.r`, `.pl`, `.pm`, `.f`, `.for`, `.f90`, `.f95`, `.f03`, `.f08`, `.sb3`, `.adb`, `.ads`, `.asm`, `.s`, `.ino`, `.htm`, `.html`, `.css`.

## Documentation index
The `.ai-docs/_index.json` file is built automatically and contains:
- list of sections and modules (paths and short descriptions);
- routing rules: priority `modules/index.md → modules/* → index.md/architecture.md/conventions.md`;
- ranking principle: keyword match frequency + file priority.

## .ai-docs.yaml (extensions)
If the project contains `.ai-docs.yaml`, it defines a priority list of extensions to scan.
If the file is missing, built-in rules from `ai_docs/domain_rules.py` are used; scanning does not create `.ai-docs.yaml` automatically.
The `code_extensions`, `doc_extensions` and `config_extensions` lists control both file selection and classification. For example, include `.vue` in the code list to generate Vue module pages. Each supplied list replaces its category defaults.

Format (map and list are supported for extensions):
```yaml
code_extensions:
  .py: Python
  .ts: TypeScript
doc_extensions:
  .md: Markdown
  .rst: reStructuredText
config_extensions:
  .yml: YAML
  .json: JSON
exclude:
  - "temp/*"
  - "*.log"

# Base URL used to build a clickable "Source" citation at the top of every
# generated module/config page. When set, each page will start with a line like
# *Источник:* [`path/to/file.py`](<source_url>/path/to/file.py)
source_url: https://github.com/your-org/your-repo/blob/main

# Custom prompts. Overrides the built-in templates; keys that are not
# specified fall back to defaults. Supported keys:
#   summary, summary_combine,
#   module_summary, module_summary_reformat,
#   config_summary, config_summary_reformat
prompts:
  summary: |
    You are a corporate tech writer. Produce a concise file description in
    our internal style. One or two sentences, no headings or bullet lists.
```

## CLI parameters
- `--source <path|url>` — source
- `--output <path>` — output directory (default: source for local paths, `./output/<repo>` for URL; supported by `gen`, `lint`, `watch`, `pr-diff`)

## Testing
Tests are in `tests/`:
- `test_cache.py`
- `test_changes.py`
- `test_cli.py`
- `test_config.py`
- `test_generated_docs.py`
- `test_generator.py`
- `test_generator_shared.py`
- `test_llm.py`
- `test_packaging.py`
- `test_performance.py`
- `test_prompts.py`
- `test_scanner.py`
- `test_site_config.py`
- `test_summary.py`
- `test_watch.py`

Run (from repo root):
```bash
python -m pytest
```
- `--readme` — generate only README
- `--mkdocs` — generate only MkDocs
- `--language ru|en` — documentation language
- `--include/--exclude` — filters; user `--exclude` patterns extend the built-in excludes (`mkdocs.yml`, `.ai-docs/`, `.ai_docs_cache/`, `ai_docs_site/`, etc.)
- `--max-size` — max file size
- `--threads` — number of parallel workers for scanning and a global cap on concurrent LLM requests (see “Concurrency” section)
- `--cache-dir` — cache directory (default `.ai_docs_cache`)
- `--quiet` / `--verbose` — `--quiet` suppresses stdout progress; `--verbose` enables detailed logging diagnostics
- `--no-cache` — disable LLM cache
- `--local-site` — build a site with offline search for opening directly from disk
- `--force` — overwrite `README.md` if it already exists
- `--regen` — comma-separated list of sections to force regeneration (e.g. `architecture,configs,changes`, or `all`)

Default behavior: if neither `--readme` nor `--mkdocs` is specified, both are generated.
To refresh specific existing sections, use `--regen`, for example `--regen index,architecture`.
With at least one module and fewer than `AI_DOCS_REGEN_ALL_THRESHOLD` modules (default 50), adding, changing or deleting files automatically refreshes all sections. An unchanged run reuses existing sections and restores missing pages. Language changes and explicit `--regen` requests still trigger updates.
When running without parameters for sections, a hint is printed with a `--regen` example.
If there are more than 100 modules, `modules/index.md` is paginated into pages of 100 items with ←/→ navigation.
If there are more than 100 configs, `configs/index.md` is paginated into pages of 100 items with ←/→ navigation.

Configuration errors, corrupt cache files, and LLM summarization failures make the command exit with a non-zero code. When summarization fails, final artifacts are not overwritten as a successful result.

`pr-diff` performs a full scan of the current tree, but re-summarizes only files from `git diff --name-status <base>...HEAD`; unchanged files are not treated as deleted because of a partial diff. By default (when neither `--readme` nor `--mkdocs` is specified), `pr-diff` updates both artifacts — matching `gen` and `watch`.

Running `pr-diff` again preserves pages for already processed files. `watch` reacts to creation, modification, moves and deletion. Reading files during scanning does not start a build.

Using `--readme` alone leaves `.ai-docs/` and the site untouched. Generation of an existing README is skipped. To replace it, run `ai-docs gen --source . --readme --force`. The `watch` and `pr-diff` commands can only create a missing README.

`lint` compares sources against the last successful generation. Model responses are saved separately. A failed first run does not create a successful baseline. A failed repeat run keeps the prior baseline. Once a site exists, a README-only update leaves changes to other source files pending.

## Python API

Embedded callers can use the public async API:
```python
from ai_docs.generation_config import GenerationConfig
from ai_docs.generator import generate_docs_async

await generate_docs_async(..., generation_config=GenerationConfig(source_url="https://example.com/repo/"))
```

The synchronous `generate_docs(...)` remains a thin wrapper for CLI and simple scripts.

## TLS

TLS verification is enabled by default for all OpenAI-compatible endpoint requests. For self-signed environments, explicitly disable verification:
```bash
AI_DOCS_INSECURE_SSL=true
```
The CLI prints a warning in this mode.

## Concurrency and LLM request cap

The `--threads N` flag (or the `AI_DOCS_THREADS=N` environment variable, default `5`)
sets a **global upper bound on the number of concurrent LLM requests** across the whole pipeline.
The cap is implemented as a shared `asyncio.Semaphore` inside `LLMClient` and is enforced on:

- chunks of a single file during summarization (`_summarize_chunks`);
- summarization of different files running in parallel;
- parallel context preparation (`overview`, `architecture`, `runtime`, `conventions`,
  domain contexts for Kubernetes/Helm/…, `index`, `modules`, `changes`);
- parallel generation of final sections and README.

Cache hits **do not consume** a semaphore slot — parallel repeat requests with the same
payload are served from cache without waiting.

The same `--threads` value is also used for the thread pool that scans files on disk.

Tuning guidance:
- On `429 Too Many Requests` errors from the provider, drop to `2`–`3`.
- On a high-throughput paid endpoint without a strict rate limit, `10`–`20` is reasonable.
- `--threads 1` serializes all LLM calls (handy for debugging and deterministic runs).

The run prints an informational line of the form:
```
[ai-docs] llm: model=gpt-4o-mini context=8192 max_tokens=1200 concurrency=5
```
where `concurrency` is the actual global limit being enforced.

## MkDocs
The site uses Material with navigation grouped into Overview, Development, Source Code and Reference. The homepage prompt starts with project purpose and quick start instructions. Module, configuration and source links support special characters in file names.

Run `ai-docs gen --source . --mkdocs --local-site` and open `ai_docs_site/index.html` to use search and diagrams directly from disk without a network connection.

If `mkdocs.yml` lacks the initial line `# Generated by ai-docs; safe to overwrite.`, ai-docs preserves it and builds with a temporary configuration in the same directory. Remove the marker before editing a generated configuration to keep your changes. To rebuild with a marked ai-docs configuration, run
```
mkdocs build -f mkdocs.yml
```

## Exclusions
Nested `.gitignore` rules apply relative to their directories. The root `.build_ignore` also applies. The scanner excludes `.env`, `.env.*` and `*.env` files. Templates such as `.env.example`, `.env.sample` and `.env.template` can be documented. Review their contents before generation because the filter checks file names.

Default exclusions include
`.venv`, `node_modules`, `ai_docs_site`, `.ai-docs`, `.ai_docs_cache`, `dist`, `build`, etc.
GitHub Actions workflow files in `.github/workflows/*.yml` and `.github/workflows/*.yaml` are included in the scan and classified as CI.

## Development and contribution
- Install dependencies (see “Quick start”)
- Run via `python -m ai_docs ...` for debugging
- PRs and suggestions are welcome

## License
MIT
