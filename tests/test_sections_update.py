import asyncio
import html
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

from ai_docs.generator_sections import build_sections
from ai_docs.generator_shared import config_doc_path, module_doc_path


class FakeLLM:
    model = 'gpt-4o'

    def __init__(self):
        self.messages = []

    async def chat(self, messages, cache=None):
        self.messages.append(messages)
        return 'Content'


def run_sections(root, llm, changes=None, force=None, language='en', budget=2000):
    summary = root / 'summary.txt'
    summary.write_text('Some module information.', encoding='utf-8')
    files = {'app.py': {'type': 'code', 'domains': ['docker'], 'summary_path': str(summary),
                        'module_summary_path': str(summary)}}
    return asyncio.run(build_sections(files, changes or {}, {}, {}, root / 'docs', llm, {}, language,
                                      threads=1, input_budget=budget, force_sections=force))


def write_pages(root, result):
    for name, content in result.docs_files.items():
        path = root / 'docs' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')


def test_unchanged_small_project_and_requested_regeneration(tmp_path):
    llm = FakeLLM()
    result = run_sections(tmp_path, llm)
    write_pages(tmp_path, result)
    llm.messages.clear()
    run_sections(tmp_path, llm)
    assert not llm.messages
    run_sections(tmp_path, llm, force={'index'})
    assert len(llm.messages) == 1
    llm.messages.clear()
    (tmp_path / 'docs' / 'runtime.md').unlink()
    run_sections(tmp_path, llm)
    assert len(llm.messages) == 1
    llm.messages.clear()
    run_sections(tmp_path, llm, changes={'app.py': {'type': 'code'}})
    assert len(llm.messages) > 1


def test_index_prompt_and_changes_link_in_both_languages(tmp_path):
    for language in ('ru', 'en'):
        root = tmp_path / language
        root.mkdir()
        llm = FakeLLM()
        result = run_sections(root, llm, language=language)
        prompt = next(m[0]['content'] for m in llm.messages if 'Documentation' in m[0]['content'] or 'Документация проекта' in m[0]['content'])
        assert ('quick start' if language == 'en' else 'быстрый старт') in prompt
        assert '(changes.md)' in result.docs_files['index.md']


def test_mkdocs_special_character_links(tmp_path):
    docs = tmp_path / 'docs'
    docs.mkdir()
    summary = tmp_path / 'summary.txt'
    summary.write_text('Summary', encoding='utf-8')
    path = 'folder/a #?% (b).py'
    config = 'folder/c #?% (b).yaml'
    files = {path: {'type': 'code', 'module_summary_path': str(summary)},
             config: {'type': 'config', 'config_summary_path': str(summary)}}
    result = asyncio.run(build_sections(files, {}, {}, {}, docs, FakeLLM(), {}, 'en', 1, 2000,
                                        source_url='https://example.com/src/'))
    write_pages(tmp_path, result)
    (tmp_path / 'mkdocs.yml').write_text('site_name: Test\ndocs_dir: docs\nsite_dir: site\n', encoding='utf-8')
    subprocess.run([sys.executable, '-m', 'mkdocs', 'build', '-f', str(tmp_path / 'mkdocs.yml')],
                   check=True, capture_output=True, text=True)
    for section, doc in [('modules', module_doc_path(path)), ('configs', config_doc_path(config))]:
        text = (tmp_path / 'site' / section / 'index.html').read_text(encoding='utf-8')
        hrefs = [html.unescape(h) for h in re.findall(r'href="([^"]+)"', text)]
        expected = Path(doc).relative_to(section).with_suffix('')
        assert any(unquote(h).rstrip('/') == str(expected) for h in hrefs), hrefs
        target = tmp_path / 'site' / Path(doc).with_suffix('') / 'index.html'
        assert target.exists()
        target_html = target.read_text(encoding='utf-8')
        assert 'https://example.com/src/folder/' in target_html
        assert '%23%3F%25%20%28b%29' in target_html


def test_toc_labels_with_brackets_are_links():
    import markdown
    from ai_docs.generator_sections import _format_module_toc_line
    from ai_docs.generator_shared import _format_config_toc_line

    for formatter, path in ((_format_module_toc_line, 'modules/a.md'), (_format_config_toc_line, 'configs/a.md')):
        rendered = markdown.markdown(formatter((path, 'a[b].py')))
        assert '<a href="a.md">a[b].py</a>' in rendered
