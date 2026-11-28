import { describe, expect, it } from 'vitest';
import { buildGlb, boxMesh, computeNormals, hexToRgb } from './gltf';
import { insideSection, planeFor, projectAxes } from './inspection';
import {
  PITCH_LIMIT,
  angleDelta,
  clampRange,
  lerpOrbit,
  orbitFromOffset,
  orbitOffset,
  panTarget,
  presetAngles,
} from './orbitMath';

const close = (a: number, b: number, eps = 1e-6) => expect(Math.abs(a - b)).toBeLessThan(eps);

describe('orbit math', () => {
  it('offset and inverse round-trip (incl. looking up from below)', () => {
    for (const o of [
      { heading: 0.3, pitch: -0.5, range: 120 },
      { heading: 4.0, pitch: 0.7, range: 40 },
    ]) {
      const back = orbitFromOffset(orbitOffset(o));
      close(back.heading, o.heading);
      close(back.pitch, o.pitch);
      close(back.range, o.range);
    }
    // heading 0, pitch 0: camera south of the target looking north
    const v = orbitOffset({ heading: 0, pitch: 0, range: 10 });
    close(v[0], 0);
    close(v[1], -10);
  });

  it('presets', () => {
    expect(presetAngles('top')?.pitch).toBeCloseTo(-PITCH_LIMIT);
    expect(presetAngles('bottom')?.pitch).toBeGreaterThan(0);
    expect(presetAngles('right')?.heading).toBeCloseTo((270 * Math.PI) / 180);
    expect(presetAngles('reset')).toBeNull();
  });

  it('pans in the E-N plane with grab semantics and clamps range', () => {
    const o = { target: [0, 0, 5] as [number, number, number], heading: 0, pitch: -1, range: 100 };
    const p = panTarget(o, 10, 0, 1); // drag right -> target moves west
    close(p.target[0], -10);
    close(p.target[2], 5);
    const q = panTarget(o, 0, 10, 1); // drag down -> target moves north (forward)
    close(q.target[1], 10);
    expect(clampRange(1)).toBe(5);
    expect(clampRange(1e6)).toBe(5000);
  });

  it('interpolates headings along the shortest arc', () => {
    close(angleDelta(6.0, 0.2), 0.2 + 2 * Math.PI - 6.0);
    const a = { target: [0, 0, 0] as [number, number, number], heading: 6.0, pitch: 0, range: 10 };
    const b = { ...a, heading: 0.2, range: 1000 };
    expect(lerpOrbit(a, b, 1).heading).toBeCloseTo(0.2);
    expect(lerpOrbit(a, b, 0.5).range).toBeCloseTo(100);
  });
});

describe('section planes', () => {
  it('keeps the expected side (Cesium keeps n.p + d >= 0)', () => {
    const keep = (
      axis: 'e' | 'n' | 'u',
      s: { on: boolean; value: number; flip: boolean },
      x: number,
    ) => {
      const p = planeFor(axis, s);
      const v = { e: [x, 0, 0], n: [0, x, 0], u: [0, 0, x] }[axis];
      return p.normal.x * v[0]! + p.normal.y * v[1]! + p.normal.z * v[2]! + p.distance >= 0;
    };
    expect(keep('e', { on: true, value: 10, flip: false }, 5)).toBe(true);
    expect(keep('e', { on: true, value: 10, flip: false }, 15)).toBe(false);
    expect(keep('u', { on: true, value: -3, flip: true }, 0)).toBe(true);
    expect(keep('u', { on: true, value: -3, flip: true }, -5)).toBe(false);
    expect(keep('n', { on: false, value: 0, flip: false }, 1e5)).toBe(true);
    const section = {
      e: { on: true, value: 0, flip: false },
      n: { on: false, value: 0, flip: false },
      u: { on: true, value: 10, flip: true },
    };
    expect(insideSection(section, { east: -1, north: 99, up: 12 })).toBe(true);
    expect(insideSection(section, { east: 1, north: 0, up: 12 })).toBe(false);
  });

  it('projects axes for the view cube', () => {
    const top = projectAxes({ heading: 0, pitch: -Math.PI / 2 });
    close(top.e.x, 1); // east to the right
    close(top.n.y, -1); // north up on screen
    const front = projectAxes({ heading: 0, pitch: 0 });
    close(front.u.y, -1); // up is up
  });
});

describe('glTF writer', () => {
  it('writes a valid GLB header and JSON chunk', () => {
    const glb = buildGlb([boxMesh('b', [0, 0, 0], [1, 2, 3], [1, 0, 0, 1])]);
    const dv = new DataView(glb.buffer);
    expect(dv.getUint32(0, true)).toBe(0x46546c67);
    expect(dv.getUint32(8, true)).toBe(glb.byteLength);
    const jsonLen = dv.getUint32(12, true);
    const json = JSON.parse(new TextDecoder().decode(glb.slice(20, 20 + jsonLen))) as {
      accessors: { min?: number[]; max?: number[]; count: number }[];
      materials: { alphaMode: string }[];
    };
    expect(json.accessors[0]).toMatchObject({ min: [0, 0, 0], max: [1, 2, 3], count: 24 });
    expect(json.materials[0]!.alphaMode).toBe('OPAQUE');
    expect(glb.byteLength % 4).toBe(0);
  });

  it('computes unit normals and converts sRGB', () => {
    const n = computeNormals([0, 0, 0, 1, 0, 0, 0, 1, 0], [0, 1, 2]);
    expect(Array.from(n.slice(0, 3))).toEqual([0, 0, 1]);
    expect(hexToRgb('#ffffff')).toEqual([1, 1, 1]);
    close(hexToRgb('#808080')[0], 0.2158605, 1e-6);
  });
});
