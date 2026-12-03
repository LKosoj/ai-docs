import logging
import tempfile
import unittest
from pathlib import Path

from ai_docs.generator_shared import (
    SECTION_TITLES,
    SECTION_TITLES_EN,
    build_docs_index,
    collect_dependencies,
    collect_test_info,
    config_doc_path,
    get_section_titles,
    render_project_configs_index,
    render_testing_section,
)


class GeneratorSharedTests(unittest.TestCase):
    def test_collect_dependencies_reads_pep621_and_requirements(self):
        files = {
            "pyproject.toml": {
                "content": """
[project]
dependencies = ["openai", "httpx>=0.27"]

[project.optional-dependencies]
watch = ["watchdog"]
dev = ["pytest", "ruff"]
"""
            },
            "requirements.txt": {"content": "pyyaml\n# comment\npathspec\n"},
        }

        deps = collect_dependencies(files)

        self.assertIn("openai", deps)
        self.assertIn("httpx>=0.27", deps)
        self.assertIn("watchdog [watch]", deps)
        self.assertIn("pytest [dev]", deps)
        self.assertIn("pyyaml", deps)
        self.assertIn("pathspec", deps)

    def test_collect_test_info_detects_pytest_command_from_pep621(self):
        files = {
            "pyproject.toml": {
                "content": """
[project]
dependencies = ["openai"]

[project.optional-dependencies]
dev = ["pytest", "ruff"]
"""
            },
            "tests/test_app.py": {"content": "def test_app(): pass"},
        }

        test_paths, commands = collect_test_info(files)

        self.assertEqual(test_paths, ["tests/test_app.py"])
        self.assertIn("pytest -q", commands)

    def test_project_configs_index_uses_source_labels_with_generated_hrefs(self):
        generated_path = config_doc_path(".github/workflows/build.yml")

        index_md = render_project_configs_index([(generated_path, ".github/workflows/build.yml")])

        self.assertIn(f"- [.github/workflows/build.yml]({generated_path[len('configs/'):]})", index_md)
        self.assertNotIn("__dot__github", index_md.split("](")[0])
        self.assertNotIn("build__yml", index_md.split("](")[0])

    def test_collect_dependencies_skips_malformed_manifests_with_warning(self):
        files = {
            "pyproject.toml": {"content": "[project\nbroken = ["},
            "package.json": {"content": "{invalid json"},
            "requirements.txt": {"content": "pyyaml\n"},
        }

        with self.assertLogs("ai_docs", level=logging.WARNING) as logs:
            deps = collect_dependencies(files)

        self.assertEqual(deps, ["pyyaml"])
        self.assertTrue(any("pyproject.toml" in msg for msg in logs.output))
        self.assertTrue(any("package.json" in msg for msg in logs.output))

    def test_collect_test_info_skips_malformed_manifests_with_warning(self):
        files = {
            "pyproject.toml": {"content": "[project\nbroken"},
            "package.json": {"content": "{bad"},
            "tox.ini": {"content": "[tox]\n"},
            "tests/test_sample.py": {"content": "def test_ok(): pass\n"},
        }

        with self.assertLogs("ai_docs", level=logging.WARNING) as logs:
            test_paths, commands = collect_test_info(files)

        self.assertEqual(test_paths, ["tests/test_sample.py"])
        self.assertEqual(commands, ["tox"])
        self.assertTrue(any("pyproject.toml" in msg for msg in logs.output))
        self.assertTrue(any("package.json" in msg for msg in logs.output))

    def test_get_section_titles_localization(self):
        self.assertEqual(get_section_titles("ru"), SECTION_TITLES)
        self.assertEqual(get_section_titles("en"), SECTION_TITLES_EN)
        self.assertEqual(get_section_titles("en-US")["architecture"], "Architecture")

    def test_render_testing_section_and_configs_index_english(self):
        empty_testing = render_testing_section([], [], language="en")
        self.assertEqual(empty_testing, "No tests detected.")

        testing_md = render_testing_section(["tests/test_a.py"], ["pytest -q"], language="en")
        self.assertIn("## Detected Tests", testing_md)
        self.assertIn("## How to Run", testing_md)
        self.assertIn("- `pytest -q`", testing_md)

        empty_configs = render_project_configs_index([], language="en")
        self.assertEqual(empty_configs, "No configuration files detected.")

        generated_path = config_doc_path("config.yml")
        configs_md = render_project_configs_index([(generated_path, "config.yml")], language="en")
        self.assertIn("## Configuration Files", configs_md)

    def test_build_docs_index_uses_localized_configs_title(self):
        with tempfile.TemporaryDirectory() as tmp:
            docs_dir = Path(tmp) / ".ai-docs"
            index = build_docs_index(
                docs_dir,
                {"configs/index.md": "# Project Configuration\n"},
                {},
                get_section_titles("en"),
                language="en",
            )
            self.assertEqual(
                index["sections"],
                [{"id": "configs", "title": "Project Configuration", "path": "configs/index.md"}],
            )


if __name__ == "__main__":
    unittest.main()
