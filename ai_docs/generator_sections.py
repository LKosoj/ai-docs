import asyncio
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Iterator, List, Optional, Set, Tuple
from urllib.parse import quote

from .changes import format_changes_md
from .generator_shared import (
    DOMAIN_TITLES,
    NavItem,
    collect_dependencies,
    collect_test_info,
    config_doc_path,
    get_cached_text,
    get_section_titles,
    is_english,
    is_test_path,
    module_doc_path,
    nav_item_doc_path,
    nav_item_label_path,
    render_project_configs_index,
    render_testing_section,
    strip_duplicate_heading,
)
from .site_config import format_citation
from .tokenizer import chunk_text, count_tokens
from .utils import read_text_file


DEPENDENCIES_HEADING = "## Выявленные зависимости"
DEPENDENCIES_HEADING_EN = "## Detected Dependencies"
MERMAID_BLOCK_RE = re.compile(r"```mermaid\s*\n(.*?)```", re.DOTALL)


@dataclass(frozen=True)
class SectionSpec:
    key: str
    title: str
    out_path: str


@dataclass
class SectionsResult:
    docs_files: Dict[str, str]
    module_pages: Dict[str, str]
    config_pages: Dict[str, str]
    module_nav_paths: List[NavItem]
    config_nav_paths: List[NavItem]
    configs_written: Dict[str, str]
    regenerated_sections: List[str]
    overview_context: str

    def __iter__(self) -> Iterator[object]:
        return iter(
            (
                self.docs_files,
                self.module_pages,
                self.config_pages,
                self.module_nav_paths,
                self.config_nav_paths,
                self.configs_written,
                self.regenerated_sections,
                self.overview_context,
            )
        )


def _section_specs(language: str = "ru") -> List[SectionSpec]:
    return [
        SectionSpec(key=key, title=title, out_path=f"{key}.md")
        for key, title in get_section_titles(language).items()
    ]


def _dependencies_heading(language: str = "ru") -> str:
    return DEPENDENCIES_HEADING_EN if is_english(language) else DEPENDENCIES_HEADING


def _is_architecture_section(title: str, section_key: Optional[str] = None) -> bool:
    if section_key == "architecture":
        return True
    return title.strip().lower() in {"архитектура", "architecture"}


def _has_mermaid_parentheses(content: str) -> bool:
    return any("(" in block or ")" in block for block in MERMAID_BLOCK_RE.findall(content))


def _format_module_toc_line(item: NavItem) -> str:
    href = nav_item_doc_path(item)
    if href.startswith("modules/"):
        href = href[len("modules/") :]
    label = nav_item_label_path(item).replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")
    return f"- [{label}]({quote(href, safe='/')})"


def _extract_cached_intro(index_path: Path, list_heading: str) -> str:
    if not index_path.exists():
        return ""
    content = read_text_file(index_path)
    lines = content.splitlines()
    if lines and lines[0].lstrip().startswith("#"):
        content = "\n".join(lines[1:]).lstrip()
    candidate_headings = (list_heading, "## Список модулей", "## Modules List")
    indices = [content.find(h) for h in candidate_headings if content.find(h) != -1]
    if indices:
        content = content[: min(indices)]
    return content.strip()


async def generate_section(
    llm,
    llm_cache: Dict[str, str],
    title: str,
    context: str,
    language: str,
    section_key: Optional[str] = None,
) -> str:
    en = is_english(language)
    is_arch = _is_architecture_section(title, section_key)

    if en:
        prompt = (
            "You are an experienced technical writer. Generate a Markdown documentation section. "
            f"Language: {language}. Section: {title}. "
            "Use the provided context. Avoid fluff and include practical details."
        )
        if is_arch:
            prompt += (
                " Start the section with a Mermaid architecture diagram using a fenced block:\n"
                "```mermaid\n...\n```.\n"
                "The diagram must show the main components and data flows of the project. "
                "Use `-->` for edges. Do not use `>`. "
                "Parentheses `(` and `)` are strictly forbidden anywhere inside the Mermaid block. "
                "Use square brackets for node labels."
            )
    else:
        prompt = (
            "Ты опытный технический писатель. Сгенерируй раздел документации в Markdown. "
            f"Язык: {language}. Раздел: {title}. "
            "Используй предоставленный контекст. Избегай воды, дай практические детали."
        )
        if is_arch:
            prompt += (
                " В начале раздела обязательно вставь Mermaid-диаграмму архитектуры. "
                "Используй блок:\n```mermaid\n...\n```.\n"
                "Схема должна отражать основные компоненты и потоки данных проекта. "
                "Используй `-->` для связей. Запрещено использовать `>`. "
                "Внутри блока Mermaid запрещены круглые скобки `(` и `)` в любых строках. "
                "Для подписей используй квадратные скобки."
            )

    if section_key == "index":
        prompt += (
            " First explain the project purpose, then a quick start based only on supplied facts, "
            "architecture, modules, and configuration, in that order. Do not invent commands."
            if en else
            " Сначала опиши назначение проекта, затем быстрый старт только по известным фактам, "
            "архитектуру, модули и конфигурацию, в этом порядке. Не выдумывай команды."
        )

    messages = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": context},
    ]
    content = (await llm.chat(messages, cache=llm_cache)).strip()

    if is_arch and _has_mermaid_parentheses(content):
        fix_prompt = (
            "Rewrite the following Markdown section so that every ```mermaid``` block contains NO "
            "parentheses `(` or `)` anywhere inside it. Replace round node shapes or parenthetical "
            "labels with square brackets `[...]` or plain text. Preserve the rest of the section."
            if en
            else "Переформатируй следующий раздел Markdown так, чтобы внутри всех блоков ```mermaid``` "
            "не было ни одной круглой скобки `(` или `)`. Замени круглые скобки на квадратные `[...]` "
            "или обычный текст. Остальной текст раздела сохрани без изменений."
        )
        fix_messages = [
            {"role": "system", "content": fix_prompt},
            {"role": "user", "content": content},
        ]
        content = (await llm.chat(fix_messages, cache=llm_cache)).strip()

    _validate_mermaid_blocks(content, title, section_key=section_key)
    return strip_duplicate_heading(content, title)


def _validate_mermaid_blocks(
    content: str,
    title: str,
    section_key: Optional[str] = None,
) -> None:
    if not _is_architecture_section(title, section_key):
        return
    if _has_mermaid_parentheses(content):
        raise RuntimeError("Architecture Mermaid block contains parentheses")


async def generate_readme(
    llm,
    llm_cache: Dict[str, str],
    project_name: str,
    overview_context: str,
    language: str,
) -> str:
    if is_english(language):
        prompt = (
            f"Generate README.md for project {project_name}. "
            "Structure: Overview, Quick Start, Architecture (brief), Links to docs. "
            f"Keep the text concise and practical. Language: {language}"
        )
    else:
        prompt = (
            "Сформируй README.md для проекта. "
            "Структура: Обзор, Быстрый старт, Архитектура (кратко), Ссылки на docs. "
            "Текст должен быть кратким и полезным. Язык: " + language
        )
    messages = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": overview_context},
    ]
    return (await llm.chat(messages, cache=llm_cache)).strip()


def truncate_context(context: str, model: str, max_tokens: int) -> str:
    if count_tokens(context, model) <= max_tokens:
        return context
    chunks = chunk_text(context, model=model, max_tokens=max_tokens)
    return chunks[0]


def _render_dependencies_block(deps: List[str], language: str = "ru") -> str:
    empty_item = "- none" if is_english(language) else "- нет"
    deps_md = "\n".join([f"- {dep}" for dep in deps]) if deps else empty_item
    return f"{_dependencies_heading(language)}\n\n{deps_md}\n"


def _merge_dependencies_block(content: str, deps: List[str], language: str = "ru") -> str:
    heading = _dependencies_heading(language)
    block = _render_dependencies_block(deps, language=language)
    if not content.strip():
        title = get_section_titles(language)["dependencies"]
        return f"# {title}\n\n{block}"

    heading_idx = content.find(heading)
    if heading_idx == -1:
        alt_heading = DEPENDENCIES_HEADING if heading == DEPENDENCIES_HEADING_EN else DEPENDENCIES_HEADING_EN
        heading_idx = content.find(alt_heading)
        if heading_idx != -1:
            heading = alt_heading

    if heading_idx == -1:
        return f"{content.rstrip()}\n\n{block}"

    next_heading_idx = content.find("\n## ", heading_idx + len(heading))
    prefix = content[:heading_idx].rstrip()
    if next_heading_idx == -1:
        return f"{prefix}\n\n{block}"
    suffix = content[next_heading_idx:].lstrip("\n")
    return f"{prefix}\n\n{block}\n{suffix}"


async def summarize_chunk(
    llm,
    llm_cache: Dict[str, str],
    chunk: str,
    language: str,
    focus: str = "",
) -> str:
    if is_english(language):
        prompt = (
            "Compress the following context into a concise, informative summary. "
            "Preserve key entities, relationships, architectural decisions, and important names. "
            "Do not invent facts. "
        )
        if focus:
            prompt += f"Focus: {focus}. "
        prompt += f"Language: {language}"
    else:
        prompt = (
            "Сожми следующий контекст до краткого, но информативного конспекта. "
            "Сохрани ключевые сущности, связи, архитектурные решения и важные названия. "
            "Не добавляй фактов от себя. "
        )
        if focus:
            prompt += f"Фокус: {focus}. "
        prompt += "Язык: " + language
    messages = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": chunk},
    ]
    return (await llm.chat(messages, cache=llm_cache)).strip()


async def _gather_or_cancel(awaitables, label: str):
    tasks = [
        item if isinstance(item, asyncio.Task) else asyncio.create_task(item)
        for item in awaitables
    ]
    if not tasks:
        return []
    try:
        return await asyncio.gather(*tasks)
    except Exception as exc:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise RuntimeError(f"{label}: {exc}") from exc


async def build_hierarchical_context(
    llm,
    llm_cache: Dict[str, str],
    texts: List[str],
    max_tokens: int,
    language: str,
    label: str,
    focus: str = "",
) -> str:
    items = [t.strip() for t in texts if t and t.strip()]
    if not items:
        return ""
    joined = "\n\n".join(items)
    if count_tokens(joined, llm.model) <= max_tokens:
        return joined

    current = items
    max_rounds = 6
    for round_idx in range(1, max_rounds + 1):
        joined = "\n\n".join(current)
        if count_tokens(joined, llm.model) <= max_tokens:
            return joined

        chunks = chunk_text(joined, model=llm.model, max_tokens=max_tokens)
        print(f"[ai-docs] summarize chunks {label}: round {round_idx}, {len(chunks)} chunks")
        results = await _gather_or_cancel(
            [summarize_chunk(llm, llm_cache, chunk, language, focus) for chunk in chunks],
            f"summarize chunks {label}",
        )
        summaries: List[str] = [s for s in results if s]

        if not summaries:
            return truncate_context(joined, llm.model, max_tokens)

        new_joined = "\n\n".join(summaries)
        if count_tokens(new_joined, llm.model) >= count_tokens(joined, llm.model) and len(summaries) == 1:
            return truncate_context(new_joined, llm.model, max_tokens)
        current = summaries

    return truncate_context("\n\n".join(current), llm.model, max_tokens)


async def _build_domain_contexts(
    file_map: Dict[str, Dict],
    llm,
    llm_cache: Dict[str, str],
    input_budget: int,
    language: str,
    domains: Set[str],
) -> Dict[str, str]:
    domain_summaries: Dict[str, List[str]] = {}
    for domain in domains:
        summaries = [
            get_cached_text(m, "summary_path", "summary_text")
            for m in file_map.values()
            if domain in m.get("domains", [])
        ]
        summaries = [s for s in summaries if s]
        if summaries:
            domain_summaries[domain] = summaries

    domain_context_items = await _gather_or_cancel(
        [
            build_hierarchical_context(
                llm,
                llm_cache,
                summaries,
                input_budget,
                language,
                f"domain:{domain}",
                focus=DOMAIN_TITLES.get(domain, domain),
            )
            for domain, summaries in domain_summaries.items()
        ],
        "domain contexts",
    )
    return dict(zip(domain_summaries.keys(), domain_context_items))


def _render_paginated_index(
    title: str,
    list_heading: str,
    items: List[NavItem],
    format_page_body: Callable[[List[NavItem]], str],
    out_dir: str,
    language: str,
    intro: str = "",
    per_page: int = 100,
) -> Dict[str, str]:
    en = is_english(language)
    prev_label = "← Previous" if en else "← Предыдущая"
    next_label = "Next →" if en else "Следующая →"
    page_word = "page" if en else "страница"

    pages = [items[i : i + per_page] for i in range(0, len(items), per_page)]
    rendered: Dict[str, str] = {}
    for page_idx, page_items in enumerate(pages, start=1):
        nav_links: List[str] = []
        if page_idx > 1:
            prev_name = "index.md" if page_idx == 2 else f"page-{page_idx - 1}.md"
            nav_links.append(f"[{prev_label}]({prev_name})")
        if page_idx < len(pages):
            nav_links.append(f"[{next_label}](page-{page_idx + 1}.md)")
        nav_md = " · ".join(nav_links)

        header = f"# {title}\n" if page_idx == 1 else f"# {title} ({page_word} {page_idx})\n"
        body_parts: List[str] = []
        if page_idx == 1 and intro:
            body_parts.append(intro)
        if list_heading:
            body_parts.append(list_heading)
        body_parts.append(format_page_body(page_items))
        if nav_md:
            body_parts.append(f"\n{nav_md}\n")
        content = "\n\n".join(body_parts) + "\n"
        out_name = f"{out_dir}/index.md" if page_idx == 1 else f"{out_dir}/page-{page_idx}.md"
        rendered[out_name] = f"{header}\n{content}"
    return rendered


def _build_modules_section(
    file_map: Dict[str, Dict],
    docs_dir: Path,
    docs_files: Dict[str, str],
    llm,
    llm_cache: Dict[str, str],
    language: str,
    input_budget: int,
    section_sem: asyncio.Semaphore,
    is_forced: Callable[..., bool],
    source_url: Optional[str],
    regenerated_sections: List[str],
) -> Tuple[Dict[str, str], List[NavItem], Optional[asyncio.Task]]:
    module_pages: Dict[str, str] = {}
    module_nav_paths: List[NavItem] = []
    module_summaries: List[str] = []

    for path, meta in file_map.items():
        if is_test_path(path):
            continue
        summary_path = meta.get("module_summary_path")
        if not summary_path:
            continue
        module_rel_str = module_doc_path(path)
        module_title = Path(path).with_suffix("").as_posix()
        summary = get_cached_text(meta, "module_summary_path", "module_summary_text")
        citation = format_citation(path, source_url, language=language)
        module_pages[module_rel_str] = f"# {module_title}\n\n{citation}\n\n{summary}\n"
        module_nav_paths.append((module_rel_str, path))
        module_summaries.append(summary)

    if not module_summaries:
        return module_pages, module_nav_paths, None

    en = is_english(language)
    modules_title = "Modules" if en else "Модули"
    list_heading = "## Modules List" if en else "## Список модулей"
    sorted_modules = sorted(module_nav_paths, key=lambda item: nav_item_label_path(item).lower())
    modules_index_path = docs_dir / "modules" / "index.md"
    modules_intro_forced = is_forced("modules") or not modules_index_path.exists()

    async def build_modules_pages() -> None:
        if modules_intro_forced:
            print(f"[ai-docs] regen section: {modules_title}")
            modules_context = await build_hierarchical_context(
                llm,
                llm_cache,
                module_summaries,
                input_budget,
                language,
                "modules",
                focus=modules_title,
            )
            async with section_sem:
                intro = await generate_section(
                    llm,
                    llm_cache,
                    modules_title,
                    modules_context,
                    language,
                    section_key="modules",
                )
            regenerated_sections.append(modules_title)
        else:
            intro = _extract_cached_intro(modules_index_path, list_heading)

        paginated = _render_paginated_index(
            title=modules_title,
            list_heading=list_heading,
            items=sorted_modules,
            format_page_body=lambda page_items: "\n".join(_format_module_toc_line(item) for item in page_items),
            out_dir="modules",
            language=language,
            intro=intro,
        )
        docs_files.update(paginated)

    docs_files.update(module_pages)
    return module_pages, module_nav_paths, asyncio.create_task(build_modules_pages())


def _build_configs_section(
    file_map: Dict[str, Dict],
    docs_dir: Path,
    docs_files: Dict[str, str],
    language: str,
    is_forced: Callable[..., bool],
    source_url: Optional[str],
    regenerated_sections: List[str],
) -> Tuple[Dict[str, str], List[NavItem]]:
    config_pages: Dict[str, str] = {}
    config_nav_paths: List[NavItem] = []

    for path, meta in file_map.items():
        if meta.get("type") != "config":
            continue
        summary_path = meta.get("config_summary_path")
        if not summary_path:
            continue
        config_rel_str = config_doc_path(path)
        config_title = Path(path).as_posix()
        summary = get_cached_text(meta, "config_summary_path", "config_summary_text")
        citation = format_citation(path, source_url, language=language)
        config_pages[config_rel_str] = f"# {config_title}\n\n{citation}\n\n{summary}\n"
        config_nav_paths.append((config_rel_str, path))

    if not config_nav_paths:
        return config_pages, config_nav_paths

    en = is_english(language)
    configs_title = "Project Configuration" if en else "Конфигурация проекта"
    list_heading = "## Configs List" if en else "## Список конфигов"
    configs_index_path = docs_dir / "configs" / "index.md"
    if is_forced("configs") or not configs_index_path.exists():
        print(f"[ai-docs] regen section: {configs_title}")
        regenerated_sections.append(configs_title)

    page_size = 100
    sorted_configs = sorted(config_nav_paths, key=lambda item: nav_item_label_path(item).lower())
    if len(sorted_configs) > page_size:
        paginated = _render_paginated_index(
            title=configs_title,
            list_heading=list_heading,
            items=sorted_configs,
            format_page_body=lambda page_items: render_project_configs_index(page_items, language=language),
            out_dir="configs",
            language=language,
            per_page=page_size,
        )
        docs_files.update(paginated)
    else:
        docs_files["configs/index.md"] = (
            f"# {configs_title}\n\n{render_project_configs_index(config_nav_paths, language=language)}"
        )
    docs_files.update(config_pages)
    return config_pages, config_nav_paths


def _build_changes_section(
    added: Dict[str, Dict],
    modified: Dict[str, Dict],
    deleted: Dict[str, Dict],
    llm,
    llm_cache: Dict[str, str],
    language: str,
    input_budget: int,
    section_sem: asyncio.Semaphore,
) -> Tuple[Optional[asyncio.Task], str]:
    en = is_english(language)
    if not (added or modified or deleted):
        return None, ("No changes." if en else "Изменений нет.")

    changes_inputs = [
        get_cached_text(meta, "summary_path", "summary_text")
        for meta in {**added, **modified}.values()
        if meta.get("summary_path")
    ]
    changes_title = "Change Summary" if en else "Краткое резюме изменений"

    async def build_changes_summary() -> str:
        changes_context = await build_hierarchical_context(
            llm,
            llm_cache,
            changes_inputs,
            input_budget,
            language,
            "changes",
            focus=changes_title,
        )
        async with section_sem:
            return await generate_section(
                llm,
                llm_cache,
                changes_title,
                changes_context,
                language,
                section_key="changes",
            )

    return asyncio.create_task(build_changes_summary()), ""


async def build_sections(
    file_map: Dict[str, Dict],
    added: Dict[str, Dict],
    modified: Dict[str, Dict],
    deleted: Dict[str, Dict],
    docs_dir: Path,
    llm,
    llm_cache: Dict[str, str],
    language: str,
    threads: int,
    input_budget: int,
    force_sections: Optional[Set[str]] = None,
    source_url: Optional[str] = None,
    regen_all_threshold: int = 50,
) -> SectionsResult:
    en = is_english(language)
    section_titles = get_section_titles(language)
    force_sections = {item.strip().lower() for item in (force_sections or set()) if item.strip()}
    module_count = sum(
        1
        for path, meta in file_map.items()
        if meta.get("type") == "code" and not is_test_path(path)
    )
    if (added or modified or deleted) and module_count and module_count < regen_all_threshold:
        force_sections.add("all")
        print(f"[ai-docs] regen all: module_count={module_count} threshold={regen_all_threshold}")
    force_all = "all" in force_sections or "*" in force_sections

    def is_forced(*tokens: str) -> bool:
        if force_all:
            return True
        for token in tokens:
            token_norm = token.strip().lower()
            if token_norm and token_norm in force_sections:
                return True
        return False

    present_domains = {domain for meta in file_map.values() for domain in meta.get("domains", [])
                       if domain in DOMAIN_TITLES and get_cached_text(meta, "summary_path", "summary_text")}
    pending_domains = {domain for domain in present_domains
                       if is_forced(domain, DOMAIN_TITLES[domain], f"domain:{domain}", "domains", "configs")
                       or not (docs_dir / "configs" / f"{domain}.md").exists()}
    domain_contexts = await _build_domain_contexts(file_map, llm, llm_cache, input_budget, language, pending_domains)
    test_paths, test_commands = collect_test_info(file_map)

    all_summaries = [
        get_cached_text(m, "summary_path", "summary_text")
        for m in file_map.values()
        if m.get("summary_path")
    ]

    docs_files: Dict[str, str] = {}
    overview_title = "Project Overview" if en else "Обзор проекта"
    overview_path = docs_dir / "overview.md"
    overview_forced = is_forced("overview", "section:overview", "overview.md")
    should_regen_overview = overview_forced or force_all or not overview_path.exists()

    regenerated_sections: List[str] = []
    configs_written: Dict[str, str] = {}
    section_tasks: List[asyncio.Task] = []
    section_sem = asyncio.Semaphore(min(threads, 4) if threads > 1 else 1)

    def submit_section(
        out_path: str,
        title: str,
        context: str,
        section_key: Optional[str] = None,
    ) -> None:
        async def run_section() -> None:
            print(f"[ai-docs] regen section: {title}")
            async with section_sem:
                content = await generate_section(
                    llm,
                    llm_cache,
                    title,
                    context,
                    language,
                    section_key=section_key,
                )
            if section_key == "index":
                changes_label = "Changes" if en else "Изменения"
                content += f"\n\n[{changes_label}](changes.md)"
            docs_files[out_path] = f"# {title}\n\n{content}\n"
            regenerated_sections.append(title)

        section_tasks.append(asyncio.create_task(run_section()))

    pending_sections: List[SectionSpec] = []
    for spec in _section_specs(language):
        section_path = docs_dir / spec.out_path
        forced = is_forced(spec.key, spec.title, f"section:{spec.key}", f"section:{spec.title}")
        if forced or not section_path.exists():
            if spec.key == "testing":
                print(f"[ai-docs] regen section: {spec.title}")
                testing_md = render_testing_section(test_paths, test_commands, language=language)
                docs_files[spec.out_path] = f"# {spec.title}\n\n{testing_md}\n"
                regenerated_sections.append(spec.title)
                continue
            pending_sections.append(spec)

    index_title = "Project Documentation" if en else "Документация проекта"
    index_path = docs_dir / "index.md"
    pending_index = is_forced("index", "docs", "documentation") or not index_path.exists()

    base_context = ""
    if should_regen_overview or pending_sections or pending_index:
        base_context = await build_hierarchical_context(
            llm,
            llm_cache,
            all_summaries,
            input_budget,
            language,
            "project",
        )

    if should_regen_overview:
        print("[ai-docs] regen section: overview")
        overview_context = base_context
        docs_files["overview.md"] = f"# {overview_title}\n\n{overview_context}\n"
    else:
        print("[ai-docs] skip section: overview (cached)")
        overview_text = read_text_file(overview_path)
        overview_lines = overview_text.splitlines()
        if overview_lines and overview_lines[0].lstrip().startswith("#"):
            overview_context = "\n".join(overview_lines[1:]).lstrip()
        else:
            overview_context = overview_text.strip()
        docs_files["overview.md"] = overview_text if overview_text.endswith("\n") else overview_text + "\n"

    for spec in pending_sections:
        submit_section(spec.out_path, spec.title, base_context, section_key=spec.key)

    for domain, title in DOMAIN_TITLES.items():
        if domain not in present_domains:
            continue
        filename = f"{domain}.md"
        if domain in pending_domains:
            submit_section(f"configs/{filename}", title, domain_contexts[domain], section_key=domain)
        configs_written[domain] = filename

    if pending_index:
        submit_section("index.md", index_title, base_context, section_key="index")
    else:
        index_content = read_text_file(index_path)
        if "(changes.md)" not in index_content:
            changes_label = "Changes" if en else "Изменения"
            docs_files["index.md"] = index_content.rstrip() + f"\n\n[{changes_label}](changes.md)\n"

    module_pages, module_nav_paths, modules_task = _build_modules_section(
        file_map=file_map,
        docs_dir=docs_dir,
        docs_files=docs_files,
        llm=llm,
        llm_cache=llm_cache,
        language=language,
        input_budget=input_budget,
        section_sem=section_sem,
        is_forced=is_forced,
        source_url=source_url,
        regenerated_sections=regenerated_sections,
    )
    if modules_task is not None:
        section_tasks.append(modules_task)

    config_pages, config_nav_paths = _build_configs_section(
        file_map=file_map,
        docs_dir=docs_dir,
        docs_files=docs_files,
        language=language,
        is_forced=is_forced,
        source_url=source_url,
        regenerated_sections=regenerated_sections,
    )

    changes_summary_task, changes_summary = _build_changes_section(
        added=added,
        modified=modified,
        deleted=deleted,
        llm=llm,
        llm_cache=llm_cache,
        language=language,
        input_budget=input_budget,
        section_sem=section_sem,
    )
    if changes_summary_task is not None:
        section_tasks.append(changes_summary_task)

    if section_tasks:
        await _gather_or_cancel(section_tasks, "section tasks")
    if changes_summary_task is not None:
        changes_summary = changes_summary_task.result()

    configs_dir = docs_dir / "configs"
    if configs_dir.exists():
        for domain in DOMAIN_TITLES.keys():
            if domain not in present_domains:
                stale_path = configs_dir / f"{domain}.md"
                if stale_path.exists():
                    stale_path.unlink()

    deps = collect_dependencies(file_map)
    dependencies_content = docs_files.get("dependencies.md")
    dependencies_path = docs_dir / "dependencies.md"
    if dependencies_content is not None or dependencies_path.exists() or deps:
        if dependencies_content is None:
            if dependencies_path.exists():
                dependencies_content = read_text_file(dependencies_path)
            else:
                dependencies_content = f"# {section_titles['dependencies']}\n\n"
        docs_files["dependencies.md"] = _merge_dependencies_block(
            dependencies_content,
            deps,
            language=language,
        )

    glossary_title = section_titles["glossary"]
    if "glossary.md" not in docs_files and not (docs_dir / "glossary.md").exists():
        docs_files["glossary.md"] = f"# {glossary_title}\n\n- TBD\n"
        regenerated_sections.append(glossary_title)

    docs_files["changes.md"] = format_changes_md(
        added,
        modified,
        deleted,
        regenerated_sections,
        changes_summary,
        language=language,
    )

    return SectionsResult(
        docs_files=docs_files,
        module_pages=module_pages,
        config_pages=config_pages,
        module_nav_paths=module_nav_paths,
        config_nav_paths=config_nav_paths,
        configs_written=configs_written,
        regenerated_sections=regenerated_sections,
        overview_context=overview_context,
    )
