import unittest

from ai_docs.changes import format_changes_md


class ChangesTests(unittest.TestCase):
    def test_format_changes_md(self):
        added = {"a.txt": {}, "b.txt": {}}
        modified = {"c.txt": {}}
        deleted = {}
        regenerated = ["Архитектура", "Docker"]
        summary = "Кратко о изменениях."
        md = format_changes_md(added, modified, deleted, regenerated, summary)
        self.assertIn("Добавленные файлы", md)
        self.assertIn("a.txt", md)
        self.assertIn("Изменённые файлы", md)
        self.assertIn("c.txt", md)
        self.assertIn("Перегенерированные разделы", md)
        self.assertIn("Архитектура", md)
        self.assertIn("Краткое резюме", md)

    def test_format_changes_md_english(self):
        added = {"a.txt": {}}
        modified = {}
        deleted = {"old.txt": {}}
        regenerated = []
        summary = "Brief change summary."
        md = format_changes_md(added, modified, deleted, regenerated, summary, language="en")
        self.assertIn("# Changes since last generation", md)
        self.assertIn("## Added files", md)
        self.assertIn("- a.txt", md)
        self.assertIn("## Modified files\n\n- none", md)
        self.assertIn("## Deleted files", md)
        self.assertIn("- old.txt", md)
        self.assertIn("## Regenerated sections\n\n- none", md)
        self.assertIn("## Summary\n\nBrief change summary.", md)


if __name__ == "__main__":
    unittest.main()
