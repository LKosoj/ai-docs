import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ai_docs.scanner as scanner_module
from ai_docs.domain_rules import FIXED_INCLUDE_PATTERNS
from ai_docs.generator_cache import build_file_map
from ai_docs.scanner import build_scan_scope, path_in_scan_scope, scan_source


class ScannerTests(unittest.TestCase):
    def test_scan_local_dir_preserves_case_and_dockerfile(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "app.py").write_text("print('hi')", encoding="utf-8")
            (root / "Dockerfile").write_text("FROM python:3.11", encoding="utf-8")
            case_dir = root / "Src"
            case_dir.mkdir()
            (case_dir / "CaseSensitive.py").write_text("print('case')", encoding="utf-8")
            (root / ".gitignore").write_text("ignored.txt\n", encoding="utf-8")
            (root / ".build_ignore").write_text("build/**\n", encoding="utf-8")
            (root / "ignored.txt").write_text("secret", encoding="utf-8")
            (root / "build" / "ignored.py").parent.mkdir(parents=True, exist_ok=True)
            (root / "build" / "ignored.py").write_text("print('no')", encoding="utf-8")
            node_modules_dir = root / "node_modules" / "pkg"
            node_modules_dir.mkdir(parents=True)
            (node_modules_dir / "ignored.py").write_text("print('no')", encoding="utf-8")

            result = scan_source(str(root), workers=2)
            paths = {f["path"] for f in result.files}
            self.assertIn("app.py", paths)
            self.assertIn("Dockerfile", paths)
            self.assertIn("Src/CaseSensitive.py", paths)
            self.assertNotIn("ignored.txt", paths)
            self.assertNotIn("build/ignored.py", paths)
            self.assertNotIn("node_modules/pkg/ignored.py", paths)

    def test_scan_prunes_heavy_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "app.py").write_text("print('hi')", encoding="utf-8")
            heavy_dir = root / "node_modules" / "pkg"
            heavy_dir.mkdir(parents=True)
            (heavy_dir / "ignored.py").write_text("print('no')", encoding="utf-8")
            seen_root_dirnames = None

            original_walk = scanner_module.os.walk

            def recording_walk(*args, **kwargs):
                nonlocal seen_root_dirnames
                for dirpath, dirnames, filenames in original_walk(*args, **kwargs):
                    if Path(dirpath) == root:
                        seen_root_dirnames = dirnames
                    yield dirpath, dirnames, filenames

            with patch("ai_docs.scanner.os.walk", side_effect=recording_walk):
                result = scan_source(str(root), workers=1)

            paths = {f["path"] for f in result.files}
            self.assertIn("app.py", paths)
            self.assertNotIn("node_modules/pkg/ignored.py", paths)
            self.assertIsNotNone(seen_root_dirnames)
            self.assertNotIn("node_modules", seen_root_dirnames)

    def test_scan_does_not_create_default_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "app.py").write_text("print('hi')", encoding="utf-8")

            scan_source(str(root), workers=1)

            self.assertFalse((root / ".ai-docs.yaml").exists())

    def test_scan_includes_github_workflows_as_ci(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workflow = root / ".github" / "workflows" / "build.yml"
            workflow.parent.mkdir(parents=True)
            workflow.write_text("name: ci\non: [push]\njobs: {}\n", encoding="utf-8")

            result = scan_source(str(root), workers=1)
            records = {f["path"]: f for f in result.files}

            self.assertIn(".github/workflows/build.yml", records)
            self.assertEqual(records[".github/workflows/build.yml"]["type"], "ci")
            self.assertIn("ci", records[".github/workflows/build.yml"]["domains"])

    def test_scan_keeps_application_code_with_ambiguous_infra_markers_as_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = {
                "app/tasks/worker.py": "def run():\n    return None\n",
                "app/gateway/api.py": "def handler():\n    return None\n",
                "src/s3util/helper.py": "def build_key():\n    return 'key'\n",
            }
            for rel_path, content in files.items():
                path = root / rel_path
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")

            result = scan_source(str(root), workers=1)
            records = {f["path"]: f for f in result.files}

            self.assertEqual(records["app/tasks/worker.py"]["type"], "code")
            self.assertNotIn("ansible", records["app/tasks/worker.py"]["domains"])
            self.assertEqual(records["app/gateway/api.py"]["type"], "code")
            self.assertNotIn("service_mesh", records["app/gateway/api.py"]["domains"])
            self.assertEqual(records["src/s3util/helper.py"]["type"], "code")
            self.assertNotIn("data_storage", records["src/s3util/helper.py"]["domains"])

    def test_scan_preserves_real_infra_and_ci_classification(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workflow = root / ".github" / "workflows" / "build.yml"
            workflow.parent.mkdir(parents=True)
            workflow.write_text("name: ci\non: [push]\njobs: {}\n", encoding="utf-8")
            k8s = root / "deploy" / "k8s" / "deployment.yaml"
            k8s.parent.mkdir(parents=True)
            k8s.write_text("apiVersion: apps/v1\nkind: Deployment\n", encoding="utf-8")
            ansible = root / "roles" / "web" / "tasks" / "main.yml"
            ansible.parent.mkdir(parents=True)
            ansible.write_text("- name: install\n  apt:\n    name: nginx\n", encoding="utf-8")
            ansible_defaults = root / "roles" / "web" / "defaults" / "main.yml"
            ansible_defaults.parent.mkdir(parents=True)
            ansible_defaults.write_text("nginx_port: 80\n", encoding="utf-8")
            storage = root / "infra" / "s3" / "bucket.yaml"
            storage.parent.mkdir(parents=True)
            storage.write_text("bucket: docs\n", encoding="utf-8")

            result = scan_source(str(root), workers=1)
            records = {f["path"]: f for f in result.files}

            self.assertEqual(records[".github/workflows/build.yml"]["type"], "ci")
            self.assertIn("ci", records[".github/workflows/build.yml"]["domains"])
            self.assertEqual(records["deploy/k8s/deployment.yaml"]["type"], "infra")
            self.assertIn("kubernetes", records["deploy/k8s/deployment.yaml"]["domains"])
            self.assertEqual(records["roles/web/tasks/main.yml"]["type"], "infra")
            self.assertIn("ansible", records["roles/web/tasks/main.yml"]["domains"])
            self.assertEqual(records["roles/web/defaults/main.yml"]["type"], "infra")
            self.assertIn("ansible", records["roles/web/defaults/main.yml"]["domains"])
            self.assertEqual(records["infra/s3/bucket.yaml"]["type"], "infra")
            self.assertIn("data_storage", records["infra/s3/bucket.yaml"]["domains"])

    def test_scan_hash_uses_original_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "first.py").write_bytes(b"\xffprint(1)\n")
            (root / "second.py").write_bytes(b"\xfeprint(1)\n")

            result = scan_source(str(root), workers=1)
            records = {f["path"]: f for f in result.files}

            self.assertEqual(records["first.py"]["content"], records["second.py"]["content"])
            self.assertNotEqual(records["first.py"]["hash"], records["second.py"]["hash"])
            self.assertIn("decode_error", records["first.py"])
            self.assertIn("invalid bytes ignored", records["first.py"]["decode_error"])
            file_map = build_file_map(result.files)
            self.assertIn("decode_error", file_map["first.py"])

    def test_scanner_uses_shared_fixed_include_patterns(self):
        self.assertIs(scanner_module.FIXED_INCLUDE_PATTERNS, FIXED_INCLUDE_PATTERNS)
        self.assertIn(".gitlab-ci.yml", scanner_module.FIXED_INCLUDE_PATTERNS)

    def test_custom_exclude_extends_default_excludes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "app.py").write_text("print('hi')", encoding="utf-8")
            (root / "mkdocs.yml").write_text("site_name: demo\n", encoding="utf-8")
            (root / "debug.log").write_text("noise\n", encoding="utf-8")

            result = scan_source(str(root), exclude={"*.log"}, workers=1)
            paths = {f["path"] for f in result.files}

            self.assertIn("app.py", paths)
            self.assertNotIn("mkdocs.yml", paths)
            self.assertNotIn("debug.log", paths)
            self.assertTrue(path_in_scan_scope(root, "app.py", exclude={"*.log"}))
            self.assertFalse(path_in_scan_scope(root, "mkdocs.yml", exclude={"*.log"}))
            self.assertFalse(path_in_scan_scope(root, "debug.log", exclude={"*.log"}))

    def test_url_scan_cleans_tempdir_when_scan_fails(self):
        tmp_root = Path(tempfile.mkdtemp())
        (tmp_root / "app.py").write_text("print('hi')", encoding="utf-8")

        with patch("ai_docs.scanner._clone_repo", return_value=(tmp_root, "repo")), \
             patch("ai_docs.scanner._scan_directory", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                scan_source("https://example.com/repo.git", workers=1)

        self.assertFalse(tmp_root.exists())

    def test_build_scan_scope_reuses_loaded_ignore_specs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".gitignore").write_text("ignored.py\n", encoding="utf-8")

            with patch("ai_docs.scanner._load_ignore_specs", wraps=scanner_module._load_ignore_specs) as load_ignore:
                scope = build_scan_scope(root)
                self.assertTrue(scope.includes("app.py"))
                self.assertFalse(scope.includes("ignored.py"))

            load_ignore.assert_called_once_with(root)

    def test_scan_prunes_directory_patterns_from_gitignore(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".gitignore").write_text("logs/\n", encoding="utf-8")
            (root / "app.py").write_text("print('hi')", encoding="utf-8")
            logs_dir = root / "logs" / "nested"
            logs_dir.mkdir(parents=True)
            (logs_dir / "trace.py").write_text("print('trace')", encoding="utf-8")

            scope = build_scan_scope(root)
            self.assertTrue(
                scanner_module._should_prune_dir("logs", scope.exclude_spec, scope.ignore_specs)
            )

            visited_dirs = []
            seen_root_dirnames = None
            original_walk = scanner_module.os.walk

            def recording_walk(*args, **kwargs):
                nonlocal seen_root_dirnames
                for dirpath, dirnames, filenames in original_walk(*args, **kwargs):
                    visited_dirs.append(Path(dirpath))
                    if Path(dirpath) == root:
                        seen_root_dirnames = dirnames
                    yield dirpath, dirnames, filenames

            with patch("ai_docs.scanner.os.walk", side_effect=recording_walk):
                result = scan_source(str(root), workers=1)

            paths = {f["path"] for f in result.files}
            self.assertIn("app.py", paths)
            self.assertNotIn("logs/nested/trace.py", paths)
            self.assertIsNotNone(seen_root_dirnames)
            self.assertNotIn("logs", seen_root_dirnames)
            self.assertNotIn(root / "logs", visited_dirs)
            self.assertNotIn(logs_dir, visited_dirs)

    def test_clone_repo_preserves_git_substring_in_repo_name(self):
        with patch("ai_docs.scanner.subprocess.check_call") as check_call:
            tmpdir, repo_name = scanner_module._clone_repo("https://example.com/org/my.github.repo.git")
        try:
            check_call.assert_called_once()
            self.assertEqual(repo_name, "my.github.repo")
        finally:
            if tmpdir.exists():
                scanner_module.shutil.rmtree(tmpdir, ignore_errors=True)

    def test_scan_preserves_gitignore_allowlist_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".gitignore").write_text("*\n!src/\n!src/app.py\n", encoding="utf-8")
            (root / "ignored.py").write_text("print('no')", encoding="utf-8")
            src_dir = root / "src"
            src_dir.mkdir()
            (src_dir / "app.py").write_text("print('yes')", encoding="utf-8")
            (src_dir / "other.py").write_text("print('no')", encoding="utf-8")

            scope = build_scan_scope(root)
            self.assertFalse(
                scanner_module._should_prune_dir("src", scope.exclude_spec, scope.ignore_specs)
            )

            result = scan_source(str(root), workers=1)
            paths = {f["path"] for f in result.files}
            self.assertIn("src/app.py", paths)
            self.assertNotIn("ignored.py", paths)

    def test_scan_preserves_negated_file_inside_ignored_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".gitignore").write_text("logs/**\n!logs/keep.py\n", encoding="utf-8")
            (root / "app.py").write_text("print('hi')", encoding="utf-8")
            logs_dir = root / "logs"
            logs_dir.mkdir()
            (logs_dir / "keep.py").write_text("print('keep')", encoding="utf-8")
            (logs_dir / "drop.py").write_text("print('drop')", encoding="utf-8")

            scope = build_scan_scope(root)
            self.assertFalse(
                scanner_module._should_prune_dir("logs", scope.exclude_spec, scope.ignore_specs)
            )

            result = scan_source(str(root), workers=1)
            paths = {f["path"] for f in result.files}
            self.assertIn("app.py", paths)
            self.assertIn("logs/keep.py", paths)
            self.assertNotIn("logs/drop.py", paths)


if __name__ == "__main__":
    unittest.main()


def test_nested_gitignore_secrets_and_configured_extensions(tmp_path):
    (tmp_path / '.gitignore').write_text('*.py\n', encoding='utf-8')
    sub = tmp_path / 'sub'
    sub.mkdir()
    (sub / '.gitignore').write_text('!keep.py\nlocal.foo\n', encoding='utf-8')
    (tmp_path / '.ai-docs.yaml').write_text(
        'code_extensions: [foo, py]\ndoc_extensions: [bar]\nconfig_extensions: [baz, env]\n', encoding='utf-8'
    )
    for name in ['keep.py', 'drop.py', 'local.foo', 'code.foo', 'doc.bar', 'config.baz',
                 '.env', 'secret.env', '.env.local', '.env.example']:
        (sub / name).write_text('content', encoding='utf-8')
    result = scanner_module.scan_source(str(tmp_path), workers=1)
    files = {f['path']: f['type'] for f in result.files}
    assert files['sub/keep.py'] == 'code'
    assert files['sub/code.foo'] == 'code'
    assert files['sub/doc.bar'] == 'docs'
    assert files['sub/config.baz'] == 'config'
    assert 'sub/.env.example' in files
    assert not {'sub/drop.py', 'sub/local.foo', 'sub/.env', 'sub/secret.env', 'sub/.env.local'} & files.keys()
    scope = scanner_module.build_scan_scope(tmp_path)
    assert scope.includes('sub/keep.py')
    assert not scope.includes('sub/drop.py')
    assert not scope.includes('sub/.env.local')


def test_ignored_parent_blocks_child_negation_but_glob_contents_allow_it(tmp_path):
    root = tmp_path
    (root / 'logs').mkdir()
    (root / 'logs' / 'keep.py').write_text('pass')
    (root / 'logs' / '.gitignore').write_text('!keep.py\n')
    (root / '.gitignore').write_text('logs/\n!logs/keep.py\n')
    assert 'logs/keep.py' not in {item['path'] for item in scan_source(str(root)).files}
    (root / '.gitignore').write_text('logs/**\n!logs/keep.py\n')
    assert 'logs/keep.py' in {item['path'] for item in scan_source(str(root)).files}


def test_custom_extensions_keep_types_in_infra_directories(tmp_path):
    (tmp_path / '.ai-docs.yaml').write_text('config_extensions: [baz]\ndoc_extensions: [bar]\n')
    folder = tmp_path / 'terraform'
    folder.mkdir()
    (folder / 'settings.baz').write_text('settings')
    (folder / 'readme.bar').write_text('docs')
    records = {item['path']: item['type'] for item in scan_source(str(tmp_path)).files}
    assert records['terraform/settings.baz'] == 'config'
    assert records['terraform/readme.bar'] == 'docs'
