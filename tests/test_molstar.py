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
        result = self.run_cli('--format', 'both', '--script-only', '--turnxyz=-90,15,30', '--label', '--transparent-background')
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

    def test_xyz_image_recipes_and_format_selection(self):
        turns = {'x': [['y', -90]], 'y': [['x', 90]], 'z': [['x', 0]]}
        for fmt in ('image', 'both', 'movie'):
            with self.subTest(fmt=fmt):
                outdir = self.folder / fmt
                self.run_cli('--format', fmt, '--image-xyz', '--script-only', '--outdir', str(outdir),
                             '--outname', 'views', '--turnxyz=12,23,34', '--label',
                             '--transparent-background', '--transparent-map', '0.4', '--width', '200')
                expected = (['movie'] if fmt in ('movie', 'both') else [])
                expected += ['image', 'image_x', 'image_y', 'image_z'] if fmt in ('image', 'both') else []
                self.assertEqual(len(list(outdir.glob('*_script.json'))), len(expected)*2)
                for name in expected:
                    scene = json.loads((outdir / f'views_molstar_{name}_script.json').read_text())
                    session = json.loads((outdir / f'views_molstar_{name}_session_script.json').read_text())
                    self.assertEqual(session, {**scene, 'sessionOnly': True, 'noExit': True})
                    self.assertEqual(scene['turns'], turns[name[-1]] if name.startswith('image_') else [['x',12],['y',23],['z',34]])
                    self.assertEqual(scene['width'], 200)
                    self.assertEqual(scene['transparentMap'], 0.4)
                    self.assertEqual(scene['transparent'], name.startswith('image'))
                    self.assertTrue(scene['label'])
                summary = (outdir / 'views_molstar_summary.txt').read_text()
                self.assertEqual(summary.count('Planned output (not rendered):'), len(expected))
                self.assertFalse(list(outdir.glob('*.png')))

    def test_xyz_unsaved_recipes_are_distinct_and_used_for_rendering(self):
        p = renderer.parser()
        args = p.parse_args(['--mrc', str(self.map), '--outdir', str(self.folder), '--image-xyz',
                             '--no-save-script', '--no-save-session', '--no-summary', '--contour', '0.2'])
        scenes = []
        def capture(command, **kwargs):
            recipe = Path(command[-1])
            scenes.append((recipe.name, json.loads(recipe.read_text())))
        with patch.object(renderer.subprocess, 'run', side_effect=capture), redirect_stdout(StringIO()):
            renderer.run(args, p)
        self.assertEqual(len(scenes), 4)
        self.assertEqual(len({name for name, _ in scenes}), 4)
        self.assertEqual(len({scene['output'] for _, scene in scenes}), 4)
        self.assertFalse(list(self.folder.glob('*_script.json')))

    def test_xyz_scaling_and_custom_suffixes(self):
        self.run_cli('--script-only', '--image-xyz', '--image-scale', 'box',
                     '--image-xyz-suffixes', 'front,side,top')
        for suffix in ('front', 'side', 'top'):
            scene = json.loads((self.folder / f'emd_fixture_molstar_image_{suffix}_script.json').read_text())
            self.assertEqual(scene['imageScale'], 'box')
            self.assertEqual(len(scene['imageScaleTurns']), 4)
            self.assertTrue(scene['output'].endswith(f'_image_{suffix}.png'))
            self.assertTrue((self.folder / f'emd_fixture_molstar_image_{suffix}_session_script.json').is_file())
        for suffixes in ('x,y', 'x,x,z', 'x,X,z', 'x,,z', 'x,../y,z', 'x,/y,z'):
            self.run_cli('--script-only', '--image-xyz-suffixes', suffixes, success=False)
        self.run_cli('--script-only', '--image-scale', 'invalid', success=False)

    def test_map_box_outline_options_and_saved_scenes(self):
        for flags, colour in [([], None), (['--map-box-outline'], 'ivory'),
                              (['--map-box-outline', 'ivory'], 'ivory'),
                              (['--map-box-outline', 'dark-grey'], 'dark-grey')]:
            self.run_cli('--script-only', '--format', 'both', '--image-xyz', *flags)
            for scene_path in self.folder.glob('*_script.json'):
                self.assertEqual(json.loads(scene_path.read_text())['mapBoxOutline'], colour)
        self.run_cli('--script-only', '--map-box-outline', 'red', success=False)

    def test_camera_projection_options_in_saved_scenes(self):
        self.assertEqual(renderer.parser().parse_args(['--mrc', str(self.map)]).projection, 'orthographic')
        for flags, projection in [([], 'orthographic'),
                                  (['--projection', 'orthographic'], 'orthographic'),
                                  (['--projection', 'perspective'], 'perspective')]:
            self.run_cli('--script-only', '--format', 'both', '--image-xyz', *flags)
            for scene_path in self.folder.glob('*_script.json'):
                self.assertEqual(json.loads(scene_path.read_text())['projection'], projection)
        self.run_cli('--script-only', '--projection', 'invalid', success=False)

    def test_help_groups(self):
        result = subprocess.run([sys.executable, str(SCRIPT), '--help'], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        sections = result.stdout.split('map model configuration:\n', 1)[1]
        inputs, sections = sections.split('scene configuration:\n', 1)
        scene, sections = sections.split('image configuration:\n', 1)
        image, sections = sections.split('movie configuration:\n', 1)
        movie, running = sections.split('running configuration:\n', 1)
        for option in ('--mrc', '--model', '--contour'):
            self.assertIn(option, inputs)
        for option in ('--colour-map', '--colour-chain', '--colour-model', '--transparent-map', '--map-box-outline', '--projection', '--width', '--height', '--supersample'):
            self.assertIn(option, scene)
        self.assertIn('--transparent-background', image)
        self.assertIn('--image-xyz', image)
        self.assertIn('--image-scale', image)
        self.assertIn('--image-xyz-suffixes', image)
        for option in ('--quality', '--movie-format', '--frames', '--fps'):
            self.assertIn(option, movie)
        for option in ('--format', '--outdir', '--preview', '--node'):
            self.assertIn(option, running)

    def test_map_transparency_in_saved_and_interactive_scenes(self):
        model = self.folder / 'fixture.pdb'
        model.write_text('END\n')
        for transparency in ('0', '0.5', '1'):
            with self.subTest(transparency=transparency):
                self.run_cli('--script-only', '--format', 'both', '--model', str(model),
                             '--colour-map', 'chain', '--colour-chain', 'all:green A:orange',
                             '--transparent-background', '--transparent-map', transparency)
                for kind in ('image', 'movie'):
                    for suffix in ('script', 'session_script'):
                        scene = json.loads((self.folder / f'emd_fixture_molstar_{kind}_{suffix}.json').read_text())
                        self.assertEqual(scene['transparentMap'], float(transparency))
                        self.assertEqual(scene['transparent'], kind == 'image')
                        self.assertEqual(scene['colour'], 'chain')
                        self.assertEqual(scene['chainColours'], {'all': 'green', 'A': 'orange'})
        for value in ('-0.01', '1.01', 'nan', 'inf'):
            result = self.run_cli('--script-only', '--transparent-map', value, success=False)
            self.assertIn('--transparent-map', result.stderr)
        self.assertEqual(renderer.parser().parse_args(['--mrc', str(self.map)]).transparent_map, 0)
        self.assertEqual(renderer.parser().parse_args(['--mrc', str(self.map), '--color-map', 'emdb']).colour_map, 'emdb')

    def test_model_colour_in_saved_scenes(self):
        model = self.folder / 'fixture.cif'
        model.write_text('data_fixture\n')
        for flag, colour in (('--colour-model', 'orange'), ('--color-model', '#ff8800')):
            self.run_cli('--script-only', '--format', 'both', '--model', str(model),
                         '--colour-map', 'chain', '--colour-chain', 'all:green A:cyan', flag, colour)
            for kind in ('image', 'movie'):
                for suffix in ('script', 'session_script'):
                    scene = json.loads((self.folder / f'emd_fixture_molstar_{kind}_{suffix}.json').read_text())
                    self.assertEqual(scene['modelColour'], colour)
                    self.assertEqual(scene['colour'], 'chain')
                    self.assertEqual(scene['chainColours'], {'all': 'green', 'A': 'cyan'})
        # The default does not require a model for map-only renders.
        self.run_cli('--script-only')
        self.assertEqual(renderer.parser().parse_args(['--mrc', str(self.map)]).colour_model, '#e6d9be')
        for palette, extra in [('blue', []), ('kelly', []), ('chain', ['--colour-chain', 'all:green'])]:
            self.run_cli('--script-only', '--model', str(model), '--colour-map', palette, *extra)
            scene = json.loads((self.folder / 'emd_fixture_molstar_image_script.json').read_text())
            self.assertEqual(scene['modelColour'], '#e6d9be')

    def test_validation_and_mit_override(self):
        for args in [('--colour-map','chain'), ('--turnxz','nan,0'), ('--frames','0'), ('--contour','inf'),
                     ('--colour-chain','A:red'), ('--auto-contour','MIT'),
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
        opts = ['--node',os.getenv('EMDB_NODE','node'),'--supersample','1','--contour','0.2','--transparent-background']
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
    def test_rendered_map_transparency(self):
        from PIL import Image
        opts = ['--node', os.getenv('EMDB_NODE', 'node'), '--width', '160', '--height', '120',
                '--supersample', '1', '--contour', '0.2', '--transparent-background']
        if os.getenv('EMDB_BROWSER'):
            opts += ['--browser', os.environ['EMDB_BROWSER']]
        if os.getenv('EMDB_NO_SANDBOX'):
            opts += ['--no-sandbox']
        alphas = []
        for transparency in ('0', '0.5', '1'):
            self.run_cli(*opts, '--transparent-map', transparency)
            with Image.open(self.folder / 'emd_fixture_molstar_image.png') as im:
                alpha = np.asarray(im.getchannel('A'))
                self.assertEqual(alpha.min(), 0)
                alphas.append(alpha)
        self.assertEqual(alphas[0].max(), 255)
        # Outlines can remain opaque; the surface interior must become translucent.
        self.assertGreater(np.count_nonzero((alphas[0] == 255) & (alphas[1] > 0) & (alphas[1] < 255)), 100)
        self.assertLess(alphas[1].sum(), alphas[0].sum())
        self.assertEqual(alphas[2].max(), 0)

    @unittest.skipUnless(os.getenv('EMDB_RENDER_TESTS'), 'set EMDB_RENDER_TESTS=1 to launch Chromium')
    def test_rendered_model_colour(self):
        from PIL import Image
        # Two CIF chains exercise the uniform override across the whole model.
        cif = self.folder / 'two_chains.cif'
        fields = ['group_PDB', 'id', 'type_symbol', 'label_atom_id', 'label_alt_id', 'label_comp_id',
                  'label_asym_id', 'label_entity_id', 'label_seq_id', 'pdbx_PDB_ins_code',
                  'Cartn_x', 'Cartn_y', 'Cartn_z', 'occupancy', 'B_iso_or_equiv',
                  'auth_seq_id', 'auth_comp_id', 'auth_asym_id', 'auth_atom_id', 'pdbx_PDB_model_num']
        rows = []
        for chain, offset in (('A', 10), ('B', 24)):
            for i in range(1, 25):
                x, y, z = offset + 3*np.cos(i*.5), 16 + 3*np.sin(i*.5), 3 + i
                rows.append(f'ATOM {len(rows)+1} C CA . ALA {chain} 1 {i} ? {x:.3f} {y:.3f} {z:.3f} 1 20 {i} ALA {chain} CA 1')
        cif.write_text('data_fixture\nloop_\n' + '\n'.join('_atom_site.' + v for v in fields) + '\n' + '\n'.join(rows) + '\n#\n')
        opts = ['--node', os.getenv('EMDB_NODE', 'node'), '--width', '200', '--height', '160',
                '--supersample', '1', '--contour', '0.2', '--model', str(cif),
                '--transparent-background', '--transparent-map', '1']
        if os.getenv('EMDB_BROWSER'):
            opts += ['--browser', os.environ['EMDB_BROWSER']]
        if os.getenv('EMDB_NO_SANDBOX'):
            opts += ['--no-sandbox']
        for colour in ('red', '#ff0000'):
            # Chain zones remain enabled for the map, but both model chains must be red.
            result = self.run_cli(*opts, '--colour-map', 'chain', '--colour-chain', 'all:cyan',
                                 '--colour-model', colour)
            self.assertIn('"hasZones":true', result.stdout)
            with Image.open(self.folder / 'emd_fixture_molstar_image.png') as im:
                rgba = np.asarray(im).astype(int)
                red = (rgba[:,:,0] > 2*rgba[:,:,1]) & (rgba[:,:,0] > 2*rgba[:,:,2]) & (rgba[:,:,3] > 128)
                self.assertGreater(np.count_nonzero(red[:,:100]), 20)
                self.assertGreater(np.count_nonzero(red[:,100:]), 20)
                cyan = (rgba[:,:,1] > 2*rgba[:,:,0]) & (rgba[:,:,2] > 2*rgba[:,:,0]) & (rgba[:,:,3] > 128)
                self.assertEqual(np.count_nonzero(cyan), 0)
        # The same colour parser rejects invalid/transparent colours for chain and model colours.
        for colour in ('not-a-colour', '#ff000080'):
            result = self.run_cli(*opts, '--colour-model', colour, success=False)
            self.assertIn('Invalid CSS colour' if colour == 'not-a-colour' else 'Colours must be opaque', result.stderr)

    @unittest.skipUnless(os.getenv('EMDB_RENDER_TESTS'), 'set EMDB_RENDER_TESTS=1 to launch Chromium')
    def test_rendered_xyz_images(self):
        from PIL import Image
        opts = ['--node', os.getenv('EMDB_NODE', 'node'), '--width', '200', '--height', '200',
                '--supersample', '1', '--contour', '0.2', '--transparent-background',
                '--image-xyz', '--turnxyz=15,25,35', '--no-save-script', '--no-save-session']
        if os.getenv('EMDB_BROWSER'):
            opts += ['--browser', os.environ['EMDB_BROWSER']]
        if os.getenv('EMDB_NO_SANDBOX'):
            opts += ['--no-sandbox']
        result = self.run_cli(*opts)
        diagnostics = [json.loads(line.split('Mol* scene ready: ', 1)[1])['framing']
                       for line in result.stdout.splitlines() if line.startswith('Mol* scene ready: ')]
        self.assertEqual(len(diagnostics), 4)
        for frame in diagnostics:
            self.assertTrue(frame['sharedScale'])
            self.assertAlmostEqual(frame['pixelsPerAngstrom'], diagnostics[0]['pixelsPerAngstrom'])
        self.assertEqual(len(list(self.folder.glob('*.png'))), 4)
        ratios = {}
        sizes = {}
        for axis in ('x', 'y', 'z'):
            with Image.open(self.folder / f'emd_fixture_molstar_image_{axis}.png') as im:
                self.assertEqual(im.size, (200, 200))
                yy, xx = np.where(np.asarray(im.getchannel('A')) > 128)
                self.assertGreater(len(xx), 100)
                sizes[axis] = (xx.max()-xx.min()+1, yy.max()-yy.min()+1)
                ratios[axis] = sizes[axis][0]/sizes[axis][1]
        # A physical axis has the same pixel extent in both views that show it.
        for first, second in [(sizes['x'][0], sizes['y'][1]),
                              (sizes['x'][1], sizes['z'][1]), (sizes['y'][0], sizes['z'][0])]:
            self.assertAlmostEqual(first, second, delta=2)
        # The fixture ellipsoid has distinct X, Y and Z radii (sqrt(45,75,110)).
        for axis, expected in [('x', np.sqrt(110/75)), ('y', np.sqrt(45/110)), ('z', np.sqrt(45/75))]:
            self.assertAlmostEqual(ratios[axis], expected, delta=0.08)

    @unittest.skipUnless(os.getenv('EMDB_RENDER_TESTS'), 'set EMDB_RENDER_TESTS=1 to launch Chromium')
    def test_rendered_box_scale_uses_physical_grid_and_is_contour_independent(self):
        with mrcfile.open(self.map, mode='r+') as m:
            m.voxel_size = (1, 2, 3)
            m.header.origin = (10, 20, 30)
        opts = ['--node', os.getenv('EMDB_NODE', 'node'), '--mrc', str(self.map),
                '--width', '200', '--height', '200', '--supersample', '1',
                '--image-xyz', '--image-scale', 'box', '--transparent-background']
        if os.getenv('EMDB_BROWSER'):
            opts += ['--browser', os.environ['EMDB_BROWSER']]
        if os.getenv('EMDB_NO_SANDBOX'):
            opts += ['--no-sandbox']
        for contour in ('0.2', '0.4'):
            result = self.run_cli(*opts, '--contour', contour)
            diagnostics = [json.loads(line.split('Mol* scene ready: ', 1)[1])['framing']
                           for line in result.stdout.splitlines() if line.startswith('Mol* scene ready: ')]
            self.assertEqual(len(diagnostics), 4)
            for frame in diagnostics:
                self.assertEqual(frame['mode'], 'box')
                self.assertAlmostEqual(frame['pixelsPerAngstrom'], 200*0.9/96, places=5)
                np.testing.assert_allclose(frame['referenceCenter'], [26, 52, 78], atol=1e-5)

    @unittest.skipUnless(os.getenv('EMDB_RENDER_TESTS'), 'set EMDB_RENDER_TESTS=1 to launch Chromium')
    def test_rendered_map_box_outline_colours(self):
        from PIL import Image
        opts = ['--node', os.getenv('EMDB_NODE', 'node'), '--width', '200', '--height', '200',
                '--supersample', '1', '--contour', '0.2', '--image-scale', 'box',
                '--transparent-background', '--transparent-map', '1', '--turnxyz=0,0,0']
        if os.getenv('EMDB_BROWSER'):
            opts += ['--browser', os.environ['EMDB_BROWSER']]
        if os.getenv('EMDB_NO_SANDBOX'):
            opts += ['--no-sandbox']
        frames = []
        means = []
        for extra, colour in [([], None), (['--map-box-outline'], 'ivory'),
                              (['--map-box-outline', 'dark-grey'], 'dark-grey')]:
            result = self.run_cli(*opts, *extra)
            diag = next(json.loads(line.split('Mol* scene ready: ', 1)[1])
                        for line in result.stdout.splitlines() if line.startswith('Mol* scene ready: '))
            self.assertEqual(diag['mapBoxOutline'], colour)
            frames.append(diag['framing']['pixelsPerAngstrom'])
            with Image.open(self.folder / 'emd_fixture_molstar_image.png') as im:
                pixels = np.asarray(im)
                if colour is None:
                    self.assertEqual(im.getchannel('A').getextrema(), (0, 0))
                else:
                    yy, xx = np.where(pixels[:,:,3] > 128)
                    self.assertGreater(len(xx), 400)
                    # A 32-Angstrom cube occupies 90% of this square frame.
                    self.assertAlmostEqual(xx.max()-xx.min(), 180, delta=4)
                    self.assertAlmostEqual(yy.max()-yy.min(), 180, delta=4)
                    self.assertEqual(pixels[100,100,3], 0, 'box interior must remain transparent')
                    self.assertGreater(xx.min(), 2)
                    means.append(pixels[yy,xx,:3].mean(axis=0))
        self.assertEqual(frames, [frames[0]]*3)
        self.assertGreater(means[0].mean(), means[1].mean()+50)
        self.assertGreater(means[0][0], means[0][2], 'ivory must have a warm tint')
        self.assertLess(max(means[1])-min(means[1]), 3, 'dark grey must be neutral')
        # An oblique view must still render all physical box edges.
        self.run_cli(*opts, '--turnxyz=20,30,10', '--map-box-outline', 'ivory')

    @unittest.skipUnless(os.getenv('EMDB_RENDER_TESTS'), 'set EMDB_RENDER_TESTS=1 to launch Chromium')
    def test_rendered_camera_projections(self):
        from PIL import Image
        opts = ['--node', os.getenv('EMDB_NODE', 'node'), '--width', '200', '--height', '200',
                '--supersample', '1', '--contour', '0.2', '--image-scale', 'box',
                '--transparent-background', '--transparent-map', '1', '--turnxyz=20,30,10',
                '--map-box-outline', 'ivory']
        if os.getenv('EMDB_BROWSER'):
            opts += ['--browser', os.environ['EMDB_BROWSER']]
        if os.getenv('EMDB_NO_SANDBOX'):
            opts += ['--no-sandbox']
        images = []
        for projection in ('orthographic', 'perspective'):
            result = self.run_cli(*opts, '--projection', projection)
            diag = next(json.loads(line.split('Mol* scene ready: ', 1)[1])
                        for line in result.stdout.splitlines() if line.startswith('Mol* scene ready: '))
            self.assertEqual(diag['projection'], projection)
            with Image.open(self.folder / 'emd_fixture_molstar_image.png') as im:
                pixels = np.asarray(im).copy()
                yy, xx = np.where(pixels[:,:,3] > 128)
                self.assertGreater(len(xx), 300)
                self.assertGreater(min(xx.min(), yy.min()), 2)
                self.assertLess(max(xx.max(), yy.max()), 198)
                images.append(pixels)
        self.assertFalse(np.array_equal(*images))
        # Perspective XYZ views share camera intrinsics and distance.
        result = self.run_cli(*opts, '--projection', 'perspective', '--image-xyz')
        diags = [json.loads(line.split('Mol* scene ready: ', 1)[1])
                 for line in result.stdout.splitlines() if line.startswith('Mol* scene ready: ')]
        self.assertEqual(len(diags), 4)
        for diag in diags:
            self.assertEqual(diag['framing']['fieldOfViewDegrees'], 45)
            self.assertAlmostEqual(diag['framing']['distance'], diags[0]['framing']['distance'])

    @unittest.skipUnless(os.getenv('EMDB_RENDER_TESTS'), 'set EMDB_RENDER_TESTS=1 to launch Chromium')
    def test_perspective_keeps_xyz_axes_and_magnifies_near_geometry(self):
        from PIL import Image
        opts = ['--node', os.getenv('EMDB_NODE', 'node'), '--width', '256', '--height', '256',
                '--supersample', '1', '--contour', '0.2', '--image-scale', 'box',
                '--transparent-background', '--turnxyz=0,0,0']
        if os.getenv('EMDB_BROWSER'):
            opts += ['--browser', os.environ['EMDB_BROWSER']]
        if os.getenv('EMDB_NO_SANDBOX'):
            opts += ['--no-sandbox']
        for projection in ('orthographic', 'perspective'):
            result = self.run_cli(*opts, '--projection', projection, '--image-xyz')
            diags = [json.loads(line.split('Mol* scene ready: ', 1)[1])
                     for line in result.stdout.splitlines() if line.startswith('Mol* scene ready: ')]
            for diag, axis in zip(diags[1:], ([1,0,0], [0,1,0], [0,0,1])):
                np.testing.assert_allclose(diag['viewDirection'], axis, atol=1e-6)
        # Two equal spheres: the upper one is closer to the +Z camera.
        # Only perspective should make the upper sphere larger.
        z, y, x = np.mgrid[:64, :64, :64]
        data = (np.exp(-((x-20)**2+(y-20)**2+(z-16)**2)/25)
                + np.exp(-((x-44)**2+(y-44)**2+(z-48)**2)/25)).astype('float32')
        spheres = self.folder / 'depth_spheres.mrc'
        with mrcfile.new(spheres) as m:
            m.set_data(data)
            m.voxel_size = 1
        extents = {}
        for projection in ('orthographic', 'perspective'):
            self.run_cli(*opts, '--mrc', str(spheres), '--projection', projection)
            with Image.open(self.folder / 'depth_spheres_molstar_image.png') as im:
                mask = np.asarray(im.getchannel('A')) > 128
                widths = []
                for part in (mask[:128], mask[128:]):
                    yy, xx = np.where(part)
                    self.assertGreater(len(xx), 100)
                    widths.append(xx.max()-xx.min()+1)
                extents[projection] = widths
        self.assertAlmostEqual(*extents['orthographic'], delta=2)
        self.assertGreater(extents['perspective'][0], extents['perspective'][1]*1.1)

    @unittest.skipUnless(os.getenv('EMDB_RENDER_TESTS'), 'set EMDB_RENDER_TESTS=1 to launch Chromium')
    def test_real_images_chain_zones_and_all_movie_encoders(self):
        from PIL import Image
        import imageio_ffmpeg
        opts = ['--node',os.getenv('EMDB_NODE','node'),'--width','161','--height','120','--supersample','1','--contour','0.2']
        if os.getenv('EMDB_BROWSER'):
            opts += ['--browser',os.environ['EMDB_BROWSER']]
        if os.getenv('EMDB_NO_SANDBOX'):
            opts += ['--no-sandbox']
        self.run_cli(*opts,'--transparent-background','--label')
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
        result = self.run_cli(*opts,'--model',str(model),'--colour-map','chain','--colour-chain','all:green A:orange','--zone-radius','100')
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
        result = self.run_cli(*opts,'--model',str(cif),'--colour-map','emdb','--supersample','2','--turnxyz=-90,15,30')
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
