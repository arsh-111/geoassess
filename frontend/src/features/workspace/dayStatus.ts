export function dayStatusLabel(z: number | null) {
  if (z === null || !Number.isFinite(z)) return 'no residual on this day';
  return `residual ${z >= 0 ? '+' : ''}${z.toFixed(1)} σ on this day`;
}
