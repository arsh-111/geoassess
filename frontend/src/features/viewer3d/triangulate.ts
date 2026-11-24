/**
 * Ear-clipping triangulation of a simple polygon (no holes), e.g. a water outline in local
 * (east, north) metres. Cesium's PolygonPipeline is not part of its public API, so we keep
 * this tiny pure implementation. Returns triangle indices into `pts`, counter-clockwise.
 */
export function triangulate(pts: readonly (readonly [number, number])[]): number[] {
  const n = pts.length;
  if (n < 3) return [];
  let area = 0;
  for (let i = 0; i < n; i += 1) {
    const [x0, y0] = pts[i]!;
    const [x1, y1] = pts[(i + 1) % n]!;
    area += x0 * y1 - x1 * y0;
  }
  const idx = Array.from({ length: n }, (_, i) => i);
  if (area < 0) idx.reverse();

  const cross = (a: number, b: number, c: number) => {
    const [ax, ay] = pts[a]!;
    const [bx, by] = pts[b]!;
    const [cx, cy] = pts[c]!;
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax);
  };
  const inside = (p: number, a: number, b: number, c: number) =>
    cross(a, b, p) >= 0 && cross(b, c, p) >= 0 && cross(c, a, p) >= 0;

  const out: number[] = [];
  let guard = n * n;
  while (idx.length > 3 && guard-- > 0) {
    let clipped = false;
    for (let i = 0; i < idx.length; i += 1) {
      const a = idx[(i + idx.length - 1) % idx.length]!;
      const b = idx[i]!;
      const c = idx[(i + 1) % idx.length]!;
      if (cross(a, b, c) <= 0) continue; // reflex or degenerate
      if (idx.some((p) => p !== a && p !== b && p !== c && inside(p, a, b, c))) continue;
      out.push(a, b, c);
      idx.splice(i, 1);
      clipped = true;
      break;
    }
    if (!clipped) break; // not simple: give up gracefully
  }
  if (idx.length === 3) out.push(idx[0]!, idx[1]!, idx[2]!);
  return out;
}
