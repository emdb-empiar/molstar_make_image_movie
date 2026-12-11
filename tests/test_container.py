"""Local packaging checks; real SIF smoke rendering is in %test of the definition."""
import json
from pathlib import Path
import re
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ContainerPackagingTests(unittest.TestCase):
    def test_definition_uses_matching_browser_image_and_existing_sources(self):
        definition = (ROOT/'Singularity.molstar.def').read_text()
        docker = (ROOT/'Dockerfile.molstar').read_text()
        image = re.search(r'^From: (.+)$',definition,re.M).group(1)
        self.assertEqual(image,re.search(r'^FROM (.+)$',docker,re.M).group(1))
        playwright = json.loads((ROOT/'molstar-renderer/package.json').read_text())['dependencies']['playwright']
        self.assertIn(':v'+playwright+'-noble',image)
        files = definition.split('%files\n',1)[1].split('%post',1)[0]
        for line in files.splitlines():
            if line.strip():
                source,destination = line.split()
                self.assertTrue((ROOT/source).is_file(),source)
                self.assertTrue(destination.startswith('/app/'))
        # Every local renderer import must be included in both container recipes.
        # Otherwise a new browser module can work locally but fail when bundled in a SIF.
        for module in (ROOT/'molstar-renderer').iterdir():
            if module.suffix not in ('.js', '.mjs'):
                continue
            for name in re.findall(r"from ['\"](\./[^'\"]+)['\"]", module.read_text()):
                dependency = module.parent / name
                if not dependency.suffix:
                    dependency = dependency.with_suffix('.js')
                source = dependency.relative_to(ROOT).as_posix()
                self.assertIn(source, files)
                self.assertIn(source, docker)
        sections = re.split(r'^%(\w+)[^\n]*\n',definition,flags=re.M)
        for index in range(1,len(sections),2):
            if sections[index] in ('post','environment','runscript','test'):
                result = subprocess.run(['/bin/sh','-n'],input=sections[index+1],text=True,capture_output=True)
                self.assertEqual(result.returncode,0,sections[index]+': '+result.stderr)
        test_section = sections[sections.index('test')+1]
        smoke_python = test_section.split("<<'PY'\n",1)[1].split('\nPY',1)[0]
        compile(smoke_python,'container-smoke-test','exec')

if __name__ == '__main__':
    unittest.main()
