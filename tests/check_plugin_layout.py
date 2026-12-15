import json
import unittest
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib  # Python 3.10


ROOT = Path(__file__).resolve().parents[1]


def read_manifest(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


class PackagingTests(unittest.TestCase):
    def test_manifests_agree_on_version_and_license(self):
        portable = read_manifest("plugin.json")
        for filename in (".claude-plugin/plugin.json", ".codex-plugin/plugin.json", "package.json"):
            with self.subTest(filename=filename):
                manifest = read_manifest(filename)
                self.assertEqual(manifest["version"], portable["version"])
                self.assertEqual(manifest["license"], portable["license"])
                if filename != "package.json":
                    self.assertEqual(manifest["name"], portable["name"])
        with (ROOT / "pyproject.toml").open("rb") as metadata:
            project = tomllib.load(metadata)["project"]
        self.assertEqual(project["version"], portable["version"])

    def test_marketplaces_resolve_the_shared_skill(self):
        portable = read_manifest("plugin.json")
        claude = read_manifest(".claude-plugin/marketplace.json")
        codex = read_manifest(".agents/plugins/marketplace.json")
        for market in (claude, codex):
            self.assertEqual(market["name"], "loop-engineering-local")
            self.assertEqual(market["plugins"][0]["name"], portable["name"])
        self.assertEqual(claude["plugins"][0]["source"], "./")
        self.assertEqual(codex["plugins"][0]["source"], {"source": "local", "path": "./"})

        skills = read_manifest(".codex-plugin/plugin.json")["skills"]
        self.assertEqual(skills, "./skills")
        skill = ROOT / skills / portable["name"] / "SKILL.md"
        self.assertTrue(skill.read_text(encoding="utf-8").startswith(f"---\nname: {portable['name']}\n"))


if __name__ == "__main__":
    unittest.main()
