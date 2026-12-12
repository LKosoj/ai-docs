import asyncio
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_docs.cli import main, parse_args
from ai_docs.generator import GenerationError


class ParseArgsTests(unittest.TestCase):
    def test_backward_compat_no_subcommand(self):
        args = parse_args(["--source", ".", "--mkdocs"])
        self.assertEqual(args.command, "gen")
        self.assertEqual(args.source, ".")
        self.assertTrue(args.mkdocs)

    def test_explicit_gen_subcommand(self):
        args = parse_args(["gen", "--source", ".", "--readme"])
        self.assertEqual(args.command, "gen")
        self.assertTrue(args.readme)

    def test_lint_subcommand(self):
        args = parse_args(["lint", "--source", "."])
        self.assertEqual(args.command, "lint")
        self.assertFalse(args.quiet)

    def test_lint_with_quiet(self):
        args = parse_args(["lint", "--source", ".", "--quiet"])
        self.assertTrue(args.quiet)

    def test_lint_with_output(self):
        args = parse_args(["lint", "--source", ".", "--output", "/tmp/out"])
        self.assertEqual(args.output, "/tmp/out")

    def test_prdiff_default_base_is_main(self):
        args = parse_args(["pr-diff", "--source", "."])
        self.assertEqual(args.command, "pr-diff")
        self.assertEqual(args.base, "main")

    def test_prdiff_custom_base(self):
        args = parse_args(["pr-diff", "--source", ".", "--base", "develop"])
        self.assertEqual(args.base, "develop")

    def test_watch_default_debounce(self):
        args = parse_args(["watch", "--source", "."])
        self.assertEqual(args.command, "watch")
        self.assertAlmostEqual(args.debounce, 2.0)

    def test_common_logging_flags(self):
        args = parse_args(["gen", "--source", ".", "--quiet", "--verbose"])
        self.assertTrue(args.quiet)
        self.assertTrue(args.verbose)

    def test_quiet_suppresses_non_lint_stdout(self):
        with patch("ai_docs.cli._run_gen", side_effect=lambda args: print("noise") or 0), \
             patch("sys.stdout", new_callable=io.StringIO) as stdout:
            rc = main(["gen", "--source", ".", "--quiet"])

        self.assertEqual(rc, 0)
        self.assertEqual(stdout.getvalue(), "")

    def test_quiet_preserves_watch_errors_on_stderr(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing"
            with patch("sys.stdout", new_callable=io.StringIO) as stdout, \
                 patch("sys.stderr", new_callable=io.StringIO) as stderr:
                rc = main(["watch", "--source", str(missing), "--quiet"])

        self.assertEqual(rc, 2)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("[ai-docs watch]", stderr.getvalue())

    def test_quiet_preserves_prdiff_errors_on_stderr(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("sys.stdout", new_callable=io.StringIO) as stdout, \
                 patch("sys.stderr", new_callable=io.StringIO) as stderr:
                rc = main(["pr-diff", "--source", tmp, "--quiet"])

        self.assertEqual(rc, 2)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("[ai-docs pr-diff]", stderr.getvalue())

    def test_quiet_preserves_progress_before_generation_error(self):
        def fail_after_progress(args):
            print("progress before failure")
            raise GenerationError(["boom"])

        with patch("ai_docs.cli._run_gen", side_effect=fail_after_progress), \
             patch("sys.stdout", new_callable=io.StringIO) as stdout, \
             patch("sys.stderr", new_callable=io.StringIO) as stderr:
            rc = main(["gen", "--source", ".", "--quiet"])

        self.assertEqual(rc, 1)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("progress before failure", stderr.getvalue())
        self.assertIn("[ai-docs] generation failed", stderr.getvalue())

    def test_module_entrypoint_preserves_lint_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text("print(1)\n", encoding="utf-8")

            result = subprocess.run(
                [sys.executable, "-m", "ai_docs", "lint", "--source", str(root)],
                cwd=Path(__file__).resolve().parents[1],
                capture_output=True,
                text=True,
                check=False,
            )

        self.assertEqual(result.returncode, 2)
        self.assertIn("index not found", result.stdout)

    def test_help_subcommand_returns_success(self):
        result = subprocess.run(
            [sys.executable, "-m", "ai_docs", "help"],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 0)
        self.assertIn("usage: ai-docs", result.stdout)
        self.assertNotIn("invalid choice", result.stderr)


class LintCommandTests(unittest.TestCase):
    def _make_args(
        self,
        source: Path,
        cache_dir: str = ".ai_docs_cache",
        output: str | None = None,
        threads: int | None = 1,
    ) -> object:
        import argparse
        ns = argparse.Namespace(
            source=str(source),
            include=None,
            exclude=None,
            max_size=200_000,
            threads=threads,
            cache_dir=cache_dir,
            output=output,
            quiet=False,
        )
        return ns

    def test_missing_index_returns_rc_2(self):
        from ai_docs.cli_lint import run_lint
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text("print(1)", encoding="utf-8")
            rc = run_lint(self._make_args(root))
            self.assertEqual(rc, 2)

    def test_clean_state_returns_0(self):
        from ai_docs.cli_lint import run_lint
        from ai_docs.cache import CacheManager
        from ai_docs.generator_cache import build_file_map
        from ai_docs.scanner import scan_source

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text("print(1)\n", encoding="utf-8")
            scan = scan_source(str(root), workers=1)
            cache_dir = root / ".ai_docs_cache"
            cache = CacheManager(cache_dir)
            cache.save_index({"files": build_file_map(scan.files), "sections": {}})

            rc = run_lint(self._make_args(root))
            self.assertEqual(rc, 0)

    def test_modified_file_returns_rc_1(self):
        from ai_docs.cli_lint import run_lint
        from ai_docs.cache import CacheManager
        from ai_docs.generator_cache import build_file_map
        from ai_docs.scanner import scan_source

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text("print(1)\n", encoding="utf-8")
            scan = scan_source(str(root), workers=1)
            cache_dir = root / ".ai_docs_cache"
            cache = CacheManager(cache_dir)
            cache.save_index({"files": build_file_map(scan.files), "sections": {}})

            (root / "a.py").write_text("print(2)\n", encoding="utf-8")
            rc = run_lint(self._make_args(root))
            self.assertEqual(rc, 1)

    def test_url_source_returns_rc_2_without_scanning(self):
        from ai_docs.cli_lint import run_lint
        import argparse

        ns = argparse.Namespace(
            source="https://example.com/repo.git",
            include=None,
            exclude=None,
            max_size=200_000,
            threads=1,
            cache_dir=".ai_docs_cache",
            quiet=False,
        )

        with patch("ai_docs.cli_lint.scan_source") as scan:
            rc = run_lint(ns)

        self.assertEqual(rc, 2)
        scan.assert_not_called()

    def test_lint_uses_output_option_for_cache_dir(self):
        from ai_docs.cli_lint import run_lint
        from ai_docs.cache import CacheManager
        from ai_docs.generator_cache import build_file_map
        from ai_docs.scanner import scan_source

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "repo"
            out = base / "out"
            root.mkdir()
            out.mkdir()
            (root / "a.py").write_text("print(1)\n", encoding="utf-8")
            scan = scan_source(str(root), workers=1)
            cache = CacheManager(out / ".ai_docs_cache")
            cache.save_index({"files": build_file_map(scan.files), "sections": {}})

            rc = run_lint(self._make_args(root, output=str(out)))
            self.assertEqual(rc, 0)

    def test_lint_respects_ai_docs_threads_env(self):
        from ai_docs.cli_lint import run_lint
        from ai_docs.scanner import ScanResult

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_scan = ScanResult(root=root, files=[], source=str(root), repo_name=root.name)
            with patch.dict(os.environ, {"AI_DOCS_THREADS": "7"}, clear=False), \
                 patch("ai_docs.cli_lint.scan_source", return_value=fake_scan) as scan:
                rc = run_lint(self._make_args(root, threads=None))

        self.assertEqual(rc, 2)
        self.assertEqual(scan.call_args.kwargs["workers"], 7)


class PrDiffCommandTests(unittest.TestCase):
    def _make_args(self, source: Path, base: str = "main", include=None, exclude=None) -> object:
        import argparse
        return argparse.Namespace(
            source=str(source),
            include=include,
            exclude=exclude,
            max_size=200_000,
            threads=1,
            cache_dir=".ai_docs_cache",
            output=None,
            base=base,
            language="ru",
            mkdocs=False,
            readme=False,
            no_cache=True,
            local_site=False,
        )

    def test_non_git_source_returns_rc_2(self):
        from ai_docs.cli_prdiff import run_prdiff
        with tempfile.TemporaryDirectory() as tmp:
            rc = run_prdiff(self._make_args(Path(tmp)))
            self.assertEqual(rc, 2)

    def test_url_source_returns_rc_2(self):
        from ai_docs.cli_prdiff import run_prdiff
        import argparse
        ns = argparse.Namespace(
            source="https://example.com/repo.git",
            include=None,
            exclude=None,
            max_size=200_000,
            threads=1,
            cache_dir=".ai_docs_cache",
            output=None,
            base="main",
            language="ru",
            mkdocs=False,
            readme=False,
            no_cache=True,
            local_site=False,
        )
        rc = run_prdiff(ns)
        self.assertEqual(rc, 2)

    def test_prdiff_uses_full_scan_and_changed_mask(self):
        from ai_docs.cli_prdiff import run_prdiff

        def git(root: Path, *args: str) -> None:
            subprocess.run(
                ["git", "-C", str(root), *args],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            git(root, "init")
            git(root, "checkout", "-b", "main")
            (root / "a.py").write_text("print(1)\n", encoding="utf-8")
            (root / "b.py").write_text("print(2)\n", encoding="utf-8")
            git(root, "add", ".")
            git(root, "-c", "user.email=test@example.com", "-c", "user.name=Test", "commit", "-m", "init")
            git(root, "checkout", "-b", "feature")
            (root / "a.py").write_text("print(3)\n", encoding="utf-8")
            git(root, "add", "a.py")
            git(root, "-c", "user.email=test@example.com", "-c", "user.name=Test", "commit", "-m", "change a")

            with patch("ai_docs.cli_common.from_env", return_value=object()), \
                 patch("ai_docs.cli_prdiff.generate_docs") as generate:
                rc = run_prdiff(self._make_args(root))

        self.assertEqual(rc, 0)
        kwargs = generate.call_args.kwargs
        self.assertEqual({item["path"] for item in kwargs["files"]}, {"a.py", "b.py"})
        self.assertEqual(kwargs["changed_paths"], {"a.py"})
        self.assertEqual(kwargs["deleted_paths"], set())
        self.assertTrue(kwargs["write_readme_flag"])
        self.assertTrue(kwargs["write_mkdocs"])

    def test_prdiff_explicit_target_flags(self):
        from ai_docs.cli_prdiff import run_prdiff

        def git(root: Path, *args: str) -> None:
            subprocess.run(
                ["git", "-C", str(root), *args],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            git(root, "init")
            git(root, "checkout", "-b", "main")
            (root / "a.py").write_text("print(1)\n", encoding="utf-8")
            git(root, "add", ".")
            git(root, "-c", "user.email=test@example.com", "-c", "user.name=Test", "commit", "-m", "init")
            git(root, "checkout", "-b", "feature")
            (root / "a.py").write_text("print(2)\n", encoding="utf-8")
            git(root, "add", "a.py")
            git(root, "-c", "user.email=test@example.com", "-c", "user.name=Test", "commit", "-m", "change a")

            args = self._make_args(root)
            args.readme = True
            args.mkdocs = False
            with patch("ai_docs.cli_common.from_env", return_value=object()), \
                 patch("ai_docs.cli_prdiff.generate_docs") as generate:
                rc = run_prdiff(args)

        self.assertEqual(rc, 0)
        self.assertTrue(generate.call_args.kwargs["write_readme_flag"])
        self.assertFalse(generate.call_args.kwargs["write_mkdocs"])

    def test_prdiff_works_from_git_subdirectory(self):
        from ai_docs.cli_prdiff import run_prdiff

        def git(root: Path, *args: str) -> None:
            subprocess.run(
                ["git", "-C", str(root), *args],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sub = root / "pkg"
            sub.mkdir()
            git(root, "init")
            git(root, "checkout", "-b", "main")
            (sub / "a.py").write_text("print(1)\n", encoding="utf-8")
            (sub / "b.py").write_text("print(2)\n", encoding="utf-8")
            git(root, "add", ".")
            git(root, "-c", "user.email=test@example.com", "-c", "user.name=Test", "commit", "-m", "init")
            git(root, "checkout", "-b", "feature")
            (sub / "a.py").write_text("print(3)\n", encoding="utf-8")
            git(root, "add", "pkg/a.py")
            git(root, "-c", "user.email=test@example.com", "-c", "user.name=Test", "commit", "-m", "change sub a")

            with patch("ai_docs.cli_common.from_env", return_value=object()), \
                 patch("ai_docs.cli_prdiff.generate_docs") as generate:
                rc = run_prdiff(self._make_args(sub))

        self.assertEqual(rc, 0)
        kwargs = generate.call_args.kwargs
        self.assertEqual({item["path"] for item in kwargs["files"]}, {"a.py", "b.py"})
        self.assertEqual(kwargs["changed_paths"], {"a.py"})

    def test_prdiff_filters_deleted_paths_outside_scan_scope(self):
        from ai_docs.cli_prdiff import run_prdiff

        def git(root: Path, *args: str) -> None:
            subprocess.run(
                ["git", "-C", str(root), *args],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            git(root, "init")
            git(root, "checkout", "-b", "main")
            (root / "a.py").write_text("print(1)\n", encoding="utf-8")
            (root / "docs").mkdir()
            (root / "docs" / "old.md").write_text("old\n", encoding="utf-8")
            git(root, "add", ".")
            git(root, "-c", "user.email=test@example.com", "-c", "user.name=Test", "commit", "-m", "init")
            git(root, "checkout", "-b", "feature")
            (root / "a.py").write_text("print(2)\n", encoding="utf-8")
            (root / "docs" / "old.md").unlink()
            git(root, "add", "-A")
            git(root, "-c", "user.email=test@example.com", "-c", "user.name=Test", "commit", "-m", "change")

            with patch("ai_docs.cli_common.from_env", return_value=object()), \
                 patch("ai_docs.cli_prdiff.generate_docs") as generate:
                rc = run_prdiff(self._make_args(root, include=["*.py"]))

        self.assertEqual(rc, 0)
        kwargs = generate.call_args.kwargs
        self.assertEqual(kwargs["changed_paths"], {"a.py"})
        self.assertEqual(kwargs["deleted_paths"], set())

    def test_prdiff_noop_after_scan_scope_filter_does_not_create_llm(self):
        from ai_docs.cli_prdiff import run_prdiff

        def git(root: Path, *args: str) -> None:
            subprocess.run(
                ["git", "-C", str(root), *args],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            git(root, "init")
            git(root, "checkout", "-b", "main")
            (root / "docs.md").write_text("old\n", encoding="utf-8")
            git(root, "add", ".")
            git(root, "-c", "user.email=test@example.com", "-c", "user.name=Test", "commit", "-m", "init")
            git(root, "checkout", "-b", "feature")
            (root / "docs.md").write_text("new\n", encoding="utf-8")
            git(root, "add", "docs.md")
            git(root, "-c", "user.email=test@example.com", "-c", "user.name=Test", "commit", "-m", "docs")

            with patch("ai_docs.cli_prdiff.create_llm") as create_llm, \
                 patch("ai_docs.cli_prdiff.generate_docs") as generate:
                rc = run_prdiff(self._make_args(root, include=["*.py"]))

        self.assertEqual(rc, 0)
        create_llm.assert_not_called()
        generate.assert_not_called()


class RunGenerateDocsTests(unittest.TestCase):
    def test_run_generate_docs_closes_llm_in_same_event_loop(self):
        from ai_docs.cli_common import run_generate_docs

        loops = {}

        class FakeLLM:
            async def aclose(self):
                loops["close"] = asyncio.get_running_loop()

        async def fake_generate_async(**kwargs):
            loops["generate"] = asyncio.get_running_loop()

        with patch("ai_docs.cli_common.generate_docs_async", side_effect=fake_generate_async):
            run_generate_docs(llm=FakeLLM(), files=[])

        self.assertIn("generate", loops)
        self.assertIn("close", loops)
        self.assertIs(loops["generate"], loops["close"])

    def test_run_generate_docs_closes_llm_in_same_event_loop_on_error(self):
        from ai_docs.cli_common import run_generate_docs

        loops = {}

        class FakeLLM:
            async def aclose(self):
                loops["close"] = asyncio.get_running_loop()

        async def fake_generate_async(**kwargs):
            loops["generate"] = asyncio.get_running_loop()
            raise GenerationError(["failed"])

        with patch("ai_docs.cli_common.generate_docs_async", side_effect=fake_generate_async):
            with self.assertRaises(GenerationError):
                run_generate_docs(llm=FakeLLM(), files=[])

        self.assertIs(loops["generate"], loops["close"])


if __name__ == "__main__":
    unittest.main()


def test_general_help_aliases_and_readme_help(capsys):
    for args in (["help"], ["--help"], ["-h"], ["watch", "--help"], ["pr-diff", "--help"]):
        with unittest.TestCase().assertRaises(SystemExit) as result:
            parse_args(args)
        assert result.exception.code == 0
        output = " ".join(capsys.readouterr().out.split())
        if len(args) == 1:
            assert "{gen,lint,watch,pr-diff}" in output
        else:
            assert "ai-docs gen --readme --force" in output


def test_missing_source_has_clear_error_in_quiet_mode(tmp_path, capsys):
    for quiet in ([], ["--quiet"]):
        assert main(["gen", "--source", str(tmp_path / "missing"), *quiet]) == 2
        error = capsys.readouterr().err
        assert "file not found" in error
        assert "Check the file path" in error
        assert "Traceback" not in error


def test_late_missing_file_does_not_claim_scan_failure(capsys):
    with patch("ai_docs.cli._run_gen", side_effect=FileNotFoundError("missing template")):
        assert main(["gen", "--source", "."]) == 2
    error = capsys.readouterr().err
    assert "missing template" in error
    assert "source scan failed" not in error
