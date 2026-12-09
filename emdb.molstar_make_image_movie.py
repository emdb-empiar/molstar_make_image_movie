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
    p.add_argument('--mrc', required=True, metavar='MAP',
                   help='MRC/CCP4 map; .map/.mrc and gzip-compressed .map.gz/.mrc.gz are accepted')
    p.add_argument('--model')
    p.add_argument('--auto-contour', '--auto_contour', choices=['rmsd', 'p99', 'hybrid', '3sig', '6sig', '9sig', 'abs30', 'MIT'], default='6sig')
    p.add_argument('--contour', type=finite)
    p.add_argument('--format', choices=['image', 'movie', 'both'], default='image')
    p.add_argument('--quality', choices=PROFILES, default='onscreen')
    p.add_argument('--movie-format', choices=EXTENSIONS, default='mov')
    p.add_argument('--colour', '--color', choices=[*PALETTES, 'chain'], default='blue')
    p.add_argument('--chain-colours')
    p.add_argument('--zone-radius', type=finite, default=2.0, help='Chain colour zone distance in Angstroms')
    p.add_argument('--background', default='#161f28', help='CSS colour name or #RRGGBB')
    p.add_argument('--transparent', action='store_true', help='Transparent still PNG (movies remain opaque)')
    p.add_argument('--label', action='store_true')
    turn = p.add_mutually_exclusive_group()
    turn.add_argument('--turnxz', type=lambda s: angles(s, 'xz'))
    turn.add_argument('--turnxyz', type=lambda s: angles(s, 'xyz'))
    p.add_argument('--outname')
    p.add_argument('--outdir', '--out-dir')
    for flag in ('save-script', 'save-session', 'summary'):
        group = p.add_mutually_exclusive_group()
        group.add_argument('--' + flag, dest=flag.replace('-', '_'), action='store_true')
        group.add_argument('--no-' + flag, dest=flag.replace('-', '_'), action='store_false')
        p.set_defaults(**{flag.replace('-', '_'): True})
    p.add_argument('--script-only', action='store_true', help='Write replayable JSON scenes without launching Node/Chromium')
    p.add_argument('--preview', nargs='?', const='chromium', choices=['chromium', 'browser'],
                   help='Preview without rendering: Chromium by default, or "browser" for your default browser; mouse changes are not saved')
    p.add_argument('--no-exit', action='store_true', help='Keep an interactive browser open after rendering (requires display)')
    p.add_argument('--node', default='node', help='Node.js 22+ executable')
    p.add_argument('--browser', help='Use an installed Chromium/Chrome executable')
    p.add_argument('--ffmpeg', default='ffmpeg', help='FFmpeg executable, needed only for movies')
    p.add_argument('--hardware', action='store_true', help='Use available hardware WebGL instead of software SwiftShader')
    p.add_argument('--no-sandbox', action='store_true', help='Disable Chromium sandbox, only for trusted container environments')
    p.add_argument('--width', type=positive, help='Override output width')
    p.add_argument('--height', type=positive, help='Override output height')
    p.add_argument('--supersample', type=positive, help='Override supersampling factor')
    p.add_argument('--frames', type=positive, help='Override frames per full 360 degree rotation')
    p.add_argument('--fps', type=positive, help='Override movie frame rate')
    p.add_argument('--timeout', type=positive, default=300, help='Scene load timeout in seconds')
    p.add_argument('--framing', choices=['auto', 'sphere'], default='auto', help='Fit visible meshes tightly or use Mol* bounding-sphere focus')
    p.add_argument('--frame-padding', type=finite, default=0.05, help='Fraction of each edge reserved as framing margin (0 to less than 0.5)')
    return p


def run(args, p):
    try:
        if args.preview and args.script_only:
            p.error('--preview cannot be combined with --script-only')
        mrc = Path(args.mrc).expanduser().resolve(strict=True)
        model = Path(args.model).expanduser().resolve(strict=True) if args.model else None
        if args.colour == 'chain' and (not model or not args.chain_colours):
            p.error('--colour chain requires --model and --chain-colours')
        if args.chain_colours and args.colour != 'chain':
            p.error('--chain-colours requires --colour chain')
        chains = chain_colours(args.chain_colours) if args.chain_colours else {}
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
        # Temporary render recipes still run when --no-save-script is selected.
        with tempfile.TemporaryDirectory(prefix='emdb-molstar-') as temp:
            for kind in ('movie', 'image'):
                if args.format not in (kind, 'both'):
                    continue
                w, h, ss, frames, fps = PROFILES[args.quality] if kind == 'movie' else (750, 750, 4, 1, 25)
                extension = EXTENSIONS[args.movie_format] if kind == 'movie' else '.png'
                output = str(base) + '_molstar_' + kind + extension
                scene = dict(version=1, kind=kind, mrc=str(mrc), model=str(model) if model else None,
                             output=output, contour=contour, colour=args.colour,
                             palette=PALETTES.get(args.colour, ['#6495ed']), chainColours=chains,
                             zoneRadius=args.zone_radius, background=args.background,
                             transparent=args.transparent and kind == 'image', label=label if args.label else '',
                             turns=args.turnxyz or args.turnxz or [['x', -90], ['z', 0]],
                             width=args.width or w, height=args.height or h,
                             supersample=args.supersample or ss, frames=args.frames or frames,
                             fps=args.fps or fps, movieFormat=args.movie_format,
                             browser=args.browser, ffmpeg=args.ffmpeg, hardware=args.hardware,
                             noSandbox=args.no_sandbox, noExit=args.no_exit, timeout=args.timeout,
                             framing=args.framing, framePadding=args.frame_padding)
                script = Path(output).with_suffix('')
                recipe = Path(str(script) + '_script.json') if args.save_script else Path(temp) / (kind + '.json')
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
