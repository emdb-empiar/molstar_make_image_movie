// Browser side of the renderer. All imports are bundled locally; no CDN is used.
import { PluginContext } from 'molstar/lib/mol-plugin/context';
import { DefaultPluginSpec } from 'molstar/lib/mol-plugin/spec';
import { PluginConfig } from 'molstar/lib/mol-plugin/config';
import { StateTransforms } from 'molstar/lib/mol-plugin-state/transforms';
import { createVolumeRepresentationParams } from 'molstar/lib/mol-plugin-state/helpers/volume-representation-params';
import { Volume } from 'molstar/lib/mol-model/volume';
import { Unit } from 'molstar/lib/mol-model/structure';
import { isPositionLocation } from 'molstar/lib/mol-geo/util/location-iterator';
import { Vec3, Mat4 } from 'molstar/lib/mol-math/linear-algebra';
import { Color } from 'molstar/lib/mol-util/color';
import { ColorThemeCategory } from 'molstar/lib/mol-theme/color/categories';
import { Asset } from 'molstar/lib/mol-util/assets';
import { RuntimeContext } from 'molstar/lib/mol-task';
import { ParamDefinition as PD } from 'molstar/lib/mol-util/param-definition';
import { SsaoParams } from 'molstar/lib/mol-canvas3d/passes/ssao';
import { OutlineParams } from 'molstar/lib/mol-canvas3d/passes/outline';
import { fitScene } from './framing';
import { addMapBoxOutline } from './box-outline';

function cssColour(value) {
    if (!CSS.supports('color', value)) throw new Error(`Invalid CSS colour: ${value}`);
    const ctx = document.createElement('canvas').getContext('2d');
    ctx.fillStyle = value;
    ctx.fillRect(0, 0, 1, 1);
    const [r, g, b, a] = ctx.getImageData(0, 0, 1, 1).data;
    if (a !== 255) throw new Error('Colours must be opaque; use --transparent-background for the background.');
    return Color((r << 16) | (g << 8) | b);
}

// Spatial hashing keeps nearest-atom zone colouring linear in surface size.
function atomZones(structure, colours, radius) {
    const buckets = new Map();
    const key = (x, y, z) => `${x},${y},${z}`;
    const pos = Vec3();
    const fallback = colours.all ?? cssColour('grey');
    const chainColour = (unit, element) => {
        if (!Unit.isAtomic(unit)) return fallback;
        const ci = unit.model.atomicHierarchy.chainAtomSegments.index[element];
        const chain = unit.model.atomicHierarchy.chains.auth_asym_id.value(ci);
        return colours[chain] ?? fallback;
    };
    for (const unit of structure.units) {
        for (const element of unit.elements) {
            unit.conformation.position(element, pos);
            const k = key(...pos.map(v => Math.floor(v / radius)));
            if (!buckets.has(k)) buckets.set(k, []);
            buckets.get(k).push([pos[0], pos[1], pos[2], chainColour(unit, element)]);
        }
    }
    return {
        chainColour,
        at(p) {
            const cell = p.map(v => Math.floor(v / radius));
            let best = radius * radius, colour = cssDefault;
            for (let x = -1; x <= 1; x++) for (let y = -1; y <= 1; y++) for (let z = -1; z <= 1; z++) {
                for (const atom of buckets.get(key(cell[0] + x, cell[1] + y, cell[2] + z)) ?? []) {
                    const d = (p[0] - atom[0]) ** 2 + (p[1] - atom[1]) ** 2 + (p[2] - atom[2]) ** 2;
                    if (d <= best) { best = d; colour = atom[3]; }
                }
            }
            return colour;
        },
    };
}
const cssDefault = Color(0x6495ed);

function provider(name, factory) {
    return { name, label: name, category: ColorThemeCategory.Misc,
        factory, getParams: () => ({}), defaultValues: {}, isApplicable: () => true };
}

function rotate(v, axis, degrees) {
    const direction = { x: Vec3.unitX, y: Vec3.unitY, z: Vec3.unitZ }[axis];
    return Vec3.transformMat4(Vec3(), v, Mat4.fromRotation(Mat4(), degrees * Math.PI / 180, direction));
}

window.emdbReady = (async () => {
    const cfg = await (await fetch('scene')).json();
    const spec = DefaultPluginSpec();
    spec.config = [[PluginConfig.General.AllowMajorPerformanceCaveat, true]];
    spec.layout = { initial: { isExpanded: false, showControls: false } };
    const plugin = new PluginContext(spec);
    await plugin.init();
    if (!plugin.mount(document.getElementById('viewer'))) throw new Error('WebGL initialization failed.');
    window.plugin = plugin;
    const canvas = plugin.canvas3d;
    canvas.setProps({
        // Keep late scene commits from replacing the fitted camera during capture.
        camera: { mode: cfg.projection ?? 'orthographic', manualReset: true },
        renderer: { backgroundColor: cssColour(cfg.background), ambientIntensity: 0.6 },
        transparentBackground: cfg.transparent,
        postprocessing: {
            occlusion: { name: 'on', params: PD.getDefaultValues(SsaoParams) },
            outline: { name: 'on', params: { ...PD.getDefaultValues(OutlineParams), scale: 1, includeTransparent: true } },
        },
    });
    const raw = await plugin.builders.data.download({ url: Asset.Url(new URL('map', location.href).href), isBinary: true });
    const parsed = await plugin.dataFormats.get('ccp4').parse(plugin, raw);
    const volume = parsed.volume.data;
    if (!volume) throw new Error('Mol* could not parse the map.');
    if (!(cfg.contour > volume.grid.stats.min && cfg.contour < volume.grid.stats.max)) {
        throw new Error(`Contour ${cfg.contour} is outside the map range (${volume.grid.stats.min}, ${volume.grid.stats.max}); no surface can be drawn.`);
    }
    let structure, zones;
    if (cfg.model) {
        const modelColour = cssColour(cfg.modelColour ?? '#e6d9be');
        const modelRaw = await plugin.builders.data.download({ url: Asset.Url(new URL('model', location.href).href), isBinary: false });
        const format = /\.(cif|mmcif)(\.gz)?$/i.test(cfg.model) ? 'mmcif' : 'pdb';
        const trajectory = await plugin.builders.structure.parseTrajectory(modelRaw, format);
        const model = await plugin.builders.structure.createModel(trajectory);
        structure = await plugin.builders.structure.createStructure(model, { name: 'model', params: {} });
        if (cfg.colour === 'chain') {
            const colours = Object.fromEntries(Object.entries(cfg.chainColours).map(([k, v]) => [k, cssColour(v)]));
            zones = atomZones(structure.data, colours, cfg.zoneRadius);
        }
        const polymer = await plugin.builders.structure.tryCreateComponentStatic(structure, 'polymer');
        if (polymer) await plugin.builders.structure.representation.addRepresentation(polymer, {
            type: 'cartoon', color: 'uniform',
            colorParams: { value: modelColour },
        });
    }
    const sphere = Volume.Isosurface.getBoundingSphere(volume, Volume.IsoValue.absolute(cfg.contour));
    const palette = cfg.palette.map(cssColour);
    const factory = (_ctx, props) => ({ factory, granularity: 'vertex', props,
        color: loc => {
            if (!isPositionLocation(loc)) return palette[0];
            if (zones) return zones.at(loc.position);
            const t = Math.min(Vec3.distance(loc.position, sphere.center) / Math.max(sphere.radius, 0.001), 1) * (palette.length - 1);
            const i = Math.floor(t);
            return Color.interpolate(palette[i], palette[Math.min(i + 1, palette.length - 1)], t - i);
        },
    });
    plugin.representation.volume.themes.colorThemeRegistry.add(provider('emdb-map', factory));
    const repr = await plugin.build().to(parsed.volume).apply(StateTransforms.Representation.VolumeRepresentation3D,
        createVolumeRepresentationParams(plugin, volume, {
            type: 'isosurface', typeParams: { isoValue: Volume.IsoValue.absolute(cfg.contour), alpha: 1 - (cfg.transparentMap ?? 0), tryUseGpu: false },
            color: 'emdb-map',
        })).commit();
    canvas.commit(true);
    const framing = fitScene(plugin, cfg, volume);
    if (cfg.mapBoxOutline) await addMapBoxOutline(plugin, volume, cfg.mapBoxOutline);
    const initial = canvas.camera.getSnapshot();
    const offset = Vec3.sub(Vec3(), initial.position, initial.target), up = Vec3.clone(initial.up);
    function setFrame(angle) {
        let p = rotate(offset, 'y', -angle), u = rotate(up, 'y', -angle);
        // Object transforms are spin * Rz * Ry * Rx. The equivalent camera
        // transform is their inverse, so apply spin first then reverse the turns.
        // This keeps movie rotation around screen Y after the initial orientation.
        for (const [axis, degrees] of [...cfg.turns].reverse()) {
            p = rotate(p, axis, -degrees);
            u = rotate(u, axis, -degrees);
        }
        canvas.camera.setState({ ...initial, position: Vec3.add(Vec3(), initial.target, p), up: u }, 0);
        canvas.tick(performance.now(), { isSynchronous: true });
    }
    setFrame(0);
    const pass = canvas.getImagePass({ transparentBackground: cfg.transparent,
        cameraHelper: { axes: { name: 'off', params: {} } },
        multiSample: { mode: 'off' }, postprocessing: canvas.props.postprocessing });
    const w = cfg.width * cfg.supersample, h = cfg.height * cfg.supersample;
    const high = document.createElement('canvas'); high.width = w; high.height = h;
    const out = document.createElement('canvas'); out.width = cfg.width; out.height = cfg.height;
    window.emdbFrame = async angle => {
        setFrame(angle);
        const data = await pass.getImageData(RuntimeContext.Synchronous, w, h);
        high.getContext('2d').putImageData(data, 0, 0);
        const ctx = out.getContext('2d');
        ctx.clearRect(0, 0, cfg.width, cfg.height);
        ctx.imageSmoothingQuality = 'high'; ctx.drawImage(high, 0, 0, cfg.width, cfg.height);
        if (cfg.label) {
            ctx.font = `${Math.max(10, Math.round(28 * cfg.width / 750))}px sans-serif`;
            ctx.textAlign = 'right'; ctx.textBaseline = 'bottom';
            ctx.strokeStyle = '#000'; ctx.lineWidth = 2; ctx.fillStyle = '#fff';
            ctx.strokeText(cfg.label, cfg.width - 18, cfg.height - 18);
            ctx.fillText(cfg.label, cfg.width - 18, cfg.height - 18);
        }
        return out.toDataURL('image/png').split(',')[1];
    };
    if (cfg.label) document.getElementById('label').textContent = cfg.label;
    return { framing, projection: canvas.camera.getSnapshot().mode,
        viewDirection: Array.from(Vec3.normalize(Vec3(), Vec3.sub(Vec3(), canvas.camera.position, canvas.camera.target))), mapBoxOutline: cfg.mapBoxOutline ?? null, objects: canvas.reprCount.value, hasModel: !!structure, hasZones: !!zones,
        webgl: canvas.webgl?.isWebGL2 ? 2 : 1, representation: repr.ref };
})();
// Keep rejected promises visible to the automation runner and interactive users.
window.emdbReady.catch(error => { document.getElementById('error').textContent = error.stack; });
