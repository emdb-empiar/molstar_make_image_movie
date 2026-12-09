"""Run with python -m unittest discover -s tests -v.

Set EMDB_RENDER_TESTS=1 for real Chromium/FFmpeg integration checks.
Optional overrides: EMDB_NODE, EMDB_BROWSER, EMDB_FFMPEG.
"""
import gzip
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from contextlib import redirect_stdout
from io import StringIO

import mrcfile
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'emdb.molstar_make_image_movie.py'
spec = importlib.util.spec_from_file_location('emdb_molstar', SCRIPT)
renderer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(renderer)


class RendererTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='emdb-test-')
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name).resolve()
        z, y, x = np.mgrid[-16:16, -16:16, -16:16]
        self.data = np.exp(-(x*x/45 + y*y/75 + z*z/110)).astype('float32')
        self.map = self.folder / 'emd_fixture.mrc'
        with mrcfile.new(self.map) as m:
            m.set_data(self.data)
            m.voxel_size = 1
        # The distributed EMDB filename form is .map.gz (not just .mrc.gz).
        # Keep this exact extension in the regression fixture so both contour
        # selection and the renderer recipe exercise the documented input form.
        self.gzmap = self.folder / 'emd_fixture.map.gz'
        with gzip.open(self.gzmap, 'wb') as f:
            f.write(self.map.read_bytes())

    def run_cli(self, *args, success=True):
        cmd = [sys.executable, str(SCRIPT), '--mrc', str(self.gzmap), '--outdir', str(self.folder), *args]
        result = subprocess.run(cmd, text=True, capture_output=True, timeout=180)
        if success:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0)
        return result

    def test_contour_methods_match_original_formulas_and_gzip(self):
        d = self.data
        expected = {'rmsd': d.mean()+3*d.std(), 'p99': np.percentile(d,99),
                    'hybrid': min(d.mean()+3*d.std(), np.percentile(d,99)),
                    '3sig': 3*d.std(), '6sig': 6*d.std(), '9sig': 9*d.std(), 'abs30': .3*d.max()}
        for method, level in expected.items():
            for path in (self.map, self.gzmap):
                with self.subTest(method=method, compressed=path == self.gzmap):
                    self.assertAlmostEqual(renderer.compute_contour(path, method), float(level), places=6)

    def test_script_only_replay_and_input_preservation(self):
        before = self.map.read_bytes()
        result = self.run_cli('--format', 'both', '--script-only', '--turnxyz=-90,15,30', '--label', '--transparent')
        self.assertIn('Contour selection elapsed:', result.stdout)
        self.assertIn('Total elapsed:', result.stdout)
        self.assertIn('Peak memory (sampled process-tree RSS):', result.stdout)
        scenes = sorted(self.folder.glob('*_script.json'))
        self.assertEqual(len(scenes), 4)
        movie = json.loads((self.folder/'emd_fixture_molstar_movie_script.json').read_text())
        image = json.loads((self.folder/'emd_fixture_molstar_image_script.json').read_text())
        self.assertEqual(movie['turns'], [['x',-90],['y',15],['z',30]])
        self.assertEqual((movie['frames'],movie['fps']), (720,25))
        self.assertFalse(movie['transparent'])
        self.assertTrue(image['transparent'])
        self.assertEqual(image['mrc'], str(self.gzmap))
        self.assertEqual(image['framing'], 'auto')
        self.assertEqual(image['framePadding'], 0.05)
        self.assertEqual(self.map.read_bytes(), before)
        self.assertFalse(list(self.folder.glob('*.png')))
        self.assertIn('not rendered', (self.folder/'emd_fixture_molstar_summary.txt').read_text())

    def test_validation_and_mit_override(self):
        for args in [('--colour','chain'), ('--turnxz','nan,0'), ('--frames','0'), ('--contour','inf'),
                     ('--chain-colours','A:red'), ('--auto-contour','MIT'),
                     ('--frame-padding','-0.1'), ('--frame-padding','0.5')]:
            self.run_cli(*args, '--script-only', success=False)
        self.run_cli('--auto-contour','MIT','--contour','0.2','--script-only')
        with self.assertRaises(ValueError):
            renderer.chain_colours('A:red A:blue')

    def test_preview_routes_without_rendering_or_changing_saved_recipe(self):
        for flags, mode in [(['--preview'], '--session'), (['--preview', 'browser'], '--open-browser')]:
            with self.subTest(flags=flags):
                p = renderer.parser()
                args = p.parse_args(['--mrc', str(self.map), '--outdir', str(self.folder),
                                     '--contour', '0.2', '--format', 'both', *flags])
                with patch.object(renderer.subprocess, 'run') as launch, redirect_stdout(StringIO()):
                    renderer.run(args, p)
                self.assertEqual(launch.call_count, 2)
                for call in launch.call_args_list:
                    self.assertEqual(call.args[0][-1], mode)
                    recipe = json.loads(Path(call.args[0][-2]).read_text())
                    self.assertNotIn('sessionOnly', recipe)
                    self.assertEqual(recipe['contour'], 0.2)
                summary = (self.folder/'emd_fixture_molstar_summary.txt').read_text()
                self.assertIn('Previewed (not rendered)', summary)
                self.assertNotIn('Created:', summary)
                self.assertFalse(list(self.folder.glob('*.png')))
                self.assertFalse(list(self.folder.glob('*.mov')))

    def test_preview_rejects_script_only(self):
        result = self.run_cli('--preview', '--script-only', success=False)
        self.assertIn('--preview cannot be combined with --script-only', result.stderr)

    def test_memory_report_includes_children_and_grandchildren(self):
        import psutil
        # Commit real RAM in two generations of child processes, keeping both
        # alive until the monitor has sampled their simultaneous memory usage.
        grandchild = "import sys; data=bytearray(b'x')*(48*1024*1024); print('ready',flush=True); sys.stdin.read(1)"
        child_code = ("import subprocess,sys; data=bytearray(b'x')*(32*1024*1024); "
                      f"p=subprocess.Popen([sys.executable,'-c',{grandchild!r}],stdin=subprocess.PIPE,stdout=subprocess.PIPE); "
                      "assert p.stdout.readline().strip()==b'ready'; print('ready',flush=True); "
                      "sys.stdin.read(1); p.communicate(b'x')")
        baseline = psutil.Process().memory_info().rss
        log = StringIO()
        with redirect_stdout(log), renderer.ResourceUsage(interval=0.02) as usage:
            if usage.partial:
                self.skipTest('OS restricts process-tree memory access')
            child = subprocess.Popen([sys.executable,'-c',child_code],stdin=subprocess.PIPE,stdout=subprocess.PIPE)
            try:
                self.assertEqual(child.stdout.readline().strip(), b'ready')
                # Exercise the background sampling thread while the tree is alive.
                deadline = time.monotonic() + 3
                while usage.peak_bytes < baseline + 70*1024**2 and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertGreater(usage.peak_bytes, baseline + 70*1024**2)
            finally:
                child.communicate(b'x', timeout=5)
        self.assertIn('Peak memory (sampled process-tree RSS):', log.getvalue())
        self.assertIn('Total elapsed:', log.getvalue())

    def test_denied_process_access_marks_report_partial(self):
        usage = renderer.ResourceUsage()
        log = StringIO()
        with patch.object(usage.root, 'children', side_effect=PermissionError('restricted')):
            with redirect_stdout(log), usage:
                pass
        self.assertTrue(usage.partial)
        self.assertIn('Memory report is partial', log.getvalue())

    def test_failed_render_still_reports_resources_without_summary(self):
        result = self.run_cli('--contour','0.2','--node',str(self.folder/'missing-node'),
                              '--no-summary', success=False)
        self.assertIn('Image elapsed:', result.stdout)
        self.assertIn('Total elapsed (failed):', result.stdout)
        self.assertIn('Peak memory (sampled process-tree RSS):', result.stdout)
        self.assertFalse(list(self.folder.glob('*_summary.txt')))

    @unittest.skipUnless(os.getenv('EMDB_RENDER_TESTS'), 'set EMDB_RENDER_TESTS=1 to launch Chromium')
    def test_framing_fills_wide_and_portrait_images_and_includes_model(self):
        from PIL import Image
        opts = ['--node',os.getenv('EMDB_NODE','node'),'--supersample','1','--contour','0.2','--transparent']
        if os.getenv('EMDB_BROWSER'):
            opts += ['--browser',os.environ['EMDB_BROWSER']]
        if os.getenv('EMDB_NO_SANDBOX'):
            opts += ['--no-sandbox']
        # The model is deliberately outside the map. Framing must include both.
        model = self.folder/'outside.pdb'
        lines = []
        for i in range(1,25):
            x,y,z = 65+3*np.cos(i*.5),16+3*np.sin(i*.5),3+i
            lines.append(f'ATOM  {i:5d}  CA  ALA A{i:4d}    {x:8.3f}{y:8.3f}{z:8.3f}  1.00 20.00           C  ')
        model.write_text('\n'.join(lines)+'\nEND\n')
        for width,height,extra in [(320,160,[]),(160,320,[]),(320,160,['--model',str(model)])]:
            with self.subTest(size=(width,height),model=bool(extra)):
                result = self.run_cli(*opts,'--width',str(width),'--height',str(height),'--turnxyz=25,35,15',*extra)
                if extra:
                    self.assertIn('"objects":2',result.stdout)
                with Image.open(self.folder/'emd_fixture_molstar_image.png') as im:
                    yy,xx=np.where(np.asarray(im.getchannel('A'))>128)
                    self.assertGreater(xx.min(),width*.02)
                    self.assertLess(xx.max(),width*.98)
                    self.assertGreater(yy.min(),height*.02)
                    self.assertLess(yy.max(),height*.98)
                    occupancy=max((xx.max()-xx.min()+1)/width,(yy.max()-yy.min()+1)/height)
                    self.assertGreater(occupancy,.85)
                    self.assertLess(occupancy,.95)
                    if extra:
                        # Map and remote model should form two separately visible clusters.
                        columns=np.count_nonzero(np.asarray(im.getchannel('A'))>128,axis=0)
                        self.assertGreater(np.count_nonzero(columns[:width//2]),10)
                        self.assertGreater(np.count_nonzero(columns[width//2:]),10)
        result = self.run_cli(*opts,'--width','320','--height','160','--framing','sphere')
        self.assertIn('"mode":"sphere"',result.stdout)

    @unittest.skipUnless(os.getenv('EMDB_RENDER_TESTS'), 'set EMDB_RENDER_TESTS=1 to launch Chromium')
    def test_real_images_chain_zones_and_all_movie_encoders(self):
        from PIL import Image
        import imageio_ffmpeg
        opts = ['--node',os.getenv('EMDB_NODE','node'),'--width','161','--height','120','--supersample','1','--contour','0.2']
        if os.getenv('EMDB_BROWSER'):
            opts += ['--browser',os.environ['EMDB_BROWSER']]
        if os.getenv('EMDB_NO_SANDBOX'):
            opts += ['--no-sandbox']
        self.run_cli(*opts,'--transparent','--label')
        image = self.folder/'emd_fixture_molstar_image.png'
        with Image.open(image) as im:
            self.assertEqual(im.size,(161,120))
            self.assertEqual(im.mode,'RGBA')
            self.assertEqual(im.getchannel('A').getextrema(),(0,255))
            self.assertGreater(np.count_nonzero(np.asarray(im)[:,:,3]),200)
            baseline = np.asarray(im).copy()
        # A CA-only polymer is enough for Mol*'s coarse cartoon construction.
        model = self.folder/'fixture.pdb.gz'
        lines = []
        for i in range(1,25):
            x,y,z = 16+6*np.cos(i*.5),16+6*np.sin(i*.5),3+i
            lines.append(f'ATOM  {i:5d}  CA  ALA A{i:4d}    {x:8.3f}{y:8.3f}{z:8.3f}  1.00 20.00           C  ')
        with gzip.open(model,'wt') as f:
            f.write('\n'.join(lines)+'\nEND\n')
        result = self.run_cli(*opts,'--model',str(model),'--colour','chain','--chain-colours','all:green A:orange','--zone-radius','100')
        self.assertIn('"hasModel":true',result.stdout)
        self.assertIn('"hasZones":true',result.stdout)
        self.assertIn('"objects":2',result.stdout, 'map and model cartoon must both be represented')
        with Image.open(image) as im:
            self.assertFalse(np.array_equal(baseline,np.asarray(im)))
            pixels=np.asarray(im)[:,:,:3].astype(int)
            self.assertGreater(np.count_nonzero((pixels[:,:,0]>pixels[:,:,2]*2)&(pixels[:,:,0]>80)),100)
        cif = self.folder/'fixture.cif'
        fields = ['group_PDB','id','type_symbol','label_atom_id','label_alt_id','label_comp_id',
                  'label_asym_id','label_entity_id','label_seq_id','pdbx_PDB_ins_code',
                  'Cartn_x','Cartn_y','Cartn_z','occupancy','B_iso_or_equiv',
                  'auth_seq_id','auth_comp_id','auth_asym_id','auth_atom_id','pdbx_PDB_model_num']
        rows = []
        for i in range(1,25):
            x,y,z = 16+6*np.cos(i*.5),16+6*np.sin(i*.5),3+i
            rows.append(f'ATOM {i} C CA . ALA A 1 {i} ? {x:.3f} {y:.3f} {z:.3f} 1 20 {i} ALA A CA 1')
        cif.write_text('data_fixture\nloop_\n'+'\n'.join('_atom_site.'+v for v in fields)+'\n'+'\n'.join(rows)+'\n#\n')
        result = self.run_cli(*opts,'--model',str(cif),'--colour','emdb','--supersample','2','--turnxyz=-90,15,30')
        self.assertIn('"objects":2',result.stdout, 'mmCIF cartoon must be represented')
        ffmpeg = os.getenv('EMDB_FFMPEG') or imageio_ffmpeg.get_ffmpeg_exe()
        for fmt, extension in renderer.EXTENSIONS.items():
            with self.subTest(movie_format=fmt):
                self.run_cli(*opts,'--format','movie','--movie-format',fmt,'--frames','4','--fps','4',
                             '--ffmpeg',ffmpeg,'--no-save-script','--no-save-session')
                output = self.folder/('emd_fixture_molstar_movie'+extension)
                frames = imageio_ffmpeg.read_frames(str(output))
                metadata = next(frames)
                self.assertEqual(metadata['size'],(161,120))
                rendered = list(frames)
                self.assertEqual(len(rendered),4)
                self.assertNotEqual(rendered[0],rendered[1], 'movie camera must rotate')
                # A screen-Y spin preserves the vertical extent of this ellipsoid.
                # Rotating about world Y after the default X turn would roll it.
                heights, widths = [], []
                for frame in rendered:
                    rgb = np.frombuffer(frame,dtype=np.uint8).reshape(120,161,3).astype(int)
                    mask = np.max(np.abs(rgb-rgb[0,0]),axis=2)>35
                    yy,xx = np.where(mask)
                    heights.append(yy.max()-yy.min())
                    widths.append(xx.max()-xx.min())
                self.assertLessEqual(max(heights)-min(heights),4)
                self.assertGreater(max(widths)-min(widths),3)
                self.assertGreater(max(heights)/120,.85)


if __name__ == '__main__':
    unittest.main()
