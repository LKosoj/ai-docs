"""Centralized prompt templates with optional user overrides from .ai-docs.yaml.

Each prompt is identified by a stable key. Users can override any subset of
prompts by adding a `prompts:` section to `.ai-docs.yaml`:

    prompts:
      summary: |
        Your custom summary prompt here.
      module_summary: |
        Your custom module summary prompt here.

Unknown keys are ignored. Missing keys fall back to built-in defaults.
"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, Optional

from .config import load_prompt_overrides as _load_prompt_overrides


OVERVIEW_TAG = "overview_summary"
MODULE_TAG = "module_summary"
CONFIG_TAG = "config_summary"


_DEFAULTS: Dict[str, str] = {
    "summary": (
        "Ты эксперт по технической документации. Сформируй краткое, но информативное "
        "описание файла для включения в документацию.\n"
        "Укажи назначение, ключевые сущности и важные настройки. "
        "Если файл конфигурационный — перечисли ключевые параметры/секции.\n"
        "Ответ строго в Markdown, без заголовка. "
        "Не используй блоки кода и не оборачивай текст в ```markdown."
    ),
    "summary_combine": (
        "Собери единое краткое резюме для документации на основе частей ниже.\n"
        "Сохрани только важные сущности, назначение файла и существенные настройки.\n"
        "Ответ в Markdown, без заголовка и без блоков кода."
    ),
    "module_summary": (
        "Ты технический писатель. Сформируй документацию модуля в стиле Doxygen.\n"
        "Сначала дай краткое верхнеуровневое описание модуля (2–4 предложения).\n"
        "Затем, если есть важные структуры данных/типы, добавь блок:\n"
        "Ключевые структуры данных\n"
        "<имя> — <краткое описание>\n\n"
        "Далее перечисли функции/процедуры и классы строго в Doxygen‑формате.\n"
        "Для функций/процедур используй формат:\n\n"
        "<сигнатура>\n"
        "<краткое назначение одной строкой>\n"
        "Аргументы\n"
        "<имя> — <описание>\n"
        "Возвращает\n"
        "<описание>\n"
        "Исключения\n"
        "<описание>\n\n"
        "Для классов используй формат:\n"
        "class <имя>\n"
        "<краткое назначение одной строкой>\n"
        "Поля\n"
        "<имя> — <описание>\n"
        "Методы\n"
        "<сигнатура> — <краткое назначение>\n\n"
        "Если аргументов/возвращаемого значения/исключений/полей нет — "
        "соответствующий блок пропускай.\n"
        "Разделяй сущности строкой из трёх дефисов: `---`.\n"
        "Не используй заголовки Markdown, списки, подзаголовки вроде \"Основные функции\".\n"
        "Ответ строго в Markdown, без заголовка документа, сохраняя последовательность блоков."
    ),
    "module_summary_reformat": (
        "Переформатируй текст в строгий Doxygen‑стиль для модуля.\n"
        "Требования:\n"
        "- Без заголовков Markdown, без списков, без блоков кода.\n"
        "- Структура: краткое описание модуля; затем (если есть) \"Ключевые структуры данных\" "
        "с линиями \"<имя> — <описание>\".\n"
        "- Далее только сущности (функции/процедуры/классы) в формате:\n"
        "<сигнатура>\n"
        "<краткое назначение одной строкой>\n"
        "Аргументы\n"
        "<имя> — <описание>\n"
        "Возвращает\n"
        "<описание>\n"
        "Исключения\n"
        "<описание>\n"
        "Для классов:\n"
        "class <имя>\n"
        "<краткое назначение одной строкой>\n"
        "Поля\n"
        "<имя> — <описание>\n"
        "Методы\n"
        "<сигнатура> — <краткое назначение>\n\n"
        "Если блок пустой — не выводи его. Между сущностями ставь строку `---`.\n"
        "Ответ строго в Markdown без заголовка документа."
    ),
    "config_summary": (
        "Ты технический писатель. Сформируй описание конфигурационного файла в универсальном стиле.\n"
        "Сначала дай краткое описание файла (2–4 предложения).\n"
        "Затем блок:\n"
        "Секции и ключи\n"
        "<секция/ключ> — <описание>\n\n"
        "Далее (если есть важные параметры) добавь блок:\n"
        "Важные параметры\n"
        "<параметр> — <описание>\n\n"
        "Не используй заголовки Markdown, списки, нумерацию и блоки кода.\n"
        "Ответ строго в Markdown без заголовка документа, соблюдай указанные блоки."
    ),
    "config_summary_reformat": (
        "Переформатируй текст в универсальный конфиг-стиль.\n"
        "Требования:\n"
        "- Без заголовков Markdown, списков, нумерации и блоков кода.\n"
        "- Структура: краткое описание файла; затем блок \"Секции и ключи\" с линиями "
        "\"<секция/ключ> — <описание>\".\n"
        "- Далее (если есть) блок \"Важные параметры\" с линиями \"<параметр> — <описание>\".\n"
        "Если блок пустой — не выводи его.\n"
        "Ответ строго в Markdown без заголовка документа."
    ),
}


_DEFAULTS_EN: Dict[str, str] = {
    "summary": (
        "You are a technical documentation expert. Write a concise, informative "
        "description of the file for inclusion in the documentation.\n"
        "State its purpose, key entities, and important settings. "
        "If it is a configuration file, list the key parameters/sections.\n"
        "Respond strictly in Markdown without a title heading. "
        "Do not use code blocks and do not wrap the response in ```markdown."
    ),
    "summary_combine": (
        "Combine the parts below into a single concise summary for documentation.\n"
        "Keep only the important entities, file purpose, and essential settings.\n"
        "Respond in Markdown without a heading and without code blocks."
    ),
    "module_summary": (
        "You are a technical writer. Produce module documentation in Doxygen style.\n"
        "First, give a brief high-level description of the module (2-4 sentences).\n"
        "Then, if there are important data structures/types, add a block:\n"
        "Key data structures\n"
        "<name> — <short description>\n\n"
        "Next, list functions/procedures and classes strictly in Doxygen format.\n"
        "For functions/procedures use the format:\n\n"
        "<signature>\n"
        "<one-line summary>\n"
        "Arguments\n"
        "<name> — <description>\n"
        "Returns\n"
        "<description>\n"
        "Exceptions\n"
        "<description>\n\n"
        "For classes use the format:\n"
        "class <name>\n"
        "<one-line summary>\n"
        "Fields\n"
        "<name> — <description>\n"
        "Methods\n"
        "<signature> — <short description>\n\n"
        "If there are no arguments/return value/exceptions/fields, omit the corresponding block.\n"
        "Separate entities with a line of three hyphens: `---`.\n"
        "Do not use Markdown headings, lists, or subheadings like \"Main functions\".\n"
        "Respond strictly in Markdown without a document title, preserving the block order."
    ),
    "module_summary_reformat": (
        "Reformat the text into strict Doxygen style for a module.\n"
        "Requirements:\n"
        "- No Markdown headings, no lists, no code blocks.\n"
        "- Structure: brief module description; then (if present) \"Key data structures\" "
        "with lines \"<name> — <description>\".\n"
        "- Then only entities (functions/procedures/classes) in the format:\n"
        "<signature>\n"
        "<one-line summary>\n"
        "Arguments\n"
        "<name> — <description>\n"
        "Returns\n"
        "<description>\n"
        "Exceptions\n"
        "<description>\n"
        "For classes:\n"
        "class <name>\n"
        "<one-line summary>\n"
        "Fields\n"
        "<name> — <description>\n"
        "Methods\n"
        "<signature> — <short description>\n\n"
        "If a block is empty, omit it. Place a `---` line between entities.\n"
        "Respond strictly in Markdown without a document title."
    ),
    "config_summary": (
        "You are a technical writer. Describe the configuration file in a uniform style.\n"
        "First, give a brief description of the file (2-4 sentences).\n"
        "Then add the block:\n"
        "Sections and keys\n"
        "<section/key> — <description>\n\n"
        "Next (if there are important parameters) add the block:\n"
        "Important parameters\n"
        "<parameter> — <description>\n\n"
        "Do not use Markdown headings, bullet lists, numbered lists, or code blocks.\n"
        "Respond strictly in Markdown without a document title, following the blocks above."
    ),
    "config_summary_reformat": (
        "Reformat the text into the uniform config style.\n"
        "Requirements:\n"
        "- No Markdown headings, bullet lists, numbered lists, or code blocks.\n"
        "- Structure: brief file description; then the block \"Sections and keys\" with lines "
        "\"<section/key> — <description>\".\n"
        "- Then (if present) the block \"Important parameters\" with lines \"<parameter> — <description>\".\n"
        "If a block is empty, omit it.\n"
        "Respond strictly in Markdown without a document title."
    ),
}


def _is_english(language: str) -> bool:
    return language.strip().lower().startswith("en")


def _bundle_module_prompt(module_prompt: str, language: str = "ru") -> str:
    if _is_english(language):
        return (
            "You are a technical writer. Return the response strictly in the format:\n"
            f"<{OVERVIEW_TAG}>\n"
            "Brief module summary for overview sections, 2-4 sentences.\n"
            f"</{OVERVIEW_TAG}>\n"
            f"<{MODULE_TAG}>\n"
            f"{module_prompt}\n"
            f"</{MODULE_TAG}>\n\n"
            "Do not add any text outside these tags."
        )
    return (
        "Ты технический писатель. Верни ответ строго в формате:\n"
        f"<{OVERVIEW_TAG}>\n"
        "Краткое резюме модуля для overview-разделов, 2–4 предложения.\n"
        f"</{OVERVIEW_TAG}>\n"
        f"<{MODULE_TAG}>\n"
        f"{module_prompt}\n"
        f"</{MODULE_TAG}>\n\n"
        "Не добавляй никакого текста вне этих тегов."
    )


def _bundle_module_combine(language: str = "ru") -> str:
    if _is_english(language):
        return (
            "Combine the parts below into the final response strictly in the format:\n"
            f"<{OVERVIEW_TAG}>\n"
            "Brief module summary for overview sections, 2-4 sentences.\n"
            f"</{OVERVIEW_TAG}>\n"
            f"<{MODULE_TAG}>\n"
            "Final module documentation in strict Doxygen style.\n"
            f"</{MODULE_TAG}>\n\n"
            "Do not add any text outside these tags."
        )
    return (
        "На основе частей ниже собери итоговый ответ строго в формате:\n"
        f"<{OVERVIEW_TAG}>\n"
        "Краткое резюме модуля для overview-разделов, 2–4 предложения.\n"
        f"</{OVERVIEW_TAG}>\n"
        f"<{MODULE_TAG}>\n"
        "Итоговая документация модуля в строгом Doxygen‑стиле.\n"
        f"</{MODULE_TAG}>\n\n"
        "Не добавляй никакого текста вне этих тегов."
    )


def _bundle_config_prompt(config_prompt: str, language: str = "ru") -> str:
    if _is_english(language):
        return (
            "You are a technical writer. Return the response strictly in the format:\n"
            f"<{OVERVIEW_TAG}>\n"
            "Brief configuration file summary for overview sections, 2-4 sentences.\n"
            f"</{OVERVIEW_TAG}>\n"
            f"<{CONFIG_TAG}>\n"
            f"{config_prompt}\n"
            f"</{CONFIG_TAG}>\n\n"
            "Do not add any text outside these tags."
        )
    return (
        "Ты технический писатель. Верни ответ строго в формате:\n"
        f"<{OVERVIEW_TAG}>\n"
        "Краткое резюме конфигурационного файла для overview-разделов, 2–4 предложения.\n"
        f"</{OVERVIEW_TAG}>\n"
        f"<{CONFIG_TAG}>\n"
        f"{config_prompt}\n"
        f"</{CONFIG_TAG}>\n\n"
        "Не добавляй никакого текста вне этих тегов."
    )


def _bundle_config_combine(language: str = "ru") -> str:
    if _is_english(language):
        return (
            "Combine the parts below into the final response strictly in the format:\n"
            f"<{OVERVIEW_TAG}>\n"
            "Brief configuration file summary for overview sections, 2-4 sentences.\n"
            f"</{OVERVIEW_TAG}>\n"
            f"<{CONFIG_TAG}>\n"
            "Final configuration file description in uniform style.\n"
            f"</{CONFIG_TAG}>\n\n"
            "Do not add any text outside these tags."
        )
    return (
        "На основе частей ниже собери итоговый ответ строго в формате:\n"
        f"<{OVERVIEW_TAG}>\n"
        "Краткое резюме конфигурационного файла для overview-разделов, 2–4 предложения.\n"
        f"</{OVERVIEW_TAG}>\n"
        f"<{CONFIG_TAG}>\n"
        "Итоговое описание конфигурационного файла в универсальном стиле.\n"
        f"</{CONFIG_TAG}>\n\n"
        "Не добавляй никакого текста вне этих тегов."
    )


class PromptStore:
    def __init__(self, overrides: Optional[Dict[str, str]] = None):
        self._overrides = overrides or {}

    def get(self, key: str, language: str = "ru") -> str:
        if key in self._overrides:
            return self._overrides[key]
        if key not in _DEFAULTS:
            raise KeyError(f"Unknown prompt key: {key!r}")
        if _is_english(language):
            return _DEFAULTS_EN[key]
        return _DEFAULTS[key]

    # Convenience accessors used by summary.py (bundled/reformat variants are
    # computed from the base prompts so user overrides propagate consistently).
    def summary(self, language: str = "ru") -> str:
        return self.get("summary", language=language)

    def summary_combine(self, language: str = "ru") -> str:
        return self.get("summary_combine", language=language)

    def module_summary_bundle(self, language: str = "ru") -> str:
        return _bundle_module_prompt(self.get("module_summary", language=language), language=language)

    def module_summary_bundle_combine(self, language: str = "ru") -> str:
        return _bundle_module_combine(language=language)

    def module_summary_reformat(self, language: str = "ru") -> str:
        return self.get("module_summary_reformat", language=language)

    def config_summary_bundle(self, language: str = "ru") -> str:
        return _bundle_config_prompt(self.get("config_summary", language=language), language=language)

    def config_summary_bundle_combine(self, language: str = "ru") -> str:
        return _bundle_config_combine(language=language)

    def config_summary_reformat(self, language: str = "ru") -> str:
        return self.get("config_summary_reformat", language=language)


def load_prompt_overrides(root: Path) -> Dict[str, str]:
    """Read the `prompts:` section from .ai-docs.yaml, if present."""
    return _load_prompt_overrides(root)


_active_store: PromptStore = PromptStore()


def configure(overrides: Optional[Dict[str, str]] = None) -> None:
    """Install the active prompt store for the current process."""
    global _active_store
    _active_store = PromptStore(overrides or {})


def active() -> PromptStore:
    return _active_store


__all__ = [
    "PromptStore",
    "configure",
    "active",
    "load_prompt_overrides",
    "OVERVIEW_TAG",
    "MODULE_TAG",
    "CONFIG_TAG",
]
