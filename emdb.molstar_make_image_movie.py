#!/usr/bin/env python3
"""Render EMDB maps using Mol*, Chromium and FFmpeg (no ChimeraX required)."""
import argparse
import json
import math
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import threading
import time


class ResourceUsage:
    """Sample simultaneous RSS for this process and all its descendants."""

    def __init__(self, interval=0.1):
        import psutil
        self.psutil = psutil
        self.root = psutil.Process()
        self.interval = interval
        self.peak_bytes = 0
        self.partial = False
        self.stop = threading.Event()

    def sample(self):
        processes = [self.root]
        try:
            processes += self.root.children(recursive=True)
        except (self.psutil.AccessDenied, OSError):
            self.partial = True
        except self.psutil.NoSuchProcess:
            return
        total = 0
        for process in processes:
            try:
                total += process.memory_info().rss
            except (self.psutil.AccessDenied, OSError):
                self.partial = True
            except self.psutil.NoSuchProcess:
                # Short-lived processes may exit between enumeration and sampling.
                continue
        self.peak_bytes = max(self.peak_bytes, total)

    def _poll(self):
        while not self.stop.wait(self.interval):
            self.sample()

    def __enter__(self):
        self.started = time.perf_counter()
        self.sample()
        self.thread = threading.Thread(target=self._poll, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.stop.set()
        self.thread.join()
        self.sample()
        elapsed = time.perf_counter() - self.started
        status = ' (interrupted)' if exc_type is KeyboardInterrupt else ' (failed)' if exc_type else ''
        print(f'Total elapsed{status}: {elapsed:.2f} s ({elapsed / 60:.2f} min)', flush=True)
        print(f'Peak memory (sampled process-tree RSS): {self.peak_bytes / 1024**2:.1f} MiB '
              f'({self.peak_bytes / 1024**3:.2f} GiB; {self.interval:g} s sampling)', flush=True)
        if self.partial:
            print('Memory report is partial: the OS denied access to some processes.', flush=True)

PALETTES = {
    'kelly': ['#6495ed'],
    'blue': ['#045a8d', '#2b8cbe', '#74a9cf', '#bdc9e1', '#f1eef6'],
    'emdb': ['#AD2447', '#EA3861', '#38B249', '#90CB8A', '#CFE7CB'],
    'rainbow': ['#DC504D', '#E37F4F', '#EDEB7E', '#71B86D', '#5BB6E7', '#4263AA'],
    'rainbowr': ['#4263AA', '#5BB6E7', '#71B86D', '#EDEB7E', '#E37F4F', '#DC504D'],
    'sunrise': ['#ED8A35', '#F5C573', '#F2E7B5', '#D4E2D0', '#99CCD3', '#6BADCB', '#4E8DBF', '#2356A8'],
}
# Width, height, supersampling, frames, fps. Still images always use 750x750/4x.
PROFILES = {
    'publication': (1400, 1400, 4, 720, 30),
    'presentation': (750, 750, 4, 720, 30),
    'onscreen': (600, 600, 2, 720, 25),
    'web': (513, 270, 1, 360, 25),
    'web1': (513, 270, 2, 360, 25),
    'web2': (513, 270, 3, 360, 25),
    'web3': (513, 270, 4, 360, 25),
}
EXTENSIONS = {'h264': '.mp4', 'mov': '.mov', 'avi': '.avi', 'apng': '.apng'}


def finite(value):
    result = float(value)
    if not math.isfinite(result):
        raise argparse.ArgumentTypeError('must be finite')
    return result


def positive(value):
    result = int(value)
    if result < 1:
        raise argparse.ArgumentTypeError('must be a positive integer')
    return result


def angles(value, axes):
    try:
        result = [finite(v) for v in value.split(',')]
        if len(result) != len(axes):
            raise ValueError()
        return list(zip(axes, result))
    except (ValueError, argparse.ArgumentTypeError):
        raise argparse.ArgumentTypeError('expected finite angles ' + ','.join(axes.upper()))


def image_suffixes(value):
    suffixes = tuple(value.split(','))
    if (len(suffixes) != 3 or len({s.casefold() for s in suffixes}) != 3
            or any(not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', s) for s in suffixes)):
        raise argparse.ArgumentTypeError('expected three distinct filename suffixes X,Y,Z, e.g. front,side,top')
    return suffixes


def identifier(path):
    name = Path(path).name
    if name.lower().endswith('.gz'):
        name = name[:-3]
    return Path(name).stem


def chain_colours(value):
    result = {}
    for token in value.split():
        chain, sep, colour = token.partition(':')
        if not sep or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', chain) or not colour:
            raise ValueError('expected CHAIN:COLOUR entries, e.g. "all:green A:orange B:#00ffff"')
        if chain in result:
            raise ValueError('duplicate chain ID: ' + chain)
        result[chain] = colour
    if not result:
        raise ValueError('at least one chain colour is required')
    return result


def compute_contour(path, method):
    if method == 'MIT':
        raise ValueError('MIT requires the external ChimeraX calc_level neural network plugin. '
                         'Compute its level separately and supply --contour VALUE.')
    import numpy as np
    import mrcfile
    # mrcfile transparently reads gzip. Never decompress beside/overwrite the input.
    with mrcfile.open(str(path)) as m:
        data = m.data.astype(np.float32)
    if data.ndim != 3 or not np.isfinite(data).all():
        raise ValueError('the map must contain a finite 3D density array')
    sigma = data.std()
    if method == 'rmsd':
        level = data.mean() + 3 * sigma
    elif method == 'p99':
        level = np.percentile(data, 99)
    elif method == 'hybrid':
        level = min(data.mean() + 3 * sigma, np.percentile(data, 99))
    elif method == 'abs30':
        level = 0.3 * data.max()
    else:
        level = int(method[:-3]) * sigma
    return float(level)


def parser():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    inputs = p.add_argument_group('map model configuration')
    inputs.add_argument('--mrc', required=True, metavar='MAP',
                        help='MRC/CCP4 map; .map/.mrc and gzip-compressed .map.gz/.mrc.gz are accepted')
    inputs.add_argument('--model', help='Optional PDB/mmCIF model, optionally gzip-compressed')
    inputs.add_argument('--auto-contour', '--auto_contour', choices=['rmsd', 'p99', 'hybrid', '3sig', '6sig', '9sig', 'abs30', 'MIT'], default='6sig')
    inputs.add_argument('--contour', type=finite)

    scene = p.add_argument_group('scene configuration')
    scene.add_argument('--colour-map', '--color-map', choices=[*PALETTES, 'chain'], default='blue')
    scene.add_argument('--colour-chain', help='Chain overrides, e.g. "all:green A:orange B:cyan"; requires --colour-map chain')
    scene.add_argument('--colour-model', '--color-model', metavar='COLOUR', default='#e6d9be',
                       help='Uniform model colour: CSS colour name or #RRGGBB; ivory by default; used when --model is supplied')
    scene.add_argument('--zone-radius', type=finite, default=2.0, help='Chain colour zone distance in Angstroms')
    scene.add_argument('--background', default='#161f28', help='CSS colour name or #RRGGBB')
    scene.add_argument('--transparent-map', type=finite, default=0.0, metavar='FRACTION',
                        help='Map transparency from 0 (opaque) to 1 (fully transparent); applies to images, movies and previews')
    scene.add_argument('--projection', choices=['orthographic', 'perspective'], default='orthographic',
                       help='Orthographic parallel projection for constant physical scale, or perspective depth')
    scene.add_argument('--map-box-outline', nargs='?', const='ivory', choices=['ivory', 'dark-grey'],
                       help='Draw the full map-box edges; ivory when no colour is given; use --image-scale box to show the full box')
    scene.add_argument('--label', action='store_true',
                       help='Add map and model input identifiers at the bottom right of images, movies and previews')
    turn = scene.add_mutually_exclusive_group()
    turn.add_argument('--turnxz', type=lambda s: angles(s, 'xz'))
    turn.add_argument('--turnxyz', type=lambda s: angles(s, 'xyz'))
    scene.add_argument('--width', type=positive, help='Override output width for images and movies')
    scene.add_argument('--height', type=positive, help='Override output height for images and movies')
    scene.add_argument('--supersample', type=positive, help='Override supersampling factor for images and movies')
    scene.add_argument('--framing', choices=['auto', 'sphere'], default='auto', help='Fit visible meshes tightly or use Mol* bounding-sphere focus')
    scene.add_argument('--frame-padding', type=finite, default=0.05, help='Fraction of each edge reserved as framing margin (0 to less than 0.5)')

    image = p.add_argument_group('image configuration')
    image.add_argument('--image-xyz', action='store_true',
                       help='Save additional X, Y and Z axis views with --format image or both; independent of --turnxz/--turnxyz')
    image.add_argument('--image-scale', choices=['box', 'molecule'], default='molecule',
                       help='Scale images to the full map box or displayed map/model; XYZ views always share one scale')
    image.add_argument('--image-xyz-suffixes', type=image_suffixes, default=('x', 'y', 'z'), metavar='X,Y,Z',
                       help='Filename suffixes for the X, Y and Z views, e.g. front,side,top')
    image.add_argument('--transparent-background', action='store_true', help='Transparent still PNG background (movies remain opaque)')

    movie = p.add_argument_group('movie configuration')
    movie.add_argument('--quality', choices=PROFILES, default='onscreen', help='Movie quality profile (stills default to 750x750 with 4x supersampling)')
    movie.add_argument('--movie-format', choices=EXTENSIONS, default='mov')
    movie.add_argument('--frames', type=positive, help='Override frames per full 360 degree rotation')
    movie.add_argument('--fps', type=positive, help='Override movie frame rate')

    running = p.add_argument_group('running configuration')
    running.add_argument('--format', choices=['image', 'movie', 'both'], default='image')
    running.add_argument('--outname')
    running.add_argument('--outdir', '--out-dir')
    for flag in ('save-script', 'save-session', 'summary'):
        group = running.add_mutually_exclusive_group()
        group.add_argument('--' + flag, dest=flag.replace('-', '_'), action='store_true')
        group.add_argument('--no-' + flag, dest=flag.replace('-', '_'), action='store_false')
        p.set_defaults(**{flag.replace('-', '_'): True})
    running.add_argument('--script-only', action='store_true', help='Write replayable JSON scenes without launching Node/Chromium')
    running.add_argument('--preview', nargs='?', const='chromium', choices=['chromium', 'browser'],
                         help='Preview without rendering: Chromium by default, or "browser" for your default browser; mouse changes are not saved')
    running.add_argument('--no-exit', action='store_true', help='Keep an interactive browser open after rendering (requires display)')
    running.add_argument('--node', default='node', help='Node.js 22+ executable')
    running.add_argument('--browser', help='Use an installed Chromium/Chrome executable')
    running.add_argument('--ffmpeg', default='ffmpeg', help='FFmpeg executable, needed only for movies')
    running.add_argument('--hardware', action='store_true', help='Use available hardware WebGL instead of software SwiftShader')
    running.add_argument('--no-sandbox', action='store_true', help='Disable Chromium sandbox, only for trusted container environments')
    running.add_argument('--timeout', type=positive, default=300, help='Scene load timeout in seconds')
    return p


def run(args, p):
    try:
        if args.preview and args.script_only:
            p.error('--preview cannot be combined with --script-only')
        mrc = Path(args.mrc).expanduser().resolve(strict=True)
        model = Path(args.model).expanduser().resolve(strict=True) if args.model else None
        if args.colour_map == 'chain' and (not model or not args.colour_chain):
            p.error('--colour-map chain requires --model and --colour-chain')
        if args.colour_chain and args.colour_map != 'chain':
            p.error('--colour-chain requires --colour-map chain')
        if not 0 <= args.transparent_map <= 1:
            p.error('--transparent-map must be between 0 (opaque) and 1 (fully transparent)')
        chains = chain_colours(args.colour_chain) if args.colour_chain else {}
        if args.zone_radius <= 0:
            p.error('--zone-radius must be positive')
        if not 0 <= args.frame_padding < 0.5:
            p.error('--frame-padding must be at least 0 and less than 0.5')
        if args.outname and Path(args.outname).name != args.outname:
            p.error('--outname must be a filename prefix, without directories')
        contour_started = time.perf_counter()
        contour = args.contour if args.contour is not None else compute_contour(mrc, args.auto_contour)
        print(f'Contour selection elapsed: {time.perf_counter() - contour_started:.2f} s', flush=True)
        outdir = Path(args.outdir).expanduser().resolve() if args.outdir else mrc.parent
        outdir.mkdir(parents=True, exist_ok=True)
        base = outdir / (args.outname or identifier(mrc))
        backend = Path(__file__).resolve().parent / 'molstar-renderer' / 'render.mjs'
        label = 'EMD-ID: ' + identifier(mrc)
        if model:
            label += ' | PDB ID: ' + identifier(model)
        outputs = []
        turns = args.turnxyz or args.turnxz or [['x', -90], ['z', 0]]
        views = [(kind, '', turns) for kind in ('movie', 'image') if args.format in (kind, 'both')]
        if args.image_xyz and args.format in ('image', 'both'):
            # Camera starts on +Z; these rotations view from the positive input axes.
            views += [('image', 'x', [['y', -90]]),
                      ('image', 'y', [['x', 90]]),
                      ('image', 'z', [['x', 0]])]
        image_scale_turns = [view_turns for kind, _, view_turns in views if kind == 'image']
        # Temporary render recipes still run when --no-save-script is selected.
        with tempfile.TemporaryDirectory(prefix='emdb-molstar-') as temp:
            for kind, axis, view_turns in views:
                w, h, ss, frames, fps = PROFILES[args.quality] if kind == 'movie' else (750, 750, 4, 1, 25)
                extension = EXTENSIONS[args.movie_format] if kind == 'movie' else '.png'
                view_name = kind + ('_' + args.image_xyz_suffixes['xyz'.index(axis)] if axis else '')
                output = str(base) + '_molstar_' + view_name + extension
                scene = dict(version=1, kind=kind, mrc=str(mrc), model=str(model) if model else None,
                             output=output, contour=contour, colour=args.colour_map,
                             palette=PALETTES.get(args.colour_map, ['#6495ed']), chainColours=chains,
                             modelColour=args.colour_model,
                             zoneRadius=args.zone_radius, background=args.background,
                             transparent=args.transparent_background and kind == 'image',
                             projection=args.projection, mapBoxOutline=args.map_box_outline,
                             transparentMap=args.transparent_map, label=label if args.label else '',
                             turns=view_turns,
                             imageScale=args.image_scale if kind == 'image' else None,
                             imageScaleTurns=image_scale_turns if kind == 'image' and args.image_xyz else None,
                             width=args.width or w, height=args.height or h,
                             supersample=args.supersample or ss, frames=args.frames or frames,
                             fps=args.fps or fps, movieFormat=args.movie_format,
                             browser=args.browser, ffmpeg=args.ffmpeg, hardware=args.hardware,
                             noSandbox=args.no_sandbox, noExit=args.no_exit, timeout=args.timeout,
                             framing=args.framing, framePadding=args.frame_padding)
                script = Path(output).with_suffix('')
                recipe = Path(str(script) + '_script.json') if args.save_script else Path(temp) / (view_name + '.json')
                recipe.write_text(json.dumps(scene, indent=2) + '\n')
                if args.save_script:
                    outputs.append('Render scene: ' + str(recipe))
                    print('Render scene →', recipe)
                if args.save_session:
                    session = Path(str(script) + '_session_script.json')
                    session.write_text(json.dumps({**scene, 'sessionOnly': True, 'noExit': True}, indent=2) + '\n')
                    outputs.append('Interactive scene: ' + str(session))
                if not args.script_only:
                    if args.preview:
                        mode = '--session' if args.preview == 'chromium' else '--open-browser'
                        print(f'Opening {kind} preview (no image/movie will be rendered)…', flush=True)
                        subprocess.run([args.node, str(backend), str(recipe), mode], check=True)
                        outputs.append('Previewed (not rendered): ' + output)
                        continue
                    if kind == 'movie':
                        print(f'Movie: {scene["frames"]} frames at {scene["fps"]} fps '
                              f'({scene["frames"] / scene["fps"]:.2f} s playback)', flush=True)
                    print(f'Starting {kind} render…', flush=True)
                    render_started = time.perf_counter()
                    try:
                        subprocess.run([args.node, str(backend), str(recipe)], check=True)
                    finally:
                        print(f'{kind.capitalize()} elapsed: {time.perf_counter() - render_started:.2f} s', flush=True)
                    outputs.append('Created: ' + output)
                    print('Created →', output)
                else:
                    outputs.append('Planned output (not rendered): ' + output)
        if args.summary:
            summary = Path(str(base) + '_molstar_summary.txt')
            summary.write_text('Command:\n' + shlex.join([sys.executable, *sys.argv]) +
                               f'\n\nEngine: Mol*\nContour: {contour}\nMap: {mrc}\nModel: {model}\n\n' +
                               '\n'.join(outputs) + '\n')
            print('Summary →', summary)
        return 0
    except (OSError, ValueError, subprocess.CalledProcessError, ImportError) as exc:
        p.exit(1, f'Error: {exc}\n')


def main(argv=None):
    p = parser()
    args = p.parse_args(argv)
    try:
        usage = ResourceUsage()
    except ImportError:
        p.exit(1, 'Error: resource reporting requires psutil. Run:\n'
               '  conda install -c conda-forge psutil\n'
               'or: python -m pip install -r requirements-molstar.txt\n')
    with usage:
        return run(args, p)


if __name__ == '__main__':
    sys.exit(main())
