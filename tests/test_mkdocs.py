import json
from pathlib import Path

import yaml

from ai_docs.generator_output import build_mkdocs
from ai_docs.mkdocs import build_mkdocs_yaml


def test_navigation_and_material_languages():
    sections = {key: key for key in ("runtime", "architecture", "dependencies", "testing", "conventions", "glossary")}
    for language, groups in (("ru", ["Обзор", "Разработка", "Исходный код", "Справочник"]), ("en", ["Overview", "Development", "Source Code", "Reference"])):
        config = yaml.load(build_mkdocs_yaml("Example", sections, {"docker": "docker.md"}, local_site=True, language=language).replace("!!python/name:mermaid2.fence_mermaid ''", "mermaid"), Loader=yaml.SafeLoader)
        assert [next(iter(group)) for group in config["nav"]] == groups
        assert config["theme"] == {"name": "material", "language": language, "font": False}
        assert "offline" in config["plugins"]


def test_build_preserves_user_config_and_builds_offline_site(tmp_path):
    docs = tmp_path / ".ai-docs"
    docs.mkdir()
    for name in ("index", "overview", "architecture", "runtime", "dependencies", "testing", "conventions", "glossary", "changes"):
        (docs / f"{name}.md").write_text(f"# {name}\n\nuniqueofflineword\n", encoding="utf-8")
    (docs / "architecture.md").write_text("# Architecture\n\n```mermaid\ngraph TD\nA --> B\n```\n", encoding="utf-8")
    asset = docs / "js" / "mermaid.min.js"
    asset.parent.mkdir()
    asset.write_bytes((Path(__file__).parents[1] / "ai_docs/assets/mermaid.min.js").read_bytes())
    (docs / "js/iframe-worker.js").write_bytes((Path(__file__).parents[1] / "ai_docs/assets/iframe-worker.js").read_bytes())
    user_config = tmp_path / "mkdocs.yml"
    user_config.write_text("site_name: User configuration\n", encoding="utf-8")
    build_mkdocs(tmp_path, [], [], {}, True, True)
    assert user_config.read_text(encoding="utf-8") == "site_name: User configuration\n"
    assert not list(tmp_path.glob(".ai-docs-mkdocs-*.tmp"))
    site = tmp_path / "ai_docs_site"
    html = (site / "index.html").read_text(encoding="utf-8")
    assert "fonts.googleapis.com" not in html
    assert "uniqueofflineword" in (site / "search/search_index.json").read_text(encoding="utf-8")
    assert json.loads((site / "search/search_index.json").read_text(encoding="utf-8"))["docs"]
    architecture = (site / "architecture.html").read_text(encoding="utf-8")
    assert 'class="mermaid"' in architecture
    assert "A --> B" in architecture
    assert (site / "js/mermaid.min.js").exists()
    assert "uniqueofflineword" in (site / "search/search_index.js").read_text(encoding="utf-8")
    assert "js/iframe-worker.js" in html
    assert "unpkg.com" not in html
