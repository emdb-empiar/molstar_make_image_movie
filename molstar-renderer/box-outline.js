import { Shape } from 'molstar/lib/mol-model/shape';
import { ShapeRepresentation } from 'molstar/lib/mol-repr/shape/representation';
import { Lines } from 'molstar/lib/mol-geo/geometry/lines/lines';
import { LinesBuilder } from 'molstar/lib/mol-geo/geometry/lines/lines-builder';
import { RuntimeContext } from 'molstar/lib/mol-task';
import { Vec3 } from 'molstar/lib/mol-math/linear-algebra';
import { Color } from 'molstar/lib/mol-util/color';
import { getMapBoxCorners } from './framing';

/** Draw all twelve physical map-box edges without changing the image scale. */
export async function addMapBoxOutline(plugin, volume, colour) {
    const corners = getMapBoxCorners(volume);
    const builder = LinesBuilder.create(12, 12);
    // Corner indices are XYZ bits. Flipping one bit selects an adjacent corner.
    for (let i = 0; i < 8; i++) {
        for (const bit of [1, 2, 4]) {
            if (!(i & bit)) builder.addVec(corners[i], corners[i | bit], 0);
        }
    }
    const lines = builder.getLines();
    const color = Color(colour === 'dark-grey' ? 0x555555 : 0xe6d9be);
    const shape = Shape.create('Map box', {}, lines, () => color, () => 1, () => 'Map box');
    const repr = ShapeRepresentation(() => shape, Lines.Utils,
        { modifyState: state => ({ ...state, pickable: false }) });
    await repr.createOrUpdate({ lineSizeAttenuation: false, sizeFactor: 1.25, alpha: 1, emissive: 0 }, {})
        .runInContext(RuntimeContext.Synchronous);

    // The box may exceed the molecule bounds. Widen depth clipping and move the
    // camera back while preserving its orthographic physical field of view.
    const canvas = plugin.canvas3d;
    const snapshot = canvas.camera.getSnapshot();
    let radius = snapshot.radius;
    for (const point of corners) radius = Math.max(radius, Vec3.distance(point, snapshot.target));
    if (snapshot.mode === 'orthographic') {
        const offset = Vec3.sub(Vec3(), snapshot.position, snapshot.target);
        const oldDistance = Vec3.magnitude(offset);
        const viewHalfHeight = oldDistance * Math.tan(snapshot.fov / 2);
        const distance = Math.max(oldDistance, radius + snapshot.minNear + 1);
        Vec3.setMagnitude(offset, offset, distance);
        Vec3.add(snapshot.position, snapshot.target, offset);
        snapshot.fov = 2 * Math.atan(viewHalfHeight / distance);
    }
    // In perspective mode preserve the selected field of view and distance.
    // Box edges outside a molecule-focused view are intentionally cropped.
    snapshot.radius = snapshot.radiusMax = radius;
    canvas.camera.setState(snapshot, 0);
    canvas.add(repr);
    canvas.commit(true);
    canvas.tick(performance.now(), { isSynchronous: true });
    return repr;
}
