import { boxMesh, buildGlb, hexToRgb, type GltfMesh } from './gltf';

/** Show models within this distance (m); beyond it the status points carry the instrument. */
export const INSTRUMENT_MODEL_RANGE = 450;

type Part = ['cyl' | 'box', number, number, number, number, string]; // kind, r|w, d, z0, z1, colour

const PIEZO: Part[] = [
  ['cyl', 0.09, 0, 0, 0.75, '#9aa3a8'],
  ['cyl', 0.12, 0, 0.75, 0.85, '#e8c547'],
];
const SHAPES: Record<string, Part[]> = {
  piezometer: PIEZO,
  vw_piezometer: PIEZO,
  standpipe: PIEZO,
  inclinometer: [
    ['cyl', 0.07, 0, 0, 1.0, '#cfd6da'],
    ['box', 0.36, 0.36, 0.2, 0.75, '#3f7f4f'],
  ],
  inclinometer_profile: [
    ['cyl', 0.07, 0, 0, 1.0, '#cfd6da'],
    ['box', 0.36, 0.36, 0.2, 0.75, '#3f7f4f'],
  ],
  gnss: [
    ['cyl', 0.035, 0, 0, 1.9, '#b8bec2'],
    ['cyl', 0.19, 0, 1.9, 2.0, '#f2f2f0'],
  ],
  rain_gauge: [
    ['cyl', 0.03, 0, 0, 1.0, '#b8bec2'],
    ['cyl', 0.13, 0, 1.0, 1.45, '#d9dcdc'],
  ],
  prism: [
    ['cyl', 0.03, 0, 0, 1.4, '#b8bec2'],
    ['cyl', 0.08, 0, 1.4, 1.52, '#e67e22'],
  ],
  settlement_point: [['cyl', 0.06, 0, 0, 0.35, '#c0392b']],
  seepage_weir: [['box', 0.5, 0.35, 0, 0.6, '#d9d4c5']],
};
const DEFAULT: Part[] = [['box', 0.42, 0.3, 0, 0.55, '#7f8c95']];

function cylinder(name: string, r: number, z0: number, z1: number, color: string): GltfMesh {
  const seg = 14;
  const positions: number[] = [];
  const indices: number[] = [];
  for (let i = 0; i <= seg; i++) {
    const a = (i / seg) * Math.PI * 2;
    positions.push(r * Math.cos(a), r * Math.sin(a), z0, r * Math.cos(a), r * Math.sin(a), z1);
  }
  for (let i = 0; i < seg; i++) {
    const b = i * 2;
    indices.push(b, b + 2, b + 3, b, b + 3, b + 1);
  }
  const c = positions.length / 3;
  positions.push(0, 0, z1);
  for (let i = 0; i < seg; i++) indices.push(c, i * 2 + 1, i * 2 + 3);
  return { name, positions, indices, color: [...hexToRgb(color), 1] };
}

export function instrumentGlb(kind: string): Uint8Array {
  const parts = SHAPES[kind] ?? DEFAULT;
  return buildGlb(
    parts.map(([t, a, b, z0, z1, col], i) =>
      t === 'cyl'
        ? cylinder(`${kind}_${i}`, a, z0, z1, col)
        : boxMesh(`${kind}_${i}`, [-a / 2, -b / 2, z0], [a / 2, b / 2, z1], [...hexToRgb(col), 1]),
    ),
  );
}
