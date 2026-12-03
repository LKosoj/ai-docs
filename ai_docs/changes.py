from typing import Dict, List


def format_changes_md(
    added: Dict,
    modified: Dict,
    deleted: Dict,
    regenerated_sections: List[str],
    summary: str,
    language: str = "ru",
) -> str:
    is_en = language.strip().lower().startswith("en")
    empty_item = "- none" if is_en else "- нет"

    def _fmt_list(title: str, items: Dict) -> str:
        if not items:
            return f"## {title}\n\n{empty_item}\n"
        lines = "\n".join([f"- {path}" for path in sorted(items.keys())])
        return f"## {title}\n\n{lines}\n"

    if is_en:
        md = "# Changes since last generation\n\n"
        md += _fmt_list("Added files", added)
        md += _fmt_list("Modified files", modified)
        md += _fmt_list("Deleted files", deleted)
        md += "## Regenerated sections\n\n"
    else:
        md = "# Изменения с последней генерации\n\n"
        md += _fmt_list("Добавленные файлы", added)
        md += _fmt_list("Изменённые файлы", modified)
        md += _fmt_list("Удалённые файлы", deleted)
        md += "## Перегенерированные разделы\n\n"

    if regenerated_sections:
        md += "\n".join([f"- {name}" for name in regenerated_sections]) + "\n"
    else:
        md += f"{empty_item}\n"

    summary_heading = "Summary" if is_en else "Краткое резюме"
    md += f"\n## {summary_heading}\n\n"
    md += summary.strip() + "\n"
    return md

