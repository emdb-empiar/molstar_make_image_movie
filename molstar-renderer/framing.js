import { Mat4, Vec3 } from 'molstar/lib/mol-math/linear-algebra';
import { Grid } from 'molstar/lib/mol-model/volume/grid';
import { PluginStateObject } from 'molstar/lib/mol-plugin-state/objects';
import { getPluginBoundingSphere } from 'molstar/lib/mol-plugin-state/manager/focus-camera/focus-object';

function visibleObjects(plugin) {
    return Array.from(plugin.state.data.cells.values())
        .filter(cell => !cell.state.isHidden && PluginStateObject.isRepresentation3D(cell.obj))
        .flatMap(cell => cell.obj.data.repr.renderObjects)
        .filter(obj => obj.state.visible && obj.values.drawCount.ref.value > 0 && obj.values.alpha.ref.value > 0);
}

// Visit actual mesh vertices, including each model instance's Mol* transform.
// uVertexCount excludes spare capacity at the end of Mol*'s vertex buffers.
function visitVertices(objects, orientation, visit) {
    const instance = Mat4(), transform = Mat4(), point = Vec3();
    for (const obj of objects) {
        const v = obj.values;
        const positions = v.aPosition.ref.value;
        for (let i = 0; i < v.instanceCount.ref.value; i++) {
            Mat4.fromArray(instance, v.aTransform.ref.value, i * 16);
            Mat4.mul(transform, orientation, instance);
            for (let j = 0; j < v.uVertexCount.ref.value; j++) {
                Vec3.fromArray(point, positions, j * 3);
                Vec3.transformMat4(point, point, transform);
                visit(point);
            }
        }
    }
}

function orientationFor(turns) {
    const orientation = Mat4.identity(), rotation = Mat4();
    for (const [axis, degrees] of turns) {
        Mat4.fromRotation(rotation, degrees * Math.PI / 180, { x: Vec3.unitX, y: Vec3.unitY, z: Vec3.unitZ }[axis]);
        Mat4.mul(orientation, rotation, orientation);
    }
    return orientation;
}

function boxCorners(min, max, transform = Mat4.identity()) {
    const corners = [];
    for (const x of [min[0], max[0]]) for (const y of [min[1], max[1]]) for (const z of [min[2], max[2]]) {
        corners.push(Vec3.transformMat4(Vec3(), Vec3.create(x, y, z), transform));
    }
    return corners;
}

// Share the exact physical map corners between framing and the outline.
export function getMapBoxCorners(volume) {
    return boxCorners(Vec3.zero(), volume.grid.cells.space.dimensions,
                      Grid.getGridToCartesianTransform(volume.grid));
}

// Use one physical field of view for every image in an XYZ set. Deriving it
// from reference bounds, rather than each projection, prevents apparent zoom.
function fitImageReference(plugin, cfg, volume, objects, sceneSphere) {
    const canvas = plugin.canvas3d, camera = canvas.camera;
    const padding = cfg.framePadding ?? 0.05;
    let corners;
    if (cfg.kind === 'image' && cfg.imageScale === 'box') {
        // Grid's transform includes MRC axis order, origin, sampling and cell angles.
        corners = getMapBoxCorners(volume);
    } else if (cfg.framing !== 'sphere' && objects.length && objects.every(obj => obj.type === 'mesh' && obj.values.aPosition)) {
        const min = Vec3.create(Infinity, Infinity, Infinity), max = Vec3.create(-Infinity, -Infinity, -Infinity);
        visitVertices(objects, Mat4.identity(), point => {
            Vec3.min(min, min, point); Vec3.max(max, max, point);
        });
        corners = boxCorners(min, max);
    } else {
        const delta = Vec3.create(sceneSphere.radius, sceneSphere.radius, sceneSphere.radius);
        corners = boxCorners(Vec3.sub(Vec3(), sceneSphere.center, delta), Vec3.add(Vec3(), sceneSphere.center, delta));
    }
    const center = Vec3.zero();
    for (const point of corners) Vec3.add(center, center, point);
    Vec3.scale(center, center, 1 / corners.length);
    const aspect = cfg.width / cfg.height;
    const labelHeight = cfg.label ? Math.max(10, Math.round(28 * cfg.width / 750)) + 24 : 0;
    const usableX = 1 - 2 * padding, usableY = usableX - labelHeight / cfg.height;
    if (usableY <= 0) throw new Error('Frame padding and label leave no space for the map; increase height or reduce --frame-padding.');
    if (cfg.projection === 'perspective') {
        // Fit the reference corners in each requested image orientation.
        // Movies use a rotation-safe sphere. XYZ views share one distance and
        // a fixed 45-degree field of view, with no per-view zoom.
        let radius = 0;
        for (const point of corners) radius = Math.max(radius, Vec3.distance(point, center));
        const fov = Math.PI / 4, tangent = Math.tan(fov / 2);
        const effectiveAngle = Math.atan(tangent * Math.min(usableY, aspect * usableX));
        const snapshot = camera.getSnapshot();
        const baseClip = Math.max(radius, sceneSphere.radius + Vec3.distance(center, sceneSphere.center));
        const labelFraction = labelHeight / cfg.height;
        let fitDistance = cfg.kind === 'movie' ? radius / Math.sin(effectiveAngle) : 0;
        if (cfg.kind === 'image') {
            for (const turns of cfg.imageScaleTurns ?? [cfg.turns]) {
                const orientation = orientationFor(turns);
                for (const point of corners) {
                    const p = Vec3.transformMat4(Vec3(), Vec3.sub(Vec3(), point, center), orientation);
                    // +Z is toward the camera. Include depth in each frustum
                    // inequality, and reserve the bottom label strip exactly.
                    fitDistance = Math.max(fitDistance,
                        p[2] + Math.abs(p[0]) / (tangent * aspect * usableX),
                        (p[1] / tangent + usableX * p[2]) / usableY,
                        (-p[1] / tangent + (usableX - 2 * labelFraction) * p[2]) / usableY);
                }
            }
        }
        const distance = Math.max(fitDistance,
            (baseClip + snapshot.minNear + 1) / (1 - tangent * labelFraction));
        const viewHalfHeight = distance * tangent;
        const shift = Vec3.create(0, -viewHalfHeight * labelFraction, 0);
        Vec3.transformMat4(shift, shift, Mat4.invert(Mat4(), orientationFor(cfg.turns)));
        // Keep the native focus direction/up used by orthographic framing.
        // Hard-coding -Z here reverses every XYZ view before the turns apply.
        const offset = Vec3.sub(Vec3(), snapshot.position, snapshot.target);
        Vec3.setMagnitude(offset, offset, distance);
        Vec3.add(snapshot.target, center, shift);
        Vec3.add(snapshot.position, snapshot.target, offset);
        snapshot.fov = fov;
        snapshot.radius = snapshot.radiusMax = baseClip + Vec3.magnitude(shift);
        camera.setState(snapshot, 0);
        canvas.tick(performance.now(), { isSynchronous: true });
        return { mode: cfg.kind === 'image' ? (cfg.imageScale ?? 'molecule') : 'sphere',
            projection: 'perspective', sharedScale: !!cfg.imageScaleTurns,
            referenceCenter: center, padding, distance, fieldOfViewDegrees: 45,
            pixelsPerAngstromAtTarget: cfg.height / (2 * viewHalfHeight) };
    }
    const current = orientationFor(cfg.turns);
    let viewHalfHeight = 0.01;
    for (const turns of cfg.imageScaleTurns ?? [cfg.turns]) {
        const orientation = orientationFor(turns);
        for (const point of corners) {
            const p = Vec3.transformMat4(Vec3(), Vec3.sub(Vec3(), point, center), orientation);
            viewHalfHeight = Math.max(viewHalfHeight, Math.abs(p[0]) / (aspect * usableX), Math.abs(p[1]) / usableY);
        }
    }
    const labelShift = Vec3.create(0, -viewHalfHeight * labelHeight / cfg.height, 0);
    Vec3.transformMat4(labelShift, labelShift, Mat4.invert(Mat4(), current));
    const target = Vec3.add(Vec3(), center, labelShift);
    const snapshot = camera.getFocus(target, viewHalfHeight * Math.min(aspect, 1));
    let clipRadius = sceneSphere.radius + Vec3.distance(target, sceneSphere.center);
    for (const point of corners) clipRadius = Math.max(clipRadius, Vec3.distance(target, point));
    const offset = Vec3.sub(Vec3(), snapshot.position, target);
    const distance = Math.max(Vec3.magnitude(offset), clipRadius + snapshot.minNear + 1);
    Vec3.setMagnitude(offset, offset, distance);
    Vec3.add(snapshot.position, target, offset);
    snapshot.fov = 2 * Math.atan(viewHalfHeight / distance);
    snapshot.radius = snapshot.radiusMax = clipRadius;
    camera.setState(snapshot, 0);
    canvas.tick(performance.now(), { isSynchronous: true });
    return { mode: cfg.imageScale ?? 'molecule', sharedScale: !!cfg.imageScaleTurns,
        padding, referenceCenter: center, viewHalfHeight,
        pixelsPerAngstrom: cfg.height / (2 * viewHalfHeight) };
}

/** Fit the actual map surface and cartoons, retaining Mol* camera/clipping APIs.
 * The movie envelope is analytic over a complete screen-Y rotation, not sampled.
 * Orthographic scale is fixed for the entire movie (no zoom pumping).
 */
export function fitScene(plugin, cfg, volume) {
    const canvas = plugin.canvas3d, camera = canvas.camera;
    const padding = cfg.framePadding ?? 0.05;
    const sceneSphere = getPluginBoundingSphere(plugin);
    if (!(sceneSphere.radius > 0)) throw new Error('There is no visible geometry to frame.');
    // Mol* merges visible representation bounds and gives a safe initial focus.
    plugin.managers.camera.focusObject({ durationMs: 0, direction: Vec3.create(0, 0, -1), up: Vec3.unitY });
    canvas.tick(performance.now(), { isSynchronous: true });
    const objects = visibleObjects(plugin);
    if (cfg.projection === 'perspective' || (cfg.kind === 'image' && (cfg.imageScale === 'box' || cfg.imageScaleTurns))) {
        return fitImageReference(plugin, cfg, volume, objects, sceneSphere);
    }
    // A fully transparent map can leave no visible meshes; retain its bounds
    // for a valid camera even when the requested output is entirely blank.
    const sphereOnly = cfg.framing === 'sphere' || objects.length === 0 || objects.some(obj => obj.type !== 'mesh' || !obj.values.aPosition);
    if (sphereOnly) {
        const snapshot = camera.getFocus(sceneSphere.center, sceneSphere.radius / (1 - 2 * padding));
        camera.setState(snapshot, 0);
        canvas.tick(performance.now(), { isSynchronous: true });
        return { mode: 'sphere', padding, center: snapshot.target, radius: snapshot.radius };
    }
    const orientation = Mat4.identity(), rotation = Mat4();
    for (const [axis, degrees] of cfg.turns) {
        Mat4.fromRotation(rotation, degrees * Math.PI / 180, { x: Vec3.unitX, y: Vec3.unitY, z: Vec3.unitZ }[axis]);
        Mat4.mul(orientation, rotation, orientation);
    }
    const min = Vec3.create(Infinity, Infinity, Infinity), max = Vec3.create(-Infinity, -Infinity, -Infinity);
    visitVertices(objects, orientation, point => {
        Vec3.min(min, min, point); Vec3.max(max, max, point);
    });
    if (!Number.isFinite(min[0])) throw new Error('There are no mesh vertices to frame.');
    const center = Vec3.scale(Vec3(), Vec3.add(Vec3(), min, max), 0.5);
    let halfWidth = (max[0] - min[0]) / 2, halfDepth = (max[2] - min[2]) / 2;
    const halfHeight = (max[1] - min[1]) / 2;
    if (cfg.kind === 'movie') {
        let radius = 0;
        visitVertices(objects, orientation, point => {
            radius = Math.max(radius, Math.hypot(point[0] - center[0], point[2] - center[2]));
        });
        halfWidth = halfDepth = radius;
    }
    const aspect = cfg.width / cfg.height;
    // Reserve a bottom strip for the fixed label, in final-output pixels.
    const labelHeight = cfg.label ? Math.max(10, Math.round(28 * cfg.width / 750)) + 24 : 0;
    const usableX = 1 - 2 * padding;
    const usableY = 1 - 2 * padding - labelHeight / cfg.height;
    if (usableY <= 0) throw new Error('Frame padding and label leave no space for the map; increase height or reduce --frame-padding.');
    const viewHalfHeight = Math.max(halfHeight / usableY, halfWidth / (aspect * usableX), 0.01);
    // Shift the camera target down to center the object above the label strip.
    const target = Vec3.clone(center);
    target[1] -= viewHalfHeight * labelHeight / cfg.height;
    Vec3.transformMat4(target, target, Mat4.invert(Mat4(), orientation));
    // getFocus handles the viewport aspect ratio. Keep clipping independent of
    // the tighter XY fit so long objects pointing at the camera remain complete.
    const fitRadius = viewHalfHeight * Math.min(aspect, 1);
    const snapshot = camera.getFocus(target, fitRadius);
    const clipRadius = sceneSphere.radius + Vec3.distance(target, sceneSphere.center);
    const offset = Vec3.sub(Vec3(), snapshot.position, target);
    const distance = Math.max(Vec3.magnitude(offset), clipRadius + snapshot.minNear + 1);
    Vec3.setMagnitude(offset, offset, distance);
    Vec3.add(snapshot.position, target, offset);
    snapshot.fov = 2 * Math.atan(viewHalfHeight / distance);
    snapshot.radius = snapshot.radiusMax = clipRadius;
    camera.setState(snapshot, 0);
    canvas.tick(performance.now(), { isSynchronous: true });
    return { mode: 'auto', padding, center: target, rotationSafe: cfg.kind === 'movie',
        occupancy: { width: halfWidth / (viewHalfHeight * aspect), height: halfHeight / viewHalfHeight },
        halfDepth };
}
