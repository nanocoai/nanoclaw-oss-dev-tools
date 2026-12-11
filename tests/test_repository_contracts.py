"""Keep distributed skill metadata synchronized across contributor-facing files."""
import json
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]


class RepositoryContractTests(unittest.TestCase):
    def setUp(self):
        self.skills = sorted(path.parent.name for path in (ROOT / 'skills').glob('*/SKILL.md'))
        self.readme = (ROOT / 'README.md').read_text()
        self.catalog = (ROOT / 'docs/skills-catalog.md').read_text()
        self.changelog = (ROOT / 'CHANGELOG.md').read_text()

    def test_every_distributed_skill_is_listed_in_readme_and_catalog(self):
        for name in self.skills:
            with self.subTest(skill=name):
                self.assertIn(f'[{name}](skills/{name}/SKILL.md)', self.readme)
                self.assertIn(f'[{name}](../skills/{name}/SKILL.md)', self.catalog)
                self.assertIn(f'## {name}\n', self.catalog)

    def test_plugin_metadata_matches_catalog_and_marketplace(self):
        manifest = json.loads((ROOT / '.claude-plugin/plugin.json').read_text())
        version = manifest['version']
        match = re.search(r'plugin\s+manifest version \*\*([^*]+)\*\*', self.catalog)
        self.assertIsNotNone(match, 'catalog must state the plugin manifest version')
        self.assertEqual(match.group(1), version)
        count = re.search(r'contains \*\*(\d+) skills\*\*', self.catalog)
        self.assertIsNotNone(count, 'catalog must state the distributed skill count')
        self.assertEqual(int(count.group(1)), len(self.skills))
        version_reference = re.compile(
            rf'(?m)(^## \[?{re.escape(version)}\]? - \d{{4}}-\d{{2}}-\d{{2}}$|\(plugin {re.escape(version)}\))'
        )
        self.assertRegex(
            self.changelog,
            version_reference,
            'changelog must identify the current plugin version as a milestone or dated release',
        )
        marketplace = json.loads((ROOT / '.claude-plugin/marketplace.json').read_text())
        entries = [item for item in marketplace.get('plugins', [])
                   if item.get('name') == manifest['name']]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].get('description'), manifest['description'])

    def test_skill_files_stay_under_the_contribution_line_limit(self):
        for name in self.skills:
            with self.subTest(skill=name):
                lines = len((ROOT / 'skills' / name / 'SKILL.md').read_text().splitlines())
                self.assertLess(lines, 500, 'move detail into references/ (see CONTRIBUTING.md)')

    def test_relative_links_and_anchors_resolve(self):
        """Inline and reference-style links outside code fences must stay inside
        the repository and name a real file and, for Markdown, a real heading."""
        documents = [ROOT / 'README.md', *(ROOT / 'docs').rglob('*.md'), *(ROOT / 'skills').rglob('*.md')]

        def prose(path):
            return re.sub(r'(?ms)^[ \t]*```.*?^[ \t]*```[ \t]*$', '', path.read_text())

        def anchors(path):
            found, seen = set(), {}
            for heading in re.findall(r'(?m)^#{1,6} (.+)$', prose(path)):
                slug = re.sub(r'[^\w\- ]', '', re.sub(r'[`*]', '', heading.strip().lower())).replace(' ', '-')
                count = seen.get(slug, 0)
                seen[slug] = count + 1
                found.add(slug if count == 0 else f'{slug}-{count}')
            return found

        for document in documents:
            text = prose(document)
            targets = re.findall(r'\]\(([^)\s]+)\)', text)
            targets += re.findall(r'(?m)^[ \t]*\[[^\]]+\]:[ \t]+(\S+)', text)
            for target in targets:
                if re.match(r'[a-z][a-z0-9+.-]*:', target):
                    continue
                path, _, fragment = target.partition('#')
                with self.subTest(document=str(document.relative_to(ROOT)), link=target):
                    self.assertFalse(path.startswith('/'), 'use a relative link')
                    resolved = (document.parent / path).resolve() if path else document
                    self.assertTrue(resolved.is_relative_to(ROOT), 'link leaves the repository')
                    self.assertTrue(resolved.exists(), 'link target is missing')
                    if fragment and resolved.suffix == '.md':
                        self.assertIn(fragment, anchors(resolved), 'heading anchor is missing')


if __name__ == '__main__':
    unittest.main()
