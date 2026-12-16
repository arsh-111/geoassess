/** Licences the platform allows (open licences only, per user decision). */
export const licenceLabel = (id: string) =>
  (
    ({
      'CC0-1.0': 'CC0 (public domain)',
      'CC-BY-4.0': 'CC BY 4.0',
      'CC-BY-3.0': 'CC BY 3.0',
      'ODbL-1.0': 'ODbL 1.0',
    }) as Record<string, string>
  )[id] ?? id;
