export interface PlaceValues {
  east: string;
  north: string;
  up: string;
  heading: string;
  scale: string;
}

/** Validate the placement form; returns field errors (empty = valid). */
export function validatePlacement(v: PlaceValues): Partial<Record<keyof PlaceValues, string>> {
  const errors: Partial<Record<keyof PlaceValues, string>> = {};
  for (const k of ['east', 'north', 'up', 'heading', 'scale'] as const) {
    if (v[k].trim() === '') errors[k] = 'Required';
    else if (!Number.isFinite(Number(v[k]))) errors[k] = 'Must be a number';
  }
  if (!errors.scale && !(Number(v.scale) > 0)) errors.scale = 'Must be greater than 0';
  if (!errors.heading && (Number(v.heading) < -360 || Number(v.heading) > 360))
    errors.heading = 'Between -360 and 360';
  return errors;
}
