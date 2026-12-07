// Радиус ограничивает проекцию всех углов Box3 при любом ракурсе.
export function fitDistance(radius, aspect, fov) {
  const halfHeight = fov * Math.PI / 360;
  const halfWidth = Math.atan(Math.tan(halfHeight) * aspect);
  return 1.15 * radius / Math.sin(Math.min(halfHeight, halfWidth));
}

export function pixelScale(distance, fov, height) {
  return 2 * distance * Math.tan(fov * Math.PI / 360) / Math.max(1, height);
}

export function verticalPan(deltaY, distance, fov, height) {
  return deltaY * pixelScale(distance, fov, height);
}

export function zoomDistance(distance, radius, fitted, delta) {
  return Math.min(Math.max(radius * 50, fitted), Math.max(radius * .2,
    distance * (delta > 0 ? 1.1 : .9)));
}
