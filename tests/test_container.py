"""Local packaging checks; real SIF smoke rendering is in %test of the definition."""
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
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
        sections = re.split(r'^%(\w+)[^\n]*\n',definition,flags=re.M)
        for index in range(1,len(sections),2):
            if sections[index] in ('post','environment','runscript','test'):
                result = subprocess.run(['/bin/sh','-n'],input=sections[index+1],text=True,capture_output=True)
                self.assertEqual(result.returncode,0,sections[index]+': '+result.stderr)
        test_section = sections[sections.index('test')+1]
        smoke_python = test_section.split("<<'PY'\n",1)[1].split('\nPY',1)[0]
        compile(smoke_python,'container-smoke-test','exec')

    def run_batch(self, runtime='apptainer', exit_code=0):
        with tempfile.TemporaryDirectory(prefix='emdb-slurm-test-') as directory:
            root = Path(directory)
            binaries = root/'bin'; binaries.mkdir()
            project = root/'project with spaces'; project.mkdir()
            scratch = root/'scratch'; scratch.mkdir()
            image = root/'image.sif'; image.touch()
            capture = root/'capture.json'
            helper = root/'runtime.py'
            helper.write_text(
                'import json,os,sys\n'
                'from pathlib import Path\n'
                'args=sys.argv[1:]\n'
                'binds=[args[i+1] for i,a in enumerate(args) if a=="--bind"]\n'
                'scratch=next(b[:-5] for b in binds if b.endswith(":/tmp"))\n'
                'assert Path(scratch).is_dir()\n'
                'Path(os.environ["TEST_CAPTURE"]).write_text(json.dumps({"args":args,"scratch":scratch}))\n'
                'sys.exit(int(os.environ["TEST_EXIT_CODE"]))\n')
            runtime_stub = binaries/runtime
            runtime_stub.write_text('#!/bin/sh\nexec '+shlex.quote(sys.executable)+' '+shlex.quote(str(helper))+' "$@"\n')
            runtime_stub.chmod(0o755)
            srun = binaries/'srun'
            srun.write_text('#!/bin/sh\nwhile [ "$#" -gt 0 ]; do\n'
                            'case "$1" in --ntasks=*|--cpus-per-task=*|--cpu-bind=*) shift ;; *) break ;; esac\n'
                            'done\nexec "$@"\n')
            srun.chmod(0o755)
            env = {**os.environ,'PATH':str(binaries)+os.pathsep+os.environ['PATH'],
                   'SLURM_TMPDIR':str(scratch),'SLURM_JOB_ID':'1234','SLURM_CPUS_PER_TASK':'4',
                   'TEST_CAPTURE':str(capture),'TEST_EXIT_CODE':str(exit_code)}
            env.pop('CONTAINER_RUNTIME',None)
            options = ['--mrc','data/map.mrc','--format','movie','--frames','720',
                       '--chain-colours','all:green A:orange','--outdir','results']
            result = subprocess.run(['bash',str(ROOT/'slurm/molstar.sbatch'),str(image),str(project),*options],
                                    env=env,text=True,capture_output=True,timeout=10)
            self.assertEqual(result.returncode,exit_code,result.stdout+result.stderr)
            saved = json.loads(capture.read_text())
            args = saved['args']
            self.assertEqual(args[0:2],['run','--cleanenv'])
            self.assertIn(str(project.resolve())+':/work',args)
            self.assertEqual(args[args.index('--pwd')+1],'/work')
            self.assertEqual(args[-len(options):],options)
            self.assertFalse(Path(saved['scratch']).exists(),'scratch must be removed after success or failure')

    def test_slurm_apptainer_arguments_and_cleanup(self):
        self.run_batch()

    def test_slurm_singularity_fallback_and_failure_status(self):
        self.run_batch(runtime='singularity',exit_code=17)


if __name__ == '__main__':
    unittest.main()
