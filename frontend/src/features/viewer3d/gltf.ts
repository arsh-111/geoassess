/**
 * Minimal binary glTF (GLB) writer for static triangle meshes in local ENU metres
 * (x = east, y = north, z = up). Loaded with `upAxis: Axis.Z, forwardAxis: Axis.X` so node
 * coordinates are the asset's local frame unchanged, which lets clipping planes and the
 * vertical-exaggeration scale be expressed in local coordinates. Pure TS (no Cesium import)
 * so the MSW mocks can serve generated library models too.
 */
export interface GltfMesh {
  name: string;
  positions: ArrayLike<number>;
  indices: ArrayLike<number>;
  /** sRGB colour components 0..1 and alpha. */
  color: [number, number, number, number];
  /** Optional precomputed per-vertex normals; computed (smooth) when absent. */
  normals?: ArrayLike<number>;
}

/** Smooth per-vertex normals: area-weighted face normals accumulated per vertex. */
export function computeNormals(positions: ArrayLike<number>, indices: ArrayLike<number>) {
  const n = new Float32Array(positions.length);
  for (let t = 0; t + 2 < indices.length; t += 3) {
    const a = indices[t]! * 3;
    const b = indices[t + 1]! * 3;
    const c = indices[t + 2]! * 3;
    const abx = positions[b]! - positions[a]!;
    const aby = positions[b + 1]! - positions[a + 1]!;
    const abz = positions[b + 2]! - positions[a + 2]!;
    const acx = positions[c]! - positions[a]!;
    const acy = positions[c + 1]! - positions[a + 1]!;
    const acz = positions[c + 2]! - positions[a + 2]!;
    const nx = aby * acz - abz * acy;
    const ny = abz * acx - abx * acz;
    const nz = abx * acy - aby * acx;
    for (const v of [a, b, c]) {
      n[v] = n[v]! + nx;
      n[v + 1] = n[v + 1]! + ny;
      n[v + 2] = n[v + 2]! + nz;
    }
  }
  for (let i = 0; i + 2 < n.length; i += 3) {
    const len = Math.hypot(n[i]!, n[i + 1]!, n[i + 2]!) || 1;
    n[i] = n[i]! / len;
    n[i + 1] = n[i + 1]! / len;
    n[i + 2] = n[i + 2]! / len;
    if (len === 1 && n[i] === 0 && n[i + 1] === 0 && n[i + 2] === 0) n[i + 2] = 1;
  }
  return n;
}

/** CSS hex colour (#rgb / #rrggbb) -> linear-ish 0..1 components for glTF baseColorFactor. */
export function hexToRgb(hex: string): [number, number, number] {
  let h = hex.trim().replace('#', '');
  if (h.length === 3) h = [...h].map((c) => c + c).join('');
  const v = Number.parseInt(h.slice(0, 6), 16);
  if (!Number.isFinite(v)) return [0.6, 0.6, 0.6];
  // glTF base colours are linear; convert from sRGB so the model matches the CSS colour.
  const lin = (c: number) => {
    const s = c / 255;
    return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  };
  return [lin((v >> 16) & 255), lin((v >> 8) & 255), lin(v & 255)];
}

const pad4 = (n: number) => (n + 3) & ~3;

export function buildGlb(meshes: GltfMesh[]): Uint8Array {
  const chunks: { data: ArrayBufferView; target: number }[] = [];
  const accessors: object[] = [];
  const bufferViews: object[] = [];
  const gltfMeshes: object[] = [];
  const materials: object[] = [];
  const nodes: object[] = [];
  let offset = 0;

  const addView = (data: ArrayBufferView, target: number) => {
    bufferViews.push({ buffer: 0, byteOffset: offset, byteLength: data.byteLength, target });
    chunks.push({ data, target });
    offset += pad4(data.byteLength);
    return bufferViews.length - 1;
  };

  meshes.forEach((m, i) => {
    if (m.indices.length < 3 || m.positions.length < 9) return;
    const pos = Float32Array.from(m.positions);
    const nor = m.normals ? Float32Array.from(m.normals) : computeNormals(pos, m.indices);
    const idx = Uint32Array.from(m.indices);
    const min = [Infinity, Infinity, Infinity];
    const max = [-Infinity, -Infinity, -Infinity];
    for (let k = 0; k < pos.length; k += 3) {
      for (let a = 0; a < 3; a += 1) {
        const v = pos[k + a]!;
        if (v < min[a]!) min[a] = v;
        if (v > max[a]!) max[a] = v;
      }
    }
    const count = pos.length / 3;
    const pv = addView(pos, 34962);
    accessors.push({ bufferView: pv, componentType: 5126, count, type: 'VEC3', min, max });
    const pa = accessors.length - 1;
    const nv = addView(nor, 34962);
    accessors.push({ bufferView: nv, componentType: 5126, count, type: 'VEC3' });
    const na = accessors.length - 1;
    const iv = addView(idx, 34963);
    accessors.push({ bufferView: iv, componentType: 5125, count: idx.length, type: 'SCALAR' });
    const ia = accessors.length - 1;
    const [r, g, b, a] = m.color;
    materials.push({
      name: m.name,
      pbrMetallicRoughness: {
        baseColorFactor: [r, g, b, a],
        metallicFactor: 0,
        roughnessFactor: 1,
      },
      alphaMode: a < 1 ? 'BLEND' : 'OPAQUE',
      doubleSided: true,
    });
    gltfMeshes.push({
      name: m.name,
      primitives: [
        {
          attributes: { POSITION: pa, NORMAL: na },
          indices: ia,
          material: materials.length - 1,
          mode: 4,
        },
      ],
    });
    nodes.push({ name: m.name || `mesh-${i}`, mesh: gltfMeshes.length - 1 });
  });

  const json = {
    asset: { version: '2.0', generator: 'sensorsense-frontend' },
    scene: 0,
    scenes: [{ nodes: nodes.map((_, i) => i) }],
    nodes,
    meshes: gltfMeshes,
    materials,
    accessors,
    bufferViews,
    buffers: [{ byteLength: offset }],
  };
  const jsonBytes = new TextEncoder().encode(JSON.stringify(json));
  const jsonLen = pad4(jsonBytes.length);
  const binLen = offset;
  const total = 12 + 8 + jsonLen + (binLen ? 8 + binLen : 0);
  const out = new Uint8Array(total);
  const dv = new DataView(out.buffer);
  dv.setUint32(0, 0x46546c67, true); // 'glTF'
  dv.setUint32(4, 2, true);
  dv.setUint32(8, total, true);
  dv.setUint32(12, jsonLen, true);
  dv.setUint32(16, 0x4e4f534a, true); // 'JSON'
  out.set(jsonBytes, 20);
  out.fill(0x20, 20 + jsonBytes.length, 20 + jsonLen);
  if (binLen) {
    let p = 20 + jsonLen;
    dv.setUint32(p, binLen, true);
    dv.setUint32(p + 4, 0x004e4942, true); // 'BIN\0'
    p += 8;
    let o = 0;
    for (const c of chunks) {
      out.set(new Uint8Array(c.data.buffer, c.data.byteOffset, c.data.byteLength), p + o);
      o += pad4(c.data.byteLength);
    }
  }
  return out;
}

/** Axis-aligned box mesh (for generated placeholder / mock library models). */
export function boxMesh(
  name: string,
  min: [number, number, number],
  max: [number, number, number],
  color: [number, number, number, number],
): GltfMesh {
  const [x0, y0, z0] = min;
  const [x1, y1, z1] = max;
  // 24 vertices (flat-shaded faces) so edges stay crisp.
  const faces: [number, number, number][][] = [
    [
      [x0, y0, z0],
      [x1, y0, z0],
      [x1, y0, z1],
      [x0, y0, z1],
    ], // south
    [
      [x1, y1, z0],
      [x0, y1, z0],
      [x0, y1, z1],
      [x1, y1, z1],
    ], // north
    [
      [x0, y1, z0],
      [x0, y0, z0],
      [x0, y0, z1],
      [x0, y1, z1],
    ], // west
    [
      [x1, y0, z0],
      [x1, y1, z0],
      [x1, y1, z1],
      [x1, y0, z1],
    ], // east
    [
      [x0, y0, z1],
      [x1, y0, z1],
      [x1, y1, z1],
      [x0, y1, z1],
    ], // top
    [
      [x0, y1, z0],
      [x1, y1, z0],
      [x1, y0, z0],
      [x0, y0, z0],
    ], // bottom
  ];
  const positions: number[] = [];
  const indices: number[] = [];
  faces.forEach((f, i) => {
    f.forEach((v) => positions.push(...v));
    const b = i * 4;
    indices.push(b, b + 1, b + 2, b, b + 2, b + 3);
  });
  return { name, positions, indices, color };
}
