import asyncio
from pathlib import Path
from typing import Dict, List, Optional, Tuple, TypedDict

from .generator_shared import first_paragraph, is_english
from .prompts import CONFIG_TAG, MODULE_TAG, OVERVIEW_TAG, PromptStore, active as _prompts
from .tokenizer import chunk_text
from .utils import ensure_dir, sha256_text


MAX_SUMMARY_CHUNK_TOKENS = 6000
MIN_SUMMARY_CHUNK_TOKENS = 256


class SummaryOutputs(TypedDict, total=False):
    summary: str
    module_summary: str
    config_summary: str


def _empty_file_outputs(
    file_type: str,
    include_module_summary: bool,
    include_config_summary: bool,
    language: str = "ru",
) -> SummaryOutputs:
    outputs: SummaryOutputs = {}
    is_en = is_english(language)
    if include_config_summary and file_type == "config":
        if is_en:
            outputs["config_summary"] = "Empty file: no sections, keys, or parameters are defined."
            outputs["summary"] = "Empty configuration file with no defined parameters."
        else:
            outputs["config_summary"] = "Файл пустой: секции, ключи и параметры не определены."
            outputs["summary"] = "Пустой конфигурационный файл без заданных параметров."
        return outputs
    if include_module_summary:
        if is_en:
            outputs["module_summary"] = "Empty file: no public functions, classes, or module logic are defined."
            outputs["summary"] = "Empty file with no executable content."
        else:
            outputs["module_summary"] = "Файл пустой: публичные функции, классы и модульная логика не определены."
            outputs["summary"] = "Пустой файл без исполняемого содержимого."
        return outputs
    outputs["summary"] = "Empty file with no content." if is_en else "Пустой файл без содержимого."
    return outputs


def _needs_doxygen_fix(text: str) -> bool:
    if "```" in text:
        return True
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            return True
        if stripped != "---" and stripped.startswith(("- ", "* ", "•")):
            return True
        dot_idx = stripped.find(".")
        if dot_idx > 0 and stripped[:dot_idx].isdigit():
            return True
    lowered = text.lower()
    noisy_markers = [
        "основные функции",
        "основные возможности",
        "обработка ошибок",
        "интеграции",
        "ключевые структуры данных:",
        "main functions",
        "key features",
        "key data structures:",
        "##",
    ]
    return any(marker in lowered for marker in noisy_markers)


def _prompt_store(prompt_store: Optional[PromptStore]) -> PromptStore:
    return prompt_store or _prompts()


async def _normalize_module_summary(
    summary: str,
    llm_client,
    llm_cache: Dict[str, str],
    prompt_store: Optional[PromptStore] = None,
    language: str = "ru",
) -> str:
    if not _needs_doxygen_fix(summary):
        return summary
    messages = [
        {"role": "system", "content": _prompt_store(prompt_store).module_summary_reformat(language=language)},
        {"role": "user", "content": summary},
    ]
    return (await llm_client.chat(messages, cache=llm_cache)).strip()


async def _normalize_config_summary(
    summary: str,
    llm_client,
    llm_cache: Dict[str, str],
    prompt_store: Optional[PromptStore] = None,
    language: str = "ru",
) -> str:
    if not _needs_doxygen_fix(summary):
        return _format_config_blocks(summary)
    messages = [
        {"role": "system", "content": _prompt_store(prompt_store).config_summary_reformat(language=language)},
        {"role": "user", "content": summary},
    ]
    return _format_config_blocks((await llm_client.chat(messages, cache=llm_cache)).strip())


def _format_config_blocks(text: str) -> str:
    lines = [line.rstrip() for line in text.strip().splitlines() if line.strip()]
    if not lines:
        return text.strip()
    output: List[str] = []
    i = 0
    headers = {"Секции и ключи", "Важные параметры", "Sections and keys", "Important parameters"}
    while i < len(lines):
        line = lines[i].strip()
        if line in headers:
            entries: List[str] = []
            i += 1
            while i < len(lines) and lines[i].strip() not in headers:
                entries.append(lines[i].strip())
                i += 1
            output.append(line)
            if entries:
                output.append("<br>\n".join(entries))
            continue
        output.append(line)
        i += 1
    return "\n\n".join(output).strip()


def _strip_fenced_markdown(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 2 and lines[0].startswith("```") and lines[-1].strip() == "```":
            return "\n".join(lines[1:-1]).strip()
    return text


def _extract_tagged_block(text: str, tag: str) -> str:
    start = f"<{tag}>"
    end = f"</{tag}>"
    start_idx = text.find(start)
    end_idx = text.find(end)
    if start_idx == -1 or end_idx == -1 or end_idx < start_idx:
        return ""
    start_idx += len(start)
    return text[start_idx:end_idx].strip()


def _require_tagged_block(text: str, tag: str) -> str:
    value = _extract_tagged_block(text, tag)
    if not value:
        raise RuntimeError(f"LLM response missing required <{tag}> block")
    return value


def _build_summary_messages(
    prompt: str,
    content: str,
    embed_prompt_in_user: bool = False,
) -> List[Dict[str, str]]:
    if embed_prompt_in_user:
        user_content = (
            f"{prompt}\n\n"
            "Ниже приведено полное содержимое файла. Даже если файл короткий или не содержит "
            "функций и классов, обязательно опиши его назначение и строго соблюдай требуемые XML-теги:\n"
            f"<file_content>\n{content}\n</file_content>"
        )
    else:
        user_content = content
    return [
        {"role": "system", "content": prompt},
        {"role": "user", "content": user_content},
    ]


async def _request_summary(
    prompt: str,
    content: str,
    llm_client,
    llm_cache: Dict[str, str],
    embed_prompt_in_user: bool = False,
) -> str:
    messages = _build_summary_messages(prompt, content, embed_prompt_in_user=embed_prompt_in_user)
    return _strip_fenced_markdown((await llm_client.chat(messages, cache=llm_cache)).strip())


async def _summarize_chunks(
    content: str,
    prompt: str,
    combine_prompt: str,
    llm_client,
    llm_cache: Dict[str, str],
    model: str,
    max_tokens: int,
    embed_prompt_in_user: bool = False,
) -> str:
    chunks = chunk_text(content, model=model, max_tokens=max_tokens)
    if not chunks:
        return ""

    partials = await asyncio.gather(
        *(
            _request_summary(
                prompt,
                chunk,
                llm_client,
                llm_cache,
                embed_prompt_in_user=embed_prompt_in_user,
            )
            for chunk in chunks
        )
    )
    partials = [item for item in partials if item]
    if not partials:
        return ""
    if len(partials) == 1:
        return partials[0]
    combined = "\n\n".join(partials)
    return await _request_summary(
        combine_prompt,
        combined,
        llm_client,
        llm_cache,
        embed_prompt_in_user=embed_prompt_in_user,
    )


def _summary_chunk_tokens(llm_client) -> int:
    context_limit = int(getattr(llm_client, "context_limit", 8192))
    max_response_tokens = int(getattr(llm_client, "max_tokens", 1200))
    budget = context_limit - max_response_tokens - 200
    return max(MIN_SUMMARY_CHUNK_TOKENS, min(MAX_SUMMARY_CHUNK_TOKENS, budget))


async def _evict_single_chunk_cache(
    content: str,
    prompt: str,
    llm_client,
    llm_cache: Optional[Dict[str, str]],
    model: str,
    max_tokens: int,
    embed_prompt_in_user: bool,
) -> None:
    evict = getattr(llm_client, "evict_cache", None)
    if not callable(evict) or llm_cache is None:
        return
    chunks = chunk_text(content, model=model, max_tokens=max_tokens)
    if len(chunks) == 1:
        await evict(
            _build_summary_messages(prompt, chunks[0], embed_prompt_in_user=embed_prompt_in_user),
            llm_cache,
        )


async def _summarize_structured_chunks(
    content: str,
    prompt: str,
    combine_prompt: str,
    detail_tag: str,
    llm_client,
    llm_cache: Dict[str, str],
    model: str,
) -> Tuple[str, str]:
    max_tokens = _summary_chunk_tokens(llm_client)
    response = await _summarize_chunks(
        content,
        prompt,
        combine_prompt,
        llm_client,
        llm_cache,
        model,
        max_tokens,
    )
    overview_summary = _extract_tagged_block(response, OVERVIEW_TAG)
    detailed_summary = _extract_tagged_block(response, detail_tag)
    if not overview_summary or not detailed_summary:
        await _evict_single_chunk_cache(
            content, prompt, llm_client, llm_cache, model, max_tokens, embed_prompt_in_user=False
        )
        response = await _summarize_chunks(
            content,
            prompt,
            combine_prompt,
            llm_client,
            llm_cache,
            model,
            max_tokens,
            embed_prompt_in_user=True,
        )
        overview_summary = _extract_tagged_block(response, OVERVIEW_TAG)
        detailed_summary = _extract_tagged_block(response, detail_tag)
        if not overview_summary or not detailed_summary:
            await _evict_single_chunk_cache(
                content, prompt, llm_client, llm_cache, model, max_tokens, embed_prompt_in_user=True
            )
            overview_summary = _require_tagged_block(response, OVERVIEW_TAG)
            detailed_summary = _require_tagged_block(response, detail_tag)
    return overview_summary, detailed_summary


def _summary_prompt(
    file_type: str,
    domains: List[str],
    prompt_store: Optional[PromptStore],
    language: str = "ru",
) -> str:
    base = _prompt_store(prompt_store).summary(language=language)
    if file_type == "infra" or domains:
        if is_english(language):
            return base + "\nThis file belongs to infrastructure: " + ", ".join(domains)
        return base + "\nФайл относится к инфраструктуре: " + ", ".join(domains)
    return base


async def summarize_file_outputs(
    content: str,
    file_type: str,
    domains: List[str],
    llm_client,
    llm_cache: Dict[str, str],
    model: str,
    include_module_summary: bool = False,
    include_config_summary: bool = False,
    prompt_store: Optional[PromptStore] = None,
    language: str = "ru",
) -> SummaryOutputs:
    outputs: SummaryOutputs = {}

    if not content.strip():
        return _empty_file_outputs(
            file_type,
            include_module_summary,
            include_config_summary,
            language=language,
        )

    if include_config_summary and file_type == "config":
        overview_summary, config_summary = await _summarize_structured_chunks(
            content,
            _prompt_store(prompt_store).config_summary_bundle(language=language),
            _prompt_store(prompt_store).config_summary_bundle_combine(language=language),
            CONFIG_TAG,
            llm_client,
            llm_cache,
            model,
        )
        config_summary = await _normalize_config_summary(
            config_summary,
            llm_client,
            llm_cache,
            prompt_store,
            language=language,
        )
        outputs["config_summary"] = config_summary
        outputs["summary"] = overview_summary or first_paragraph(config_summary) or config_summary
        return outputs

    if include_module_summary:
        overview_summary, module_summary = await _summarize_structured_chunks(
            content,
            _prompt_store(prompt_store).module_summary_bundle(language=language),
            _prompt_store(prompt_store).module_summary_bundle_combine(language=language),
            MODULE_TAG,
            llm_client,
            llm_cache,
            model,
        )
        module_summary = await _normalize_module_summary(
            module_summary,
            llm_client,
            llm_cache,
            prompt_store,
            language=language,
        )
        outputs["module_summary"] = module_summary
        outputs["summary"] = overview_summary or first_paragraph(module_summary) or module_summary
        return outputs

    outputs["summary"] = await _summarize_chunks(
        content,
        _summary_prompt(file_type, domains, prompt_store, language=language),
        _prompt_store(prompt_store).summary_combine(language=language),
        llm_client,
        llm_cache,
        model,
        _summary_chunk_tokens(llm_client),
    )
    return outputs


async def summarize_file(
    content: str,
    file_type: str,
    domains: List[str],
    llm_client,
    llm_cache: Dict[str, str],
    model: str,
    detailed: bool = False,
    prompt_store: Optional[PromptStore] = None,
    language: str = "ru",
) -> str:
    outputs = await summarize_file_outputs(
        content,
        file_type,
        domains,
        llm_client,
        llm_cache,
        model,
        include_module_summary=detailed and file_type != "config",
        include_config_summary=detailed and file_type == "config",
        prompt_store=prompt_store,
        language=language,
    )
    if detailed and file_type == "config":
        return outputs.get("config_summary", "")
    if detailed:
        return outputs.get("module_summary", "")
    return outputs.get("summary", "")


def write_summary(summary_dir: Path, rel_path: str, summary: str) -> Path:
    ensure_dir(summary_dir)
    safe_name = "".join(c if c.isalnum() else "_" for c in rel_path).strip("_")
    suffix = sha256_text(f"{rel_path}\0{summary}")[:12]
    out_path = summary_dir / f"{safe_name}_{suffix}.md"
    out_path.write_text(summary, encoding="utf-8")
    return out_path
