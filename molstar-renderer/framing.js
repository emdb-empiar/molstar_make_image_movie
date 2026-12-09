import { Mat4, Vec3 } from 'molstar/lib/mol-math/linear-algebra';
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

/** Fit the actual map surface and cartoons, retaining Mol* camera/clipping APIs.
 * The movie envelope is analytic over a complete screen-Y rotation, not sampled.
 * Orthographic scale is fixed for the entire movie (no zoom pumping).
 */
export function fitScene(plugin, cfg) {
    const canvas = plugin.canvas3d, camera = canvas.camera;
    const padding = cfg.framePadding ?? 0.05;
    const sceneSphere = getPluginBoundingSphere(plugin);
    if (!(sceneSphere.radius > 0)) throw new Error('There is no visible geometry to frame.');
    // Mol* merges visible representation bounds and gives a safe initial focus.
    plugin.managers.camera.focusObject({ durationMs: 0, direction: Vec3.create(0, 0, -1), up: Vec3.unitY });
    canvas.tick(performance.now(), { isSynchronous: true });
    const objects = visibleObjects(plugin);
    const sphereOnly = cfg.framing === 'sphere' || objects.some(obj => obj.type !== 'mesh' || !obj.values.aPosition);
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
