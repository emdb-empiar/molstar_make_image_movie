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

### Movie using the prototype appearance

Run from the repository directory with the `emdb-molstar` environment activated.
This uses the map and CIF model in `data/`, with the blue map palette, ivory
model, 40% map transparency, orthographic projection, and the contour and
starting orientation used during prototyping:

```sh
python emdb.molstar_make_image_movie.py \
  --mrc data/emd_13427.map --model data/7phr.cif \
  --format movie --movie-format h264 --quality presentation \
  --colour-map blue --colour-model '#e6d9be' --transparent-map 0.4 \
  --projection orthographic --contour 0.334 --turnxyz=0,-90,0 \
  --width 750 --height 750 --supersample 2 --frames 720 --fps 30 \
  --background '#161f28' \
  --outdir results/prototype --outname emd_13427_blue_ivory
```

This produces `results/prototype/emd_13427_blue_ivory_molstar_movie.mp4`: a
750 × 750 H.264 movie with 2× supersampling and a full 360-degree rotation
about screen Y. Its 720 frames at 30 fps give 24 seconds of playback. The
background is opaque; 40% transparency applies to the map surface. Ivory is
also the default model colour, specified explicitly here to record the look.
Render and interactive-session recipes and a summary are saved alongside it.

Append `--preview` to inspect the movie scene without encoding. For a short
test movie like the prototype, append `--frames 36 --fps 12` to produce a
three-second rotation before rendering the full movie. Replace the input paths
and select a suitable contour when using another dataset.

### XYZ image set scaled to the molecule

Use `--image-xyz --image-scale molecule` to save the X, Y and Z views at one
common physical scale, fitted to the displayed map surface and model:

```sh
python emdb.molstar_make_image_movie.py \
  --mrc data/emd_13427.map --model data/7phr.cif \
  --format image --image-xyz --image-scale molecule \
  --image-xyz-suffixes X,Y,Z \
  --colour-map blue --colour-model '#e6d9be' --transparent-map 0.4 \
  --projection orthographic --contour 0.334 --turnxyz=0,-90,0 \
  --width 1200 --height 1200 --supersample 4 \
  --transparent-background \
  --outdir results/prototype --outname emd_13427_blue_ivory_xyz
```

The three panel images are saved as individual PNG files:

* `results/prototype/emd_13427_blue_ivory_xyz_molstar_image_X.png`
* `results/prototype/emd_13427_blue_ivory_xyz_molstar_image_Y.png`
* `results/prototype/emd_13427_blue_ivory_xyz_molstar_image_Z.png`

A normal-orientation still, `emd_13427_blue_ivory_xyz_molstar_image.png`, is
also saved, along with recipes and a summary. All four stills are 1200 × 1200
with 4× supersampling (rendered internally at 4800 × 4800), transparent
backgrounds and the same physical scale and reference centre.
Keep them at equal pixel dimensions when arranging the XYZ panels into a
figure. The common framing envelope includes all four orientations, so a
smaller projection is not enlarged independently. The X/Y/Z views look from
the positive input axes; `--turnxyz` sets the normal still's orientation.

For the full map-box context instead, change to `--image-scale box` and add
`--map-box-outline ivory` or `--map-box-outline dark-grey`. Use `--format both`
to also render a movie; `--image-scale` and `--image-xyz` control the stills.

### XYZ panels with a grey box, white background and perspective

To show the full map box in dark grey on an opaque white background, use box
scaling and perspective projection. This retains 1200 × 1200 output with 4×
supersampling, the blue map palette, ivory model and 40% map transparency:

```sh
python emdb.molstar_make_image_movie.py \
  --mrc data/emd_13427.map --model data/7phr.cif \
  --format image --image-xyz --image-scale box \
  --image-xyz-suffixes X,Y,Z --map-box-outline dark-grey \
  --colour-map blue --colour-model '#e6d9be' --transparent-map 0.4 \
  --projection perspective --contour 0.334 --turnxyz=0,-90,0 \
  --width 1200 --height 1200 --supersample 4 \
  --background white \
  --outdir results/prototype --outname emd_13427_blue_ivory_xyz
```

The X/Y/Z filenames follow the example above. `--image-scale box` keeps the
entire outline in frame. The views share a camera distance and field of view;
perspective makes nearer geometry appear larger. Omit
`--transparent-background` so the white background is saved in the PNGs.

### Other examples

```sh
# Still image; default contour is 6 sigma, default palette is blue
python emdb.molstar_make_image_movie.py --mrc emd_1234.map.gz

# Image plus full rotation, headless on either platform
python emdb.molstar_make_image_movie.py --mrc emd_1234.map.gz \
  --format both --quality web2 --movie-format h264 --outdir results

# Transparent, labelled still; all rotations are in degrees
python emdb.molstar_make_image_movie.py --mrc map.mrc --model model.cif.gz \
  --contour 0.025 --transparent-background --label --turnxyz=-90,15,30

# Auth chain IDs, optional all: default, nearest-atom map colour zones
python emdb.molstar_make_image_movie.py --mrc map.mrc --model model.pdb \
  --colour-map chain --colour-chain 'all:green A:orange B:cyan C:lightblue'

# Semi-transparent map with the model visible through it
python emdb.molstar_make_image_movie.py --mrc map.mrc --model model.cif \
  --transparent-map 0.5

# Colour the entire model orange (CSS names and hex values are accepted)
python emdb.molstar_make_image_movie.py --mrc map.mrc --model model.cif \
  --colour-model orange

# Normal still plus three orthogonal views along the input map X, Y and Z axes
python emdb.molstar_make_image_movie.py --mrc map.mrc --format image --image-xyz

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
`--color-map` aliases `--colour-map`. CSS colour names and hex values are accepted for
chain overrides and backgrounds. Chain zones default to 2 Angstroms; adjust with
`--zone-radius`. Unzoned surface vertices stay cornflower blue. Models use polymer
cartoons coloured uniformly ivory (`#e6d9be`) by default for every map palette.
Use `--colour-model COLOUR` (also `--color-model`) to colour the whole displayed
model uniformly, using the same CSS colour names or hex values as
`--colour-chain`, e.g. `orange` or `'#ff8800'`. It is used when `--model` is
supplied, works with CIF and PDB inputs, and preserves
the map's palette and chain zones. It applies to images, movies, and previews.

The help menu groups options under `map model configuration`,
`scene configuration`, `image configuration`, `movie configuration`, and
`running configuration`. Shared scene settings include width, height, and
supersampling; movie quality profiles, encoding format, frames, and frame rate
are grouped under movie configuration.
`--transparent-background` gives still PNGs a transparent background; movie
backgrounds remain opaque. `--transparent-map FRACTION` controls the map surface
independently: `0` is opaque (default), `0.5` is 50% transparent, and `1` is fully
transparent. It applies to images, movies, and previews, leaving model opacity
unchanged. The renamed options are `--colour-map` (formerly `--colour`),
`--colour-chain` (formerly `--chain-colours`), and `--transparent-background`
(formerly `--transparent`). Update existing commands to use these names.

Labels are **off by default**. Add `--label` to any rendering or preview command
to show the map input identifier and, when a model is supplied, its identifier
at the bottom right. For these inputs the label reads
`EMD-ID: emd_13427 | PDB ID: 7phr`. It applies to the normal image, every XYZ
image, movie frames, and interactive previews. Omit `--label` for unlabelled
outputs, as in the prototype commands above.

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

Under image configuration, `--image-xyz` adds `map_molstar_image_x.png`,
`map_molstar_image_y.png`, and `map_molstar_image_z.png` when `--format image`
or `both` is selected. The normal image is also saved. These orthogonal views
view from the positive input map axes, independently of `--turnxz`/`--turnxyz`,
which still control the normal image and movie. Each view uses the same contour,
colours, transparency, labels, dimensions, and framing settings. All four stills
share one physical scale and reference centre, so the XYZ views do not zoom
independently. Each also gets its own replay/session recipes unless disabled. Script-only
mode prepares all views without rendering; preview opens them sequentially.
The flag has no effect with `--format movie`.

`--image-scale molecule` (default) sizes the image to the displayed map surface
and model. For an XYZ set it fits a common bounding envelope across every view,
including the normal image orientation. `--image-scale box` instead uses the
full map grid box in physical coordinates, including voxel sampling, origin,
axis order and cell angles. This keeps the density in the context of its map
box, and its scale stays fixed when the contour changes. It uses the stored map
extent, which may cover only part of a crystallographic unit cell. Box scaling
takes precedence over `--framing`; a model outside the box may extend beyond
the image. These options affect stills and their previews, leaving movies unchanged.

`--projection orthographic` (default) uses
parallel projection: physical scale
is independent of depth, making it suitable for comparing XYZ views.
`--projection perspective` adds perspective depth with a 45-degree vertical
field of view: nearer geometry appears larger. XYZ images retain a common
camera distance and field of view, but apparent scale varies with depth.
Both modes preserve the same X/Y/Z view directions and work for images, movies
and previews; map-box outlines use the same
camera projection as the density and model.

`--map-box-outline` draws the twelve physical map-box edges in ivory (`#e6d9be`).
Use `--map-box-outline dark-grey` for dark grey (`#555555`), or explicitly choose
`--map-box-outline ivory`. The outline is off by default and applies to stills,
movies and interactive previews. It rotates with the scene and is independent
of map transparency. Adding it preserves the existing image scale; use
`--image-scale box` to keep the full outline in frame. The outline uses the same
map grid origin, sampling, axis order and cell geometry as box scaling.

`--image-xyz-suffixes front,side,top` changes the X/Y/Z image filenames to
`map_molstar_image_front.png`, `map_molstar_image_side.png`, and
`map_molstar_image_top.png`. Recipes and session filenames follow the same
suffixes. Supply three distinct filename suffixes, in X, Y, Z order.

```sh
python emdb.molstar_make_image_movie.py --mrc map.mrc --model model.cif \
  --image-xyz --image-scale box --map-box-outline ivory \
  --image-xyz-suffixes front,side,top
```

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
No map data is embedded in the JSON. When enabled with `--label`, labels stay
fixed at the bottom right.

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

## Apptainer / Singularity on HPC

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

The definition includes a `%test` that renders a synthetic map and model as
normal/XYZ PNGs and a four-frame H.264 movie. It checks the ivory model default,
map transparency, shared XYZ scale, custom suffixes, both outline colours and
projection modes, image sizes, decoded movie frames, and resource reporting.
Rebuild the SIF after changing the renderer: it embeds the Python/JavaScript
source and does not pick up newer code from a bound project directory. No new
dependencies are needed for the colour, XYZ, scaling, outline or projection
features. The smoke test runs during a normal build and can also be rerun later:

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
The definition syntax can be checked locally, but an actual SIF build and runtime
test must be verified on a Linux host with the runtime installed.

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
