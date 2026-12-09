# Mol* map image and movie renderer

`emdb.molstar_make_image_movie.py` is a standalone renderer based on the
[original ChimeraX workflow](https://github.com/kylelmorris/emdb.chimerax_make_image_movie). It uses a locally bundled Mol* viewer inside headless Chromium, with
software WebGL (SwiftShader) by default. Rendering needs no desktop session, X11,
Xvfb, GPU, ChimeraX installation, or internet connection after setup. The same
entrypoint works on Linux and macOS, including Apple Silicon.

## Installation

### Miniconda / Miniforge (recommended)

From this repository, create a dedicated environment:

```sh
conda env create -f environment.yml
conda activate emdb-molstar
npm ci --prefix molstar-renderer
```

The environment file installs Python 3.12, NumPy, mrcfile, psutil, Node.js 22 (including
npm), and a GPL build of FFmpeg with the `libx264` encoder from conda-forge. The
same file is used on Linux, Intel Macs, and Apple Silicon Macs; let Conda select
your machine's native architecture. No additional venv, Homebrew, or pip install
is needed for the renderer. Mol* and Playwright are installed locally by npm.
Conda dry-run resolution has been verified for `linux-64`, `osx-64`, and
`osx-arm64`; this checks dependency compatibility without installing environments.

Install Chromium after activating the environment:

```sh
# macOS
node molstar-renderer/node_modules/playwright/cli.js install chromium

# Debian/Ubuntu Linux, including headless servers
node molstar-renderer/node_modules/playwright/cli.js install --with-deps chromium
```

On Linux, Conda supplies the application dependencies, but Chromium still needs
OS libraries. `--with-deps` installs those through the system package manager and
may require sudo. On a server without sudo, ask the administrator to install the
[Playwright Chromium system dependencies](https://playwright.dev/docs/browsers#install-system-dependencies),
then run the command without `--with-deps` to download the browser into your user
cache. A display server is not required. Other Linux distributions may require
manual installation of equivalent OS libraries.

Check that the environment's executables are selected:

```sh
python --version
node --version                 # should be v22.x
npm --version
ffmpeg -hide_banner -encoders  # should include libx264, mjpeg, and apng
```

Run an image and movie using the original `onscreen` preset (720 frames at 25 fps):

```sh
python emdb.molstar_make_image_movie.py --mrc map.mrc --format both \
  --quality onscreen --movie-format h264 --outdir results
```

The `--frames` option overrides the preset's total frame count. The web presets
use 360 frames by default, matching the original script; add `--frames 720` to
keep web resolution while producing a 720-frame movie. Short frame counts in the
fast-preview example below are only for checking appearance before a full render.

For an environment created before resource reporting was added, install its new
dependency once with `conda install -n emdb-molstar -c conda-forge psutil`.

Activate `emdb-molstar` in each new terminal. For an unattended job, run from the
repository directory using `conda run`:

```sh
conda run --no-capture-output -n emdb-molstar \
  python emdb.molstar_make_image_movie.py --mrc /data/map.mrc \
  --format both --quality web2 --movie-format h264 --outdir /data/results
```

If another scientific software suite overrides PATH, explicitly choose the Conda
executables after activation:

```sh
"$CONDA_PREFIX/bin/python" emdb.molstar_make_image_movie.py --mrc map.mrc \
  --format both --node "$CONDA_PREFIX/bin/node" --ffmpeg "$CONDA_PREFIX/bin/ffmpeg"
```

### Alternative: Python venv

Use Python 3.9+ and **Node.js 22+**, with Node.js/npm installed separately.
From this repository:

```sh
python3 -m venv .venv-molstar
source .venv-molstar/bin/activate
python -m pip install -r requirements-molstar.txt
npm ci --prefix molstar-renderer
```

Install Chromium once. On Linux, the second command also installs Chromium's OS
libraries and may request sudo:

```sh
# macOS
npm --prefix molstar-renderer run install-browser

# Debian/Ubuntu Linux
node molstar-renderer/node_modules/playwright/cli.js install --with-deps chromium
```

Alternatively, supply an existing Chrome/Chromium executable with `--browser`.
For example, on macOS:

```sh
python emdb.molstar_make_image_movie.py --mrc map.mrc \
  --browser '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
```

For the venv setup, movie encoding also needs FFmpeg on PATH (`brew install ffmpeg` on macOS;
`sudo apt-get install ffmpeg` on Debian/Ubuntu). Its build needs `libx264`,
`mjpeg`, and `apng` encoders for the corresponding output formats. Use `--ffmpeg`
or `--node` to choose an executable outside PATH. Images do not need FFmpeg.

## Examples

```sh
# Still image; default contour is 6 sigma, default palette is blue
python emdb.molstar_make_image_movie.py --mrc emd_1234.map.gz

# Image plus full rotation, headless on either platform
python emdb.molstar_make_image_movie.py --mrc emd_1234.map.gz \
  --format both --quality web2 --movie-format h264 --outdir results

# Transparent, labelled still; all rotations are in degrees
python emdb.molstar_make_image_movie.py --mrc map.mrc --model model.cif.gz \
  --contour 0.025 --transparent --label --turnxyz=-90,15,30

# Auth chain IDs, optional all: default, nearest-atom map colour zones
python emdb.molstar_make_image_movie.py --mrc map.mrc --model model.pdb \
  --colour chain --chain-colours 'all:green A:orange B:cyan C:lightblue'

# Animated PNG, original web profile
python emdb.molstar_make_image_movie.py --mrc map.mrc \
  --format movie --movie-format apng --quality web2

# Interactive preview in Chromium, without rendering an image or movie
python emdb.molstar_make_image_movie.py --mrc map.mrc --preview

# Open the preview in your default local browser instead
python emdb.molstar_make_image_movie.py --mrc map.mrc --preview browser

# Small test render before a large render
python emdb.molstar_make_image_movie.py --mrc map.mrc --format both \
  --width 256 --height 256 --supersample 1 --frames 36 --fps 12

# Prepare scenes without Node, Chromium, FFmpeg, or rendering
python emdb.molstar_make_image_movie.py --mrc map.mrc --format both --script-only
```

`--auto-contour` (also `--auto_contour`) supports `rmsd`, `p99`, `hybrid`,
`3sig`, `6sig`, `9sig`, and `abs30`, using the same NumPy formulas as the original.
An explicit `--contour` takes precedence. Gzip-compressed `*.map.gz` and
`*.mrc.gz` maps, plus PDB/mmCIF models, are read without creating, overwriting,
or deleting uncompressed files beside the inputs.
The first model/frame in a structure is used, without expanding biological assemblies.

Palettes: `kelly`, `blue`, `emdb`, `rainbow`, `rainbowr`, `sunrise`, `chain`.
`--color` aliases `--colour`. CSS colour names and hex values are accepted for
chain overrides and backgrounds. Chain zones default to 2 Angstroms; adjust with
`--zone-radius`. Unzoned surface vertices stay cornflower blue. Models use polymer
cartoons, with royal blue for Kelly, grey for radial palettes, or chain colours.

## Outputs and scene replay

Add `--preview` to your normal command to inspect the same scene settings in a
visible Chromium window without rendering. Close Chromium to finish.
`--preview browser` opens your default browser and prints a local URL; keep the
terminal running while viewing, then press Ctrl-C to stop the preview server.
If automatic browser opening is unavailable, open the printed URL manually.
Use `--format movie --preview` to inspect movie framing. With `--format both`,
previews open sequentially (movie first); in default-browser mode, preview each
format separately because Ctrl-C ends the command.
Rotation, zoom, and pan changes made with the mouse are temporary and are not
saved to the render recipe. Set `--turnxyz` and other command options for the
final render, then rerun without `--preview`. Preview cannot be combined with
`--script-only`. The existing `--browser` option selects a Chromium executable
for `--preview` rather than selecting the default-browser preview mode.

For an input `map.mrc`, default outputs are placed beside the input:

* `map_molstar_image.png`
* `map_molstar_movie.mov` (or `.mp4`, `.avi`, `.apng`)
* `map_molstar_image_script.json` / `map_molstar_movie_script.json`
* `map_molstar_image_session_script.json` / `map_molstar_movie_session_script.json`
* `map_molstar_summary.txt`

Only the selected formats are produced. Use `--outdir`/`--out-dir` and `--outname`
to set the directory and filename prefix. Summaries record the command, inputs,
contour, and outputs, and distinguish planned outputs in script-only mode.
`--no-summary`, `--no-save-script`, and `--no-save-session` suppress these files;
disabling saved scripts still performs the requested render.

Render recipes are JSON rather than ChimeraX `.cxc` commands. They include the
resolved contour and all render settings, and can be edited and rerun:

```sh
node molstar-renderer/render.mjs results/map_molstar_image_script.json

# Interactive rotation/zoom in a visible Chromium window (requires a desktop)
node molstar-renderer/render.mjs results/map_molstar_image_session_script.json

# Serve the interactive scene without launching a browser, including on a server
node molstar-renderer/render.mjs results/map_molstar_image_session_script.json --serve
```

`--serve` prints a loopback URL with a random port and token. To inspect a remote
scene, forward the printed port, e.g. `ssh -L 54321:127.0.0.1:54321 host`, then
open the full printed URL locally. Ctrl-C stops the server. Sessions support
Mol* mouse rotation, zoom and pan. `--no-exit` on the Python entrypoint opens a
visible browser and keeps it open after rendering. Scenes refer to absolute input
paths and the local backend; update paths when moving them to another machine.
No map data is embedded in the JSON. Labels stay fixed at the bottom right.

## Quality profiles

Still images retain the original **750 × 750, 4× supersampling** default,
regardless of `--quality`. Movie profiles match the original settings:

| Quality | Output pixels | Supersampling | Frames / turn | FPS |
| --- | --- | --- | --- | --- |
| publication | 1400 × 1400 | 4 | 720 | 30 |
| presentation | 750 × 750 | 4 | 720 | 30 |
| onscreen | 600 × 600 | 2 | 720 | 25 |
| web | 513 × 270 | 1 | 360 | 25 |
| web1 | 513 × 270 | 2 | 360 | 25 |
| web2 | 513 × 270 | 3 | 360 | 25 |
| web3 | 513 × 270 | 4 | 360 | 25 |

`--width`, `--height`, `--supersample`, `--frames`, and `--fps` override the
defaults. Each movie completes exactly one turn, without repeating the first frame
at the end. PNG frames are rendered sequentially to temporary disk storage, encoded,
then removed. Allow ample RAM and temporary disk space for large maps and publication
movies; software rendering is substantially slower than GPU rendering. `--hardware`
opts into available hardware WebGL. `--timeout` controls scene loading in seconds.
Existing finished outputs are replaced only after successful rendering/encoding.

## Terminal performance report

Every Python entrypoint run prints contour-selection time, elapsed time for each
image/movie render, total wall-clock time, and peak sampled process-tree memory.
Movie output also prints the requested frame count, FPS, and playback duration.
Render timing includes browser startup, scene loading, drawing, and movie encoding.
Total time includes preparation and output writing; `--no-exit` also includes the
time spent keeping the interactive browser open. Reports are printed on failures
and keyboard interrupts as well as successful runs, independently of `--no-summary`.

Memory is the maximum simultaneous sum of RSS for Python and its descendants,
including Node.js, Chromium processes, and FFmpeg, sampled every 0.1 seconds using
[psutil](https://psutil.readthedocs.io/stable/#psutil.Process.memory_info).
It is an approximate RAM measurement: very brief peaks can be missed, shared pages
can be counted in multiple processes, and GPU memory is not measured. Processes
the OS prevents reading are skipped and the report is marked partial. Direct
`node .../render.mjs` scene replay does not include this Python resource report.

## Automatic framing

The default `--framing auto` fits the visible map isosurface **and** model cartoons,
after the initial camera turns, to the output aspect ratio. It uses Mol*'s scene
bounds, mesh positions and instance transforms, plus its camera focus/snapshot APIs.
The surface that is actually drawn determines the fit, rather than the MRC box or
the conservative isosurface bounding sphere. Padding defaults to 5% on each edge:

```sh
python emdb.molstar_make_image_movie.py --mrc map.mrc --model model.cif \
  --format movie --quality web --frame-padding 0.05
```

Use `--frame-padding 0.02` for a tighter fit, or a larger fraction for more space.
Values must be at least zero and less than 0.5. A still image fills its limiting
dimension at the selected orientation. Movies use one constant camera scale and
center that fit the geometry throughout the complete 360-degree rotation. The
analytic rotation envelope avoids clipping between frames and avoids zoom changes
during playback. A narrow side view will consequently occupy less width than the
widest view. Labels reserve a strip below the geometry.

`--framing sphere` uses Mol*'s built-in combined bounding-sphere focus directly;
it is safer for future representations without CPU mesh vertices but leaves more
empty space. Auto mode falls back to this method for such representations. Model
parts distant from the map and isolated density islands are included, so remove
unwanted geometry in the inputs if it should not influence framing. Auto framing
does not change the selected initial orientation or stretch the image to fill both
dimensions. Existing JSON recipes without framing fields use the new auto defaults.

## Engine differences and limits

* Mol* lighting, contour triangulation, silhouettes, camera fitting, and radial
  interpolation differ from ChimeraX. These are equivalent workflows, not
  pixel-identical renders. Radial gradients use the isosurface bounding sphere.
* `MIT` is an external ChimeraX neural network plugin, not a built-in contour
  formula. This implementation does **not** port its predictor or weights. Run the
  [upstream calc_level plugin](https://github.com/mariacarreira/calc_level_ChimeraX)
  separately and pass its result as `--contour VALUE`; requesting MIT without a
  value fails explicitly. There is no silent substitute.
* Transparent backgrounds apply to still PNGs. Movies remain opaque. MP4/MOV use
  H.264; odd dimensions use YUV444 so web widths remain exactly 513 pixels. Some
  older players require even dimensions and YUV420; use `--width 514` for those.
  AVI uses high quality MJPEG; APNG loops indefinitely.
* Browser sessions are replayable Mol* scenes, not ChimeraX sessions or full
  Mol* editing interfaces. There is no ChimeraX `--chimerax`/`--ignore-check` option.
* Rendering runs with Chromium's sandbox enabled. In a trusted container where the
  OS cannot provide that sandbox, explicitly pass `--no-sandbox`. This is normally
  unnecessary on a Mac or a Linux host with working browser sandbox support.

## Linux container

```sh
docker build -f Dockerfile.molstar -t emdb-molstar .
docker run --rm --init --shm-size=1g -v "$PWD:/data" emdb-molstar \
  --mrc /data/map.mrc --outdir /data/results --format both \
  --quality web --movie-format h264 --no-sandbox
```

The image includes matching Playwright browsers, Mol*, Python dependencies, and
FFmpeg. The example explicitly disables Chromium's sandbox inside the container;
use it with trusted inputs. Output files are owned by the container's root user.
Docker is optional; the native installation also runs headlessly.

## Apptainer / Singularity on SLURM

`Singularity.molstar.def` is the equivalent of `Dockerfile.molstar` for HPC use.
It starts from the same pinned Playwright image and installs the same Python,
Node.js, Mol*, Chromium and FFmpeg dependencies. The resulting `.sif` includes the
application code and browsers; Miniconda is not needed on the compute nodes.
It uses CPU software rendering, so request a CPU node rather than a GPU node.

### Build once on Linux

Run from the repository root so `%files` can find the source files:

```sh
# Load the module provided by your site, if needed (the name/version varies).
module load apptainer
apptainer build --fakeroot emdb-molstar.sif Singularity.molstar.def
```

If your site uses SingularityCE, use `singularity` in place of `apptainer` in the
commands. Building needs network access and root/fakeroot support. If your site
does not allow fakeroot builds, ask the administrator to build it, or build on
another Linux machine with `sudo apptainer build emdb-molstar.sif Singularity.molstar.def`
and copy the SIF to shared cluster storage. Build for the compute nodes' CPU
architecture; an Apple Silicon build cannot be run directly on x86-64 nodes.
On a Mac, use a Linux VM or an allowed Linux build host.

The definition includes a `%test` that renders a synthetic map as a PNG and a
four-frame H.264 movie, decodes the movie, and checks sizes and frame count.
It runs during a normal build and can also be rerun later:

```sh
apptainer test --cleanenv emdb-molstar.sif
```

Do not build or run a render on a login node unless your site's policy permits it.
Perform runtime tests in an interactive allocation or batch job.

### Automated releases

GitHub Actions validates the Apptainer definition on pull requests and changes to
the container inputs on `main`; see `.github/workflows/apptainer-ci.yml`. It
builds a SIF, executes the definition's smoke test, and reports its SHA-256
digest without retaining the generated image.

To publish a production image, tag the intended source commit with a version
beginning with `v` and push the tag:

```sh
git tag v1.0.0
git push origin v1.0.0
```

The publish workflow builds and smoke-tests a fresh image, then pushes it to
the GitHub Container Registry (GHCR) as an Apptainer ORAS artifact. Pull the
immutable version tag on the HPC system into shared project storage:

```sh
apptainer pull emdb-molstar-v1.0.0.sif \
  oras://ghcr.io/emdb-empiar/molstar_make_image_movie:v1.0.0
```

The workflow also advances the mutable `latest` tag for convenience:

```sh
apptainer pull emdb-molstar-latest.sif \
  oras://ghcr.io/emdb-empiar/molstar_make_image_movie:latest
```

Use a version tag for recorded or production analyses; `latest` can change
whenever a newer version tag is published.

For a private GHCR package, authenticate first using a GitHub personal access
token with `read:packages`:

```sh
apptainer registry login --username YOUR_GITHUB_USERNAME oras://ghcr.io
```

The generated SIF is deliberately not committed to Git: it is a large binary
published as an immutable registry artifact for the source tag. The package can
be made public in its GitHub Packages settings if anonymous pulls are desired.

### Submit a batch job

The supplied job script defaults to one task, four CPUs, 8 GiB RAM, and one hour.
Load your container module first, then submit from the repository root:

```sh
sbatch slurm/molstar.sbatch "$PWD/emdb-molstar.sif" "$PWD" \
  --mrc data/emd_13427.map --model data/7phr.cif \
  --format movie --quality web --movie-format h264 --frames 720 \
  --contour 0.334 --turnxyz=0,-90,0 --outdir results --outname emd_13427_slurm
```

Arguments after the project directory are passed unchanged to the renderer,
including chain colours, framing, contour, transparency, and output settings.
The example uses the latest map contour/orientation but the default blue palette;
add your `--colour chain --chain-colours '...'` arguments for chain colours.
The script detects `apptainer` or `singularity` automatically. To choose explicitly,
export `CONTAINER_RUNTIME=singularity` before submission. Adjust resource limits,
account and partition for your site, for example:

```sh
sbatch --partition=YOUR_PARTITION --account=YOUR_ACCOUNT --mem=16G --time=02:00:00 \
  slurm/molstar.sbatch /shared/containers/emdb-molstar.sif /shared/project \
  --mrc data/map.mrc --format both --quality onscreen --outdir results
```

The project directory is mounted read/write at `/work`, and relative map, model,
and output paths resolve there. Store the inputs and results under that directory;
extra external input paths need an additional bind in the job script. Choose
`--outdir results` so the renderer does not write alongside a read-only input.
Output files belong to the submitting user. Timing, frame count, and sampled
process-tree memory appear in `molstar-JOBID.out`; errors go to `molstar-JOBID.err`
in the submission directory. A nonzero renderer exit code is propagated to SLURM.
Node failure, OOM kills, or `SIGKILL` can prevent the final Python report; consult
the job's SLURM accounting information in that case.

The script uses `srun` with CPU affinity and isolates the container from active
Conda environments with `--cleanenv`. It creates private temporary storage under
`SLURM_TMPDIR` (falling back to `TMPDIR` or `/tmp`), binds it at `/tmp`, and removes
it on job exit. Chromium profiles and caches use that storage. Temporary movie
PNG frames are currently written beside the output file, so `--outdir results`
also requires sufficient space on the project filesystem. Larger maps and
publication presets can need substantially more RAM and disk than this example.

The SIF runscript passes `--no-sandbox` for compatibility with HPC namespace
restrictions; use trusted local scientific inputs. It still runs as your normal
cluster user. Unlike Docker, there is no daemon or `--shm-size` option involved;
Playwright's default Chromium flags send shared-memory files to writable `/tmp`.
No runtime downloads, display, Xvfb, `--nv`, or GPU allocation are needed.

For an interactive allocation, run the SIF directly:

```sh
apptainer run --cleanenv --bind "$PWD:/work" --pwd /work emdb-molstar.sif \
  --mrc data/emd_13427.map --format image --outdir results
```

Container definitions and bind/environment conventions follow the
[Apptainer definition-file documentation](https://apptainer.org/docs/user/latest/definition_files.html),
[bind-mount documentation](https://apptainer.org/docs/user/latest/bind_paths_and_mounts.html),
and [environment documentation](https://apptainer.org/docs/user/latest/environment_and_metadata.html).
The definition and batch-script syntax can be checked locally, but an actual
SIF build and SLURM run must be verified on a Linux host with the runtime installed.

## Validation

```sh
# Optional test dependencies: choose the command for your setup
conda install -n emdb-molstar -c conda-forge pillow imageio-ffmpeg
# Or, for the venv setup:
python -m pip install Pillow imageio-ffmpeg
python -m unittest discover -s tests -v
EMDB_RENDER_TESTS=1 python -m unittest discover -s tests -v
```

The integration suite renders a synthetic gzip map, transparent labelled PNG,
gzip model cartoons, and chain zones. It encodes and decodes all four movie formats,
checks exact odd pixel dimensions and frame counts, and verifies that the camera
rotates. `EMDB_NODE`, `EMDB_BROWSER`, `EMDB_FFMPEG`, and `EMDB_NO_SANDBOX=1` provide
test environment overrides. A GitHub Actions matrix is included for Ubuntu and
macOS. Local execution has been verified on macOS; Linux/container execution must
be verified on a Linux runner.

Mol* usage follows its [plugin examples](https://github.com/molstar/molstar/tree/v4.18.0/src/examples)
and [volume representation implementation](https://github.com/molstar/molstar/blob/v4.18.0/src/mol-repr/volume/isosurface.ts).
