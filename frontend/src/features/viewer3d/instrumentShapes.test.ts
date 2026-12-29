import { describe, expect, it } from 'vitest';
import { instrumentGlb } from './instrumentShapes';

describe('instrument models', () => {
  it('builds a valid GLB per kind, with a fallback for unknown kinds', () => {
    for (const kind of ['piezometer', 'gnss', 'inclinometer', 'not_a_kind']) {
      const glb = instrumentGlb(kind);
      expect(new TextDecoder().decode(glb.slice(0, 4))).toBe('glTF');
      expect(glb.byteLength).toBeGreaterThan(200);
    }
  });
});
