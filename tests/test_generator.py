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


def test_readme_only_uses_context_and_preserves_site_index(tmp_path):
    cache = tmp_path / ".cache"
    cache.mkdir()
    index = cache / "index.json"
    index.write_text('{"files": {"old.py": {"hash": "old"}}}', encoding="utf-8")
    before = index.read_text()
    with patch("ai_docs.generator.build_sections", new_callable=AsyncMock) as sections, \
         patch("ai_docs.generator.build_hierarchical_context", new_callable=AsyncMock, return_value="context") as context, \
         patch("ai_docs.generator.generate_readme", new_callable=AsyncMock, return_value="readme"):
        asyncio.run(generate_docs_async([], tmp_path, cache, FakeLLM(), "ru", True, False))
    sections.assert_not_awaited()
    context.assert_awaited_once()
    assert (tmp_path / "README.md").read_text() == "readme\n"
    assert index.read_text() == before
    assert not (tmp_path / ".ai-docs").exists()


def test_failed_sections_does_not_save_success_index(tmp_path):
    cache = tmp_path / ".cache"
    with patch("ai_docs.generator.build_sections", new_callable=AsyncMock, side_effect=ValueError("failed")):
        with unittest.TestCase().assertRaises(GenerationError):
            asyncio.run(generate_docs_async([], tmp_path, cache, FakeLLM(), "ru", False, True))
    assert not (cache / "index.json").exists()


def test_existing_readme_skips_request(tmp_path):
    (tmp_path / "README.md").write_text("existing")
    with patch("ai_docs.generator.generate_readme", new_callable=AsyncMock) as generate:
        asyncio.run(generate_docs_async([], tmp_path, tmp_path / ".cache", FakeLLM(), "ru", True, False))
    generate.assert_not_awaited()


def test_repeated_mask_preserves_unchanged_summaries(tmp_path):
    import json

    cache = tmp_path / ".cache"
    cache.mkdir()
    summary = tmp_path / "summary.md"
    module = tmp_path / "module.md"
    summary.write_text("summary")
    module.write_text("module")
    source = _source_file()
    (cache / "index.json").write_text(json.dumps({"files": {source["path"]: {
        "hash": source["hash"], "type": "code", "summary_path": str(summary),
        "module_summary_path": str(module),
    }}}))
    sections = AsyncMock(return_value=({}, {}, {}, [], [], {}, [], ""))
    with patch("ai_docs.generator.build_sections", sections), \
         patch("ai_docs.generator.write_docs"), patch("ai_docs.generator.build_mkdocs"):
        asyncio.run(generate_docs_async([source], tmp_path, cache, FakeLLM(), "ru", False, True,
                                        changed_paths={source["path"]}))
    assert sections.call_args.args[0][source["path"]]["module_summary_path"] == str(module)
    assert summary.exists() and module.exists()


def test_created_readme_is_in_first_baseline(tmp_path):
    from ai_docs.cli_lint import _collect_stale
    from ai_docs.scanner import scan_source

    cache = tmp_path / ".ai_docs_cache"
    config = GenerationConfig(generated_readme_in_scope=True)
    with patch("ai_docs.generator.generate_readme", new_callable=AsyncMock, return_value="readme"):
        asyncio.run(generate_docs_async([], tmp_path, cache, FakeLLM(), "ru", True, False,
                                        generation_config=config))
    files = scan_source(str(tmp_path)).files
    assert _collect_stale(cache, files) == []


def test_success_report_for_custom_client_omits_request_count(tmp_path, capsys):
    with patch("ai_docs.generator.generate_readme", new_callable=AsyncMock, return_value="readme"):
        asyncio.run(generate_docs_async([], tmp_path, tmp_path / ".cache", FakeLLM(), "ru", True, False))
    output = capsys.readouterr().out
    assert "reused summaries: 0" in output
    assert "LLM requests:" not in output
    assert str(tmp_path / "README.md") in output


def test_readme_only_updates_only_readme_in_site_baseline(tmp_path):
    import json

    cache = tmp_path / ".ai_docs_cache"
    cache.mkdir()
    index = cache / "index.json"
    index.write_text(json.dumps({"site_generated": True, "language": "ru", "files": {
        "old.py": {"hash": "old", "type": "code"},
    }}))
    config = GenerationConfig(generated_readme_in_scope=True)
    with patch("ai_docs.generator.generate_readme", new_callable=AsyncMock, return_value="readme"):
        asyncio.run(generate_docs_async([], tmp_path, cache, FakeLLM(), "ru", True, False,
                                        generation_config=config))
    result = json.loads(index.read_text())
    assert result["files"]["old.py"]["hash"] == "old"
    assert "README.md" in result["files"]
    assert result["site_generated"] is True


def test_llm_cache_failure_does_not_save_index(tmp_path):
    with patch("ai_docs.cache.CacheManager.save_llm_cache", side_effect=OSError("failed")), \
         patch("ai_docs.generator.build_sections", new_callable=AsyncMock,
               return_value=({}, {}, {}, [], [], {}, [], "")), \
         patch("ai_docs.generator.write_docs"), patch("ai_docs.generator.build_mkdocs"):
        with unittest.TestCase().assertRaises(OSError):
            asyncio.run(generate_docs_async([], tmp_path, tmp_path / ".cache", FakeLLM(), "ru", False, True))
    assert not (tmp_path / ".cache" / "index.json").exists()


def test_failed_sections_preserves_completed_llm_responses(tmp_path):
    import json

    async def fail_sections(*args, **kwargs):
        args[6]['section-response'] = 'completed'
        raise ValueError('section failed')

    cache = tmp_path / '.cache'
    with patch('ai_docs.generator.build_sections', fail_sections):
        with unittest.TestCase().assertRaises(GenerationError):
            asyncio.run(generate_docs_async([], tmp_path, cache, FakeLLM(), 'ru', False, True))
    assert json.loads((cache / 'llm_cache.json').read_text())['section-response'] == 'completed'
    assert not (cache / 'index.json').exists()


def test_failed_site_preserves_completed_section_responses(tmp_path):
    import json

    async def sections(*args, **kwargs):
        args[6]['section-response'] = 'completed'
        return {}, {}, {}, [], [], {}, [], ''

    cache = tmp_path / '.cache'
    with patch('ai_docs.generator.build_sections', sections), patch('ai_docs.generator.write_docs'), \
         patch('ai_docs.generator.build_mkdocs', side_effect=ValueError('site failed')):
        with unittest.TestCase().assertRaises(GenerationError):
            asyncio.run(generate_docs_async([], tmp_path, cache, FakeLLM(), 'ru', False, True))
    assert json.loads((cache / 'llm_cache.json').read_text())['section-response'] == 'completed'
    assert not (cache / 'index.json').exists()


def test_masked_cleanup_preserves_summaries_in_saved_index(tmp_path):
    import json

    cache = tmp_path / '.cache'
    folder = cache / 'intermediate' / 'files'
    folder.mkdir(parents=True)
    summary = folder / 'old.md'
    summary.write_text('old')
    (cache / 'index.json').write_text(json.dumps({'files': {
        'old.py': {'hash': 'old', 'type': 'docs', 'summary_path': str(summary)},
    }}))
    with patch('ai_docs.generator.build_sections', new_callable=AsyncMock,
               return_value=({}, {}, {}, [], [], {}, [], '')), \
         patch('ai_docs.generator.write_docs'), patch('ai_docs.generator.build_mkdocs'):
        asyncio.run(generate_docs_async([], tmp_path, cache, FakeLLM(), 'ru', False, True,
                                        changed_paths={'another.py'}))
    assert 'old.py' in json.loads((cache / 'index.json').read_text())['files']
    assert summary.exists()


def test_readme_only_cleans_old_summaries_without_site_and_keeps_site_summaries(tmp_path):
    import json

    for has_site in (False, True):
        root = tmp_path / str(has_site)
        folder = root / '.cache' / 'intermediate' / 'files'
        folder.mkdir(parents=True)
        summary = folder / 'old.md'
        summary.write_text('old')
        (root / '.cache' / 'index.json').write_text(json.dumps({'site_generated': has_site, 'files': {
            'old.py': {'hash': 'old', 'type': 'docs', 'summary_path': str(summary)},
        }}))
        with patch('ai_docs.generator.generate_readme', new_callable=AsyncMock, return_value='readme'):
            asyncio.run(generate_docs_async([], root, root / '.cache', FakeLLM(), 'ru', True, False))
        assert summary.exists() is has_site


def test_error_saving_file_summary_keeps_completed_model_responses(tmp_path):
    import json

    async def fail_summary(*args, **kwargs):
        args[4]["saved"] = "previous response"
        raise ValueError("later request failed")

    cache = tmp_path / ".cache"
    with patch("ai_docs.generator_summarize.summarize_file_outputs", fail_summary):
        with unittest.TestCase().assertRaises(GenerationError):
            asyncio.run(generate_docs_async([_source_file()], tmp_path, cache, FakeLLM(), "ru", False, True))
    assert json.loads((cache / "llm_cache.json").read_text())["saved"] == "previous response"
    assert not (cache / "index.json").exists()
