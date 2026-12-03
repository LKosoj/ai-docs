import asyncio
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from ai_docs.generation_config import GenerationConfig
from ai_docs.generator import GenerationError, generate_docs, generate_docs_async


class FakeLLM:
    model = "gpt-test"
    max_tokens = 100
    context_limit = 1000

    async def chat(self, messages, cache=None):
        return "ok"


class FailingLLM(FakeLLM):
    async def chat(self, messages, cache=None):
        raise RuntimeError("boom")


def _source_file() -> dict:
    return {
        "path": "src/app.py",
        "content": "print(1)\n",
        "size": 9,
        "type": "code",
        "domains": [],
        "hash": "hash-app",
    }


class GenerateDocsApiTests(unittest.TestCase):
    def test_generate_docs_async_is_public_api(self):
        build_sections = AsyncMock(
            return_value=(
                {"index.md": "# Index\n"},
                {},
                {},
                [],
                [],
                {},
                [],
                "overview",
            )
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = GenerationConfig(
                source_url="https://example.com/src/",
                force_sections={"configs"},
                regen_all_threshold=0,
            )

            with patch.dict(os.environ, {"AI_DOCS_REGEN": "all"}), \
                 patch("ai_docs.generator.build_sections", build_sections), \
                 patch("ai_docs.generator.write_docs") as write_docs, \
                 patch("ai_docs.generator.build_mkdocs") as build_mkdocs:
                asyncio.run(
                    generate_docs_async(
                        files=[],
                        output_root=root,
                        cache_dir=root / ".cache",
                        llm=FakeLLM(),
                        language="ru",
                        write_readme_flag=False,
                        write_mkdocs=False,
                        generation_config=config,
                    )
                )

        build_sections.assert_awaited_once()
        build_kwargs = build_sections.call_args.kwargs
        self.assertEqual(build_kwargs["force_sections"], {"configs"})
        self.assertEqual(build_kwargs["source_url"], "https://example.com/src/")
        self.assertEqual(build_kwargs["regen_all_threshold"], 0)
        write_docs.assert_called_once()
        build_mkdocs.assert_called_once()

    def test_generate_docs_async_preserves_legacy_config_kwargs(self):
        build_sections = AsyncMock(
            return_value=(
                {"index.md": "# Index\n"},
                {},
                {},
                [],
                [],
                {},
                [],
                "overview",
            )
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("ai_docs.generator.build_sections", build_sections), \
                 patch("ai_docs.generator.write_docs"), \
                 patch("ai_docs.generator.build_mkdocs"):
                asyncio.run(
                    generate_docs_async(
                        files=[],
                        output_root=root,
                        cache_dir=root / ".cache",
                        llm=FakeLLM(),
                        language="ru",
                        write_readme_flag=False,
                        write_mkdocs=False,
                        source_url="https://example.com/src/",
                        force_sections={"configs"},
                        regen_all_threshold=0,
                    )
                )

        build_kwargs = build_sections.call_args.kwargs
        self.assertEqual(build_kwargs["force_sections"], {"configs"})
        self.assertEqual(build_kwargs["source_url"], "https://example.com/src/")
        self.assertEqual(build_kwargs["regen_all_threshold"], 0)

    def test_generate_docs_is_sync_wrapper_for_async_api(self):
        async_generate = AsyncMock(return_value=None)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("ai_docs.generator.generate_docs_async", async_generate):
                generate_docs(
                    files=[],
                    output_root=root,
                    cache_dir=root / ".cache",
                    llm=FakeLLM(),
                    language="ru",
                    write_readme_flag=False,
                    write_mkdocs=False,
                )

        async_generate.assert_awaited_once()

    def test_summarization_error_is_fatal_before_docs_are_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("ai_docs.generator.build_sections") as build_sections, \
                 patch("ai_docs.generator.write_docs") as write_docs, \
                 patch("ai_docs.generator.build_mkdocs") as build_mkdocs:
                with self.assertRaises(GenerationError) as raised:
                    asyncio.run(
                        generate_docs_async(
                            files=[_source_file()],
                            output_root=root,
                            cache_dir=root / ".cache",
                            llm=FailingLLM(),
                            language="ru",
                            write_readme_flag=False,
                            write_mkdocs=True,
                            use_cache=False,
                            threads=1,
                        )
                    )

        self.assertIn("src/app.py", str(raised.exception))
        self.assertIn("boom", str(raised.exception))
        build_sections.assert_not_called()
        write_docs.assert_not_called()
        build_mkdocs.assert_not_called()

    def test_section_error_is_generation_error_before_docs_are_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("ai_docs.generator.write_docs") as write_docs, \
                 patch("ai_docs.generator.write_readme") as write_readme, \
                 patch("ai_docs.generator.build_mkdocs") as build_mkdocs:
                with self.assertRaises(GenerationError) as raised:
                    asyncio.run(
                        generate_docs_async(
                            files=[],
                            output_root=root,
                            cache_dir=root / ".cache",
                            llm=FailingLLM(),
                            language="ru",
                            write_readme_flag=False,
                            write_mkdocs=True,
                            use_cache=False,
                            threads=2,
                        )
                    )

        self.assertIn("sections", str(raised.exception))
        self.assertIn("boom", str(raised.exception))
        write_docs.assert_not_called()
        write_readme.assert_not_called()
        build_mkdocs.assert_not_called()

    def test_readme_error_is_wrapped_in_generation_error(self):
        build_sections = AsyncMock(
            return_value=({"index.md": "# Index\n"}, {}, {}, [], [], {}, [], "overview")
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("ai_docs.generator.build_sections", build_sections), \
                 patch("ai_docs.generator.write_docs"), \
                 patch("ai_docs.generator.generate_readme", AsyncMock(side_effect=RuntimeError("readme fail"))), \
                 patch("ai_docs.generator.build_mkdocs") as build_mkdocs:
                with self.assertRaises(GenerationError) as raised:
                    asyncio.run(
                        generate_docs_async(
                            files=[],
                            output_root=root,
                            cache_dir=root / ".cache",
                            llm=FakeLLM(),
                            language="ru",
                            write_readme_flag=True,
                            write_mkdocs=True,
                            use_cache=False,
                        )
                    )

        self.assertIn("readme", str(raised.exception))
        self.assertIn("readme fail", str(raised.exception))
        build_mkdocs.assert_not_called()

    def test_mkdocs_called_process_error_is_wrapped_in_generation_error(self):
        build_sections = AsyncMock(
            return_value=({"index.md": "# Index\n"}, {}, {}, [], [], {}, [], "overview")
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("ai_docs.generator.build_sections", build_sections), \
                 patch("ai_docs.generator.write_docs"), \
                 patch(
                     "ai_docs.generator_output.subprocess.check_call",
                     side_effect=subprocess.CalledProcessError(2, ["mkdocs", "build"]),
                 ):
                with self.assertRaises(GenerationError) as raised:
                    asyncio.run(
                        generate_docs_async(
                            files=[],
                            output_root=root,
                            cache_dir=root / ".cache",
                            llm=FakeLLM(),
                            language="ru",
                            write_readme_flag=False,
                            write_mkdocs=True,
                            use_cache=False,
                        )
                    )

        self.assertIn("mkdocs", str(raised.exception))
        self.assertIn("exit code 2", str(raised.exception))

    def test_non_manifest_content_is_released_after_summarization(self):
        captured_file_map = {}

        async def capture_build_sections(file_map, *args, **kwargs):
            captured_file_map.update({k: dict(v) for k, v in file_map.items()})
            return ({"index.md": "# Index\n"}, {}, {}, [], [], {}, [], "overview")

        class TaggedLLM(FakeLLM):
            async def chat(self, messages, cache=None):
                return (
                    "<overview_summary>Overview</overview_summary>\n"
                    "<module_summary>Module details</module_summary>\n"
                    "<config_summary>Config details</config_summary>"
                )

        files = [
            _source_file(),
            {
                "path": "pyproject.toml",
                "content": '[project]\nname = "demo"\n',
                "size": 24,
                "type": "config",
                "domains": [],
                "hash": "hash-pyproject",
            },
            {
                "path": "dev_requirements.txt",
                "content": "pytest>=8.0\n",
                "size": 12,
                "type": "docs",
                "domains": [],
                "hash": "hash-dev-req",
            },
        ]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("ai_docs.generator.build_sections", side_effect=capture_build_sections), \
                 patch("ai_docs.generator.write_docs"), \
                 patch("ai_docs.generator.build_mkdocs"):
                asyncio.run(
                    generate_docs_async(
                        files=files,
                        output_root=root,
                        cache_dir=root / ".cache",
                        llm=TaggedLLM(),
                        language="ru",
                        write_readme_flag=False,
                        write_mkdocs=False,
                        use_cache=False,
                    )
                )

        self.assertNotIn("content", captured_file_map["src/app.py"])
        self.assertIn("content", captured_file_map["pyproject.toml"])
        self.assertIn("content", captured_file_map["dev_requirements.txt"])

    def test_language_switch_invalidates_cached_summaries_and_sections(self):
        class LangAwareLLM(FakeLLM):
            def __init__(self):
                super().__init__()
                self.calls = []

            async def chat(self, messages, cache=None):
                self.calls.append(messages)
                system_prompt = messages[0]["content"]
                if "<overview_summary>" in system_prompt:
                    if "You are a technical writer" in system_prompt:
                        return (
                            "<overview_summary>English overview.</overview_summary>\n"
                            "<module_summary>English module doc.</module_summary>"
                        )
                    return (
                        "<overview_summary>Русский обзор.</overview_summary>\n"
                        "<module_summary>Русская документация модуля.</module_summary>"
                    )
                if "Language: en" in system_prompt or "You are an experienced technical writer" in system_prompt:
                    return "English section body."
                return "Русский текст раздела."

        files = [_source_file()]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache_dir = root / ".cache"
            llm = LangAwareLLM()
            with patch("ai_docs.generator.build_mkdocs"):
                asyncio.run(
                    generate_docs_async(
                        files=files,
                        output_root=root,
                        cache_dir=cache_dir,
                        llm=llm,
                        language="ru",
                        write_readme_flag=False,
                        write_mkdocs=False,
                        use_cache=True,
                        regen_all_threshold=0,
                    )
                )
                calls_after_ru = len(llm.calls)
                asyncio.run(
                    generate_docs_async(
                        files=files,
                        output_root=root,
                        cache_dir=cache_dir,
                        llm=llm,
                        language="en",
                        write_readme_flag=False,
                        write_mkdocs=False,
                        use_cache=True,
                        regen_all_threshold=0,
                    )
                )

            self.assertGreater(len(llm.calls), calls_after_ru)
            modules_index = (root / ".ai-docs" / "modules" / "index.md").read_text(encoding="utf-8")
            self.assertIn("## Modules List", modules_index)
            self.assertNotIn("## Список модулей", modules_index)
            self.assertEqual(modules_index.count("## Modules List"), 1)
            arch_md = (root / ".ai-docs" / "architecture.md").read_text(encoding="utf-8")
            self.assertIn("English section body.", arch_md)

    def test_language_switch_failure_preserves_previous_language_until_success(self):
        class LangAwareLLM(FakeLLM):
            async def chat(self, messages, cache=None):
                system_prompt = messages[0]["content"]
                if "<overview_summary>" in system_prompt:
                    if "You are a technical writer" in system_prompt:
                        return (
                            "<overview_summary>English overview.</overview_summary>\n"
                            "<module_summary>English module doc.</module_summary>"
                        )
                    return (
                        "<overview_summary>Русский обзор.</overview_summary>\n"
                        "<module_summary>Русская документация модуля.</module_summary>"
                    )
                if "Language: en" in system_prompt or "You are an experienced technical writer" in system_prompt:
                    return "English section body."
                return "Русский текст раздела."

        files = [_source_file()]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache_dir = root / ".cache"
            llm = LangAwareLLM()
            with patch("ai_docs.generator.build_mkdocs"):
                asyncio.run(
                    generate_docs_async(
                        files=files,
                        output_root=root,
                        cache_dir=cache_dir,
                        llm=llm,
                        language="ru",
                        write_readme_flag=False,
                        write_mkdocs=False,
                        use_cache=True,
                        regen_all_threshold=0,
                    )
                )
                with patch("ai_docs.generator.build_sections", side_effect=RuntimeError("boom")):
                    with self.assertRaises(GenerationError):
                        asyncio.run(
                            generate_docs_async(
                                files=files,
                                output_root=root,
                                cache_dir=cache_dir,
                                llm=llm,
                                language="en",
                                write_readme_flag=False,
                                write_mkdocs=False,
                                use_cache=True,
                                regen_all_threshold=0,
                            )
                        )
                # Retry with language="en" must still detect language change and regenerate sections
                asyncio.run(
                    generate_docs_async(
                        files=files,
                        output_root=root,
                        cache_dir=cache_dir,
                        llm=llm,
                        language="en",
                        write_readme_flag=False,
                        write_mkdocs=False,
                        use_cache=True,
                        regen_all_threshold=0,
                    )
                )

            arch_md = (root / ".ai-docs" / "architecture.md").read_text(encoding="utf-8")
            self.assertIn("English section body.", arch_md)


if __name__ == "__main__":
    unittest.main()
