from pathlib import Path
import time
from typing import Dict, List, Optional

import yaml

from .generator_shared import (
    DOMAIN_TITLES,
    NavItem,
    is_english,
    nav_item_doc_path,
    nav_item_label_path,
)


class _YamlPythonName(str):
    pass


class _YamlSafeDumper(yaml.SafeDumper):
    pass


def _python_name_representer(dumper: yaml.Dumper, data: _YamlPythonName) -> yaml.nodes.ScalarNode:
    return dumper.represent_scalar(f"tag:yaml.org,2002:python/name:{data}", "")


_YamlSafeDumper.add_representer(_YamlPythonName, _python_name_representer)


def build_mkdocs_yaml(
    site_name: str,
    sections: Dict[str, str],
    configs: Dict[str, str],
    local_site: bool = False,
    has_modules: bool = False,
    module_nav_paths: Optional[List[NavItem]] = None,
    project_config_nav_paths: Optional[List[NavItem]] = None,
    language: str = "ru",
) -> str:
    en = is_english(language)
    labels = (
        {
            "home": "Home",
            "overview": "Overview",
            "project_overview": "Project Overview",
            "architecture": "Architecture",
            "runtime": "Runtime",
            "dependencies": "Dependencies",
            "testing": "Testing",
            "conventions": "Conventions",
            "glossary": "Glossary",
            "configs": "Configs",
            "project_config": "Project Configuration",
            "modules": "Modules",
            "changes": "Changes",
        }
        if en
        else {
            "home": "Главная",
            "overview": "Обзор",
            "project_overview": "Обзор проекта",
            "architecture": "Архитектура",
            "runtime": "Запуск",
            "dependencies": "Зависимости",
            "testing": "Тестирование",
            "conventions": "Соглашения",
            "glossary": "Глоссарий",
            "configs": "Конфиги",
            "project_config": "Конфигурация проекта",
            "modules": "Модули",
            "changes": "Изменения",
        }
    )

    nav = [
        {labels["home"]: "index.md"},
    ]
    nav.append({labels["overview"]: [{labels["project_overview"]: "overview.md"}]})
    for key in ("architecture", "runtime", "dependencies", "testing", "conventions", "glossary"):
        if key in sections:
            nav.append({labels[key]: f"{key}.md"})

    if configs:
        cfg_nav: List[Dict[str, str]] = []
        for key, filename in configs.items():
            title = DOMAIN_TITLES.get(key, key)
            cfg_nav.append({title: f"configs/{filename}"})
        nav.append({labels["configs"]: cfg_nav})

    if project_config_nav_paths:
        project_cfg_nav: List[Dict[str, object]] = [{labels["overview"]: "configs/index.md"}]
        project_cfg_nav.extend(_build_tree_nav(project_config_nav_paths, "configs/files/"))
        nav.append({labels["project_config"]: project_cfg_nav})

    if has_modules:
        modules_nav: List[Dict[str, object]] = [{labels["overview"]: "modules/index.md"}]
        if module_nav_paths:
            modules_nav.extend(_build_tree_nav(module_nav_paths, "modules/"))
        nav.append({labels["modules"]: modules_nav})

    nav.append({labels["changes"]: "changes.md"})

    data = {
        "site_name": site_name,
        "docs_dir": ".ai-docs",
        "site_dir": "ai_docs_site",
        "plugins": [
            "search",
            {"mermaid2": {"javascript": "js/mermaid.min.js"}},
        ],
        "markdown_extensions": [
            "tables",
            "sane_lists",
            "attr_list",
            "def_list",
            "footnotes",
            "admonition",
            "fenced_code",
            {
                "pymdownx.superfences": {
                    "custom_fences": [
                        {
                            "name": "mermaid",
                            "class": "mermaid",
                            "format": _YamlPythonName("mermaid2.fence_mermaid"),
                        }
                    ]
                }
            },
        ],
        "nav": nav,
    }
    if local_site:
        data["site_url"] = ""
        data["use_directory_urls"] = False
    return yaml.dump(data, allow_unicode=True, sort_keys=False, Dumper=_YamlSafeDumper)


def _build_tree_nav(paths: List[NavItem], strip_prefix: str) -> List[Dict[str, object]]:
    tree: Dict[str, object] = {}

    for item in paths:
        parts = nav_item_label_path(item, strip_prefix=strip_prefix).split("/")
        _insert_nav_node(tree, parts, nav_item_doc_path(item))

    return _tree_to_nav(tree)


def _insert_nav_node(tree: Dict[str, object], parts: List[str], rel_path: str) -> None:
    key = parts[0]
    if len(parts) == 1:
        tree[key] = rel_path
        return
    node = tree.get(key)
    if not isinstance(node, dict):
        node = {}
        tree[key] = node
    _insert_nav_node(node, parts[1:], rel_path)


def _tree_to_nav(tree: Dict[str, object]) -> List[Dict[str, object]]:
    nav: List[Dict[str, object]] = []
    for key in sorted(tree.keys(), key=lambda k: (not isinstance(tree[k], dict), k.lower())):
        value = tree[key]
        if isinstance(value, dict):
            label = key if key.startswith("/") else f"/{key}"
            nav.append({label: _tree_to_nav(value)})
        else:
            nav.append({key: value})
    return nav


def write_docs_files(docs_dir: Path, files: Dict[str, str]) -> None:
    docs_dir.mkdir(parents=True, exist_ok=True)
    total = len(files)
    done = 0
    start = None
    log_every = 5
    for rel_path, content in files.items():
        out_path = docs_dir / rel_path
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(content, encoding="utf-8")
        if total:
            if start is None:
                start = time.time()
            done += 1
            if done % log_every == 0 or done == total:
                elapsed = int(time.time() - start)
                print(f"[ai-docs] write docs progress: {done}/{total} ({elapsed}s)")
