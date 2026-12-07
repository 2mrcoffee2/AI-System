import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
const source = await readFile(new URL('../../agentos/panel/static/scene-camera.js', import.meta.url), 'utf8');
const {fitDistance, verticalPan, zoomDistance} = await import('data:text/javascript,' + encodeURIComponent(source));
for (const radius of [Math.hypot(1.4, .6, 1.8) / 2, .025]) {
  for (const aspect of [.5, 1, 2]) {
    const distance = fitDistance(radius, aspect, 40);
    const half = Math.atan(Math.tan(Math.PI / 9) * Math.min(aspect, 1));
    assert.ok(Math.asin(radius / distance) < half);
    assert.ok(verticalPan(60, distance, 40, 300) > 0);
    assert.ok(verticalPan(-60, distance, 40, 300) < 0);
    assert.ok(zoomDistance(1e8, radius, distance, 1) <= Math.max(radius * 50, distance));
    assert.equal(zoomDistance(0, radius, distance, -1), radius * .2);
  }
}
