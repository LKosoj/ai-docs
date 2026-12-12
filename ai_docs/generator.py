import asyncio
import time
from pathlib import Path
from typing import Dict, List, Optional, Set

from .generation_config import GenerationConfig
from .generator_cache import (
    build_masked_snapshot,
    build_file_map,
    carry_unchanged_summaries,
    cleanup_deleted_summaries,
    cleanup_orphan_summaries,
    diff_files,
    ensure_summary_dirs,
    init_cache,
    save_cache_snapshot,
)
from .generator_output import build_mkdocs, write_docs, write_readme
from .generator_sections import build_hierarchical_context, build_sections, generate_readme
from .generator_shared import DOMAIN_TITLES, SECTION_TITLES, get_cached_text
from .generator_summarize import summarize_entries
from .llm import LLMProtocol
from .prompts import PromptStore
from .scanner import _load_extension_config, _load_file_record


MANIFEST_FILENAMES = {
    "pyproject.toml",
    "requirements.txt",
    "package.json",
    "setup.cfg",
    "tox.ini",
}


def _release_non_manifest_content(file_map: Dict[str, Dict]) -> None:
    for path, meta in file_map.items():
        if not any(path.endswith(name) for name in MANIFEST_FILENAMES):
            meta.pop("content", None)


class GenerationError(RuntimeError):
    def __init__(self, errors: List[str]):
        self.errors = list(errors)
        message = "Documentation generation failed:\n" + "\n".join(f"- {item}" for item in self.errors)
        super().__init__(message)


def _raise_if_summarization_failed(errors: List[str]) -> None:
    if not errors:
        return
    print("[ai-docs] errors summary:")
    for item in errors:
        print(f"[ai-docs] error: {item}")
    raise GenerationError(errors)


def _resolve_generation_config(
    generation_config: Optional[GenerationConfig],
    prompt_store: Optional[PromptStore],
    source_url: Optional[str],
    force_sections: Optional[Set[str]],
    regen_all_threshold: Optional[int],
) -> GenerationConfig:
    base = generation_config or GenerationConfig()
    return GenerationConfig(
        prompt_store=prompt_store or base.prompt_store,
        generated_readme_in_scope=base.generated_readme_in_scope,
        generated_readme_max_size=base.generated_readme_max_size,
        source_url=source_url if source_url is not None else base.source_url,
        force_sections=set(force_sections if force_sections is not None else base.force_sections),
        regen_all_threshold=regen_all_threshold
        if regen_all_threshold is not None
        else base.regen_all_threshold,
    )


async def generate_docs_async(
    files: List[Dict],
    output_root: Path,
    cache_dir: Path,
    llm: LLMProtocol,
    language: str,
    write_readme_flag: bool,
    write_mkdocs: bool,
    use_cache: bool = True,
    threads: int = 1,
    local_site: bool = False,
    force: bool = False,
    changed_paths: Optional[Set[str]] = None,
    deleted_paths: Optional[Set[str]] = None,
    generation_config: Optional[GenerationConfig] = None,
    prompt_store: Optional[PromptStore] = None,
    source_url: Optional[str] = None,
    force_sections: Optional[Set[str]] = None,
    regen_all_threshold: Optional[int] = None,
) -> None:
    started = time.monotonic()
    initial_requests = getattr(llm, "request_count", None)

    def report(outputs: List[Path], reused: int, added_count: int = 0, modified_count: int = 0,
               deleted_count: int = 0, sections_count: int = 0) -> None:
        print(f"[ai-docs] files: selected={len(files)} added={added_count} modified={modified_count} deleted={deleted_count}")
        print(f"[ai-docs] completed in {time.monotonic() - started:.1f}s; reused summaries: {reused}; updated sections: {sections_count}")
        if isinstance(initial_requests, int):
            print(f"[ai-docs] LLM requests: {llm.request_count - initial_requests}")
        for path in outputs:
            if path.exists():
                print(f"[ai-docs] output: {path}")

    if write_readme_flag and not write_mkdocs and (output_root / "README.md").exists() and not force:
        print("[ai-docs] skip README: already exists (use ai-docs gen --readme --force --source PATH to overwrite)")
        return
    changed_paths = set(changed_paths) if changed_paths is not None else None
    config = _resolve_generation_config(
        generation_config,
        prompt_store,
        source_url,
        force_sections,
        regen_all_threshold,
    )
    if config.force_sections:
        print(f"[ai-docs] regen sections: {', '.join(sorted(config.force_sections))}")

    cache, llm_cache, index_data, prev_files = init_cache(cache_dir, use_cache)
    normalized_language = (language or "ru").strip().lower() or "ru"
    prev_language_raw = index_data.get("language")
    prev_language = (
        prev_language_raw.strip().lower()
        if isinstance(prev_language_raw, str) and prev_language_raw.strip()
        else "ru"
    )
    language_changed = bool(prev_files) and prev_language != normalized_language
    if language_changed:
        print(f"[ai-docs] language changed ({prev_language} -> {normalized_language}): invalidating cached summaries and sections")
        config.force_sections.add("all")
    errors: List[str] = []

    file_map = build_file_map(files)
    added_all, modified_all, deleted_all, unchanged_all = diff_files(cache, file_map)
    mask_enabled = changed_paths is not None or deleted_paths is not None
    changed_mask = set(changed_paths or set())
    deleted_mask = set(deleted_paths or set())
    if mask_enabled and not language_changed:
        added = {path: meta for path, meta in added_all.items() if path in changed_mask}
        modified = {path: meta for path, meta in modified_all.items() if path in changed_mask}
        deleted = {path: meta for path, meta in deleted_all.items() if path in deleted_mask}
        unchanged = {
            path: meta
            for path, meta in file_map.items()
            if path in prev_files and path not in added and path not in modified and path not in deleted_mask
        }
    else:
        added, modified, deleted, unchanged = added_all, modified_all, deleted_all, unchanged_all
    print(f"[ai-docs] diff: added={len(added)} modified={len(modified)} deleted={len(deleted)} unchanged={len(unchanged)}")

    summaries_dir, module_summaries_dir, config_summaries_dir = ensure_summary_dirs(cache_dir)

    def save_cb() -> None:
        if use_cache and llm_cache is not None and cache.has_llm_cache_changed(llm_cache):
            cache.save_llm_cache(llm_cache)

    def save_success() -> Dict[str, Dict]:
        snapshot_files = (
            None
            if language_changed
            else build_masked_snapshot(file_map, prev_files, changed_paths, deleted_paths)
        )
        save_cache_snapshot(cache, file_map, index_data, llm_cache, use_cache, snapshot_files=snapshot_files)
        return snapshot_files if snapshot_files is not None else file_map

    def update_generated_readme() -> None:
        if not config.generated_readme_in_scope:
            return
        record = _load_file_record((
            str(output_root / "README.md"), "README.md", config.generated_readme_max_size,
            _load_extension_config(output_root),
        ))
        if record is None:
            file_map.pop("README.md", None)
        else:
            file_map.update(build_file_map([record]))
        if changed_paths is not None:
            changed_paths.add("README.md")

    to_summarize = list({**added, **modified}.items())
    if to_summarize:
        print(f"[ai-docs] summarize: {len(to_summarize)} changed files (threads={threads})")
    await summarize_entries(
        to_summarize,
        summaries_dir,
        module_summaries_dir,
        config_summaries_dir,
        llm,
        llm_cache,
        threads,
        save_cb,
        errors,
        label="summarize progress",
        prompt_store=config.prompt_store,
        language=language,
    )
    if to_summarize:
        save_cb()
    _raise_if_summarization_failed(errors)

    missing_entries = list(unchanged.items()) if language_changed else carry_unchanged_summaries(unchanged, prev_files)
    reused_summaries = len(unchanged) - len(missing_entries)
    if missing_entries:
        print(f"[ai-docs] summarize: {len(missing_entries)} missing summaries")
    await summarize_entries(
        missing_entries,
        summaries_dir,
        module_summaries_dir,
        config_summaries_dir,
        llm,
        llm_cache,
        threads,
        save_cb,
        errors,
        label="summarize missing progress",
        prompt_store=config.prompt_store,
        language=language,
    )
    if missing_entries:
        save_cb()
    _raise_if_summarization_failed(errors)

    _release_non_manifest_content(file_map)

    input_budget = max(512, llm.context_limit - llm.max_tokens - 200)

    readme_only = write_readme_flag and not write_mkdocs
    if readme_only:
        try:
            summaries = [get_cached_text(meta, "summary_path", "summary_text") for meta in file_map.values()]
            context = await build_hierarchical_context(llm, llm_cache, summaries, input_budget, language, "project")
            readme = await generate_readme(llm, llm_cache, output_root.name, context, language)
            write_readme(output_root, readme, force)
            update_generated_readme()
            if not index_data.get("site_generated", cache.index_path.exists()):
                index_data["language"] = normalized_language
                index_data["site_generated"] = False
                snapshot_files = save_success()
                cleanup_orphan_summaries(snapshot_files, summaries_dir, module_summaries_dir, config_summaries_dir)
            elif config.generated_readme_in_scope:
                snapshot = dict(prev_files)
                if "README.md" in file_map:
                    snapshot["README.md"] = file_map["README.md"]
                else:
                    snapshot.pop("README.md", None)
                save_cache_snapshot(cache, file_map, index_data, llm_cache, use_cache, snapshot_files=snapshot)
        except Exception as exc:
            raise GenerationError([f"readme: {exc}"]) from exc
        finally:
            save_cb()
        report([output_root / "README.md"], reused_summaries, len(added), len(modified), len(deleted))
        return

    docs_dir = output_root / ".ai-docs"
    try:
        (
            docs_files,
            module_pages,
            config_pages,
            module_nav_paths,
            config_nav_paths,
            configs_written,
            regenerated_sections,
            overview_context,
        ) = await build_sections(
            file_map,
            added,
            modified,
            deleted,
            docs_dir,
            llm,
            llm_cache,
            language,
            threads,
            input_budget,
            force_sections=config.force_sections or None,
            source_url=config.source_url,
            regen_all_threshold=config.regen_all_threshold,
        )
    except GenerationError:
        raise
    except Exception as exc:
        raise GenerationError([f"sections: {exc}"]) from exc
    finally:
        save_cb()

    write_docs(docs_dir, docs_files, file_map, language=language)

    readme_written = False
    if write_readme_flag and (force or not (output_root / "README.md").exists()):
        print("[ai-docs] write README")
        try:
            readme = await generate_readme(llm, llm_cache, output_root.name, overview_context, language)
            write_readme(output_root, readme, force)
            update_generated_readme()
            readme_written = True
        except GenerationError:
            raise
        except Exception as exc:
            raise GenerationError([f"readme: {exc}"]) from exc
        finally:
            save_cb()

    try:
        await asyncio.to_thread(
            build_mkdocs,
            output_root,
            module_nav_paths,
            config_nav_paths,
            configs_written,
            write_mkdocs,
            local_site,
            language,
        )
    except GenerationError:
        raise
    except Exception as exc:
        raise GenerationError([f"mkdocs: {exc}"]) from exc

    index_data["language"] = normalized_language
    index_data["site_generated"] = True
    index_data["sections"] = {"regenerated": regenerated_sections}
    snapshot_files = save_success()
    cleanup_orphan_summaries(snapshot_files, summaries_dir, module_summaries_dir, config_summaries_dir)
    if deleted:
        print(f"[ai-docs] cleanup: removing {len(deleted)} deleted summaries")
        cleanup_deleted_summaries(deleted)
    outputs = [docs_dir / "index.md"]
    if readme_written:
        outputs.append(output_root / "README.md")
    if write_mkdocs:
        outputs.append(output_root / "ai_docs_site" / "index.html")
    report(outputs, reused_summaries, len(added), len(modified), len(deleted), len(regenerated_sections))


_generate_docs_async = generate_docs_async


def generate_docs(
    files: List[Dict],
    output_root: Path,
    cache_dir: Path,
    llm: LLMProtocol,
    language: str,
    write_readme_flag: bool,
    write_mkdocs: bool,
    use_cache: bool = True,
    threads: int = 1,
    local_site: bool = False,
    force: bool = False,
    changed_paths: Optional[Set[str]] = None,
    deleted_paths: Optional[Set[str]] = None,
    generation_config: Optional[GenerationConfig] = None,
    prompt_store: Optional[PromptStore] = None,
    source_url: Optional[str] = None,
    force_sections: Optional[Set[str]] = None,
    regen_all_threshold: Optional[int] = None,
) -> None:
    return asyncio.run(
        generate_docs_async(
            files=files,
            output_root=output_root,
            cache_dir=cache_dir,
            llm=llm,
            language=language,
            write_readme_flag=write_readme_flag,
            write_mkdocs=write_mkdocs,
            use_cache=use_cache,
            threads=threads,
            local_site=local_site,
            force=force,
            changed_paths=changed_paths,
            deleted_paths=deleted_paths,
            generation_config=generation_config,
            prompt_store=prompt_store,
            source_url=source_url,
            force_sections=force_sections,
            regen_all_threshold=regen_all_threshold,
        )
    )


__all__ = [
    "GenerationError",
    "generate_docs",
    "generate_docs_async",
    "SECTION_TITLES",
    "DOMAIN_TITLES",
]
