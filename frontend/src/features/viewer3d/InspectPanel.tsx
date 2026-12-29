import type { InsarLayer, ZoneState } from '../../api/types';
import { InsarSection } from '../insar/InsarSection';
import { criticalityText, zoneText, zoneTone } from '../twin/zones';
import { useWorkspace, type SectionAxis } from '../workspace/workspaceStore';

const AXIS_LABEL: Record<SectionAxis, { name: string; keep: [string, string] }> = {
  e: { name: 'East–west (x)', keep: ['keep west part', 'keep east part'] },
  n: { name: 'North–south (y)', keep: ['keep south part', 'keep north part'] },
  u: { name: 'Vertical (z)', keep: ['keep below', 'keep above'] },
};

/**
 * Inspection controls overlay: navigation mode, axis section planes (E/N/U with flip),
 * underground see-through, ground surface and vertical exaggeration. The panel re-renders
 * on slider drags (it is small); the 3D layers apply changes imperatively, one per frame.
 */
export function InspectPanel({
  extent,
  zones,
  assetId,
  insar,
}: {
  extent: Record<SectionAxis, [number, number]>;
  /** v0.7 zone states; undefined while loading or when the asset has none. */
  zones?: ZoneState[];
  /** v0.8 InSAR layer (empty when none was imported). */
  assetId: string;
  insar?: InsarLayer;
}) {
  const showZones = useWorkspace((s) => s.showZones);
  const navMode = useWorkspace((s) => s.navMode);
  const section = useWorkspace((s) => s.section);
  const underground = useWorkspace((s) => s.underground);
  const showGlobe = useWorkspace((s) => s.showGlobe);
  const k = useWorkspace((s) => s.exaggeration);
  const st = useWorkspace.getState();
  const anyOn = section.e.on || section.n.on || section.u.on;

  return (
    <details className="inspect-panel">
      <summary title="Section planes, navigation mode, see-through ground and vertical exaggeration">
        View tools
        {anyOn || underground || k !== 1 ? (
          <span className="inspect-active" aria-label="active">
            ●
          </span>
        ) : null}
      </summary>
      <div className="inspect-body">
        <fieldset>
          <legend>Navigation</legend>
          <div className="seg" role="group" aria-label="Navigation mode">
            <button
              type="button"
              className="btn"
              aria-pressed={navMode === 'orbit'}
              onClick={() => st.setNavMode('orbit')}
            >
              Orbit asset
            </button>
            <button
              type="button"
              className="btn"
              aria-pressed={navMode === 'free'}
              onClick={() => st.setNavMode('free')}
            >
              Free (globe)
            </button>
          </div>
          {navMode === 'orbit' && (
            <p className="inspect-help">
              Drag: orbit · right/Ctrl-drag: tilt · wheel: zoom · middle/Shift-drag: pan ·
              double-click an instrument to orbit around it
            </p>
          )}
        </fieldset>

        <fieldset>
          <legend>Section planes</legend>
          {(['e', 'n', 'u'] as const).map((a) => {
            const s = section[a];
            const [lo, hi] = extent[a];
            const id = `sec-${a}`;
            return (
              <div key={a} className="section-row">
                <label className="inline-field">
                  <input
                    type="checkbox"
                    checked={s.on}
                    onChange={(e) =>
                      st.setSection(a, {
                        on: e.target.checked,
                        // First use: start in the middle of the asset.
                        value: s.on || s.value !== 0 ? s.value : Math.round((lo + hi) / 2),
                      })
                    }
                  />
                  {AXIS_LABEL[a].name}
                </label>
                <input
                  id={id}
                  type="range"
                  min={lo}
                  max={hi}
                  step={0.5}
                  value={Math.min(hi, Math.max(lo, s.value))}
                  disabled={!s.on}
                  aria-label={`${AXIS_LABEL[a].name} section position (m)`}
                  aria-valuetext={`${s.value} m`}
                  onChange={(e) => st.setSection(a, { value: Number(e.target.value) })}
                />
                <span className="mono section-value">{s.value.toFixed(1)} m</span>
                <button
                  type="button"
                  className="btn btn-ghost section-flip"
                  disabled={!s.on}
                  aria-pressed={s.flip}
                  title="Flip which side is kept"
                  onClick={() => st.setSection(a, { flip: !s.flip })}
                >
                  ⇄ {AXIS_LABEL[a].keep[s.flip ? 1 : 0]}
                </button>
              </div>
            );
          })}
          {anyOn && (
            <button type="button" className="btn btn-ghost" onClick={() => st.clearSections()}>
              Remove all sections
            </button>
          )}
        </fieldset>

        <fieldset>
          <legend>Zones</legend>
          <label className="inline-field">
            <input
              type="checkbox"
              checked={showZones}
              onChange={(e) => st.setShowZones(e.target.checked)}
            />
            Show zone states in 3D
          </label>
          {showZones && zones && (
            <ul className="zone-list" aria-label="Zones">
              {zones.map((z) => (
                <li key={z.zone}>
                  <button
                    type="button"
                    className={`btn btn-ghost zone-${zoneTone(z)}`}
                    onClick={() => z.sensor_codes[0] && st.flyTo(z.sensor_codes[0])}
                    title={`Fly to ${z.zone} (${z.sensor_codes.join(', ')})`}
                  >
                    <span>{zoneText(z)}</span>
                    {z.max_abs_z !== null && z.max_abs_z !== undefined && (
                      <span className="mono muted">{z.max_abs_z.toFixed(1)} σ</span>
                    )}
                    {z.criticality != null && (
                      <span className="mono" title={criticalityText(z) ?? undefined}>
                        {Math.round(z.criticality)} {z.criticality_band}
                      </span>
                    )}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </fieldset>
        <InsarSection assetId={assetId} layer={insar} />
        <SceneSection />
        <fieldset>
          <legend>Ground</legend>
          <label className="inline-field">
            <input
              type="checkbox"
              checked={underground}
              onChange={(e) => st.setUnderground(e.target.checked)}
            />
            Underground view (see-through ground)
          </label>
          <label className="inline-field">
            <input
              type="checkbox"
              checked={showGlobe}
              onChange={(e) => st.setShowGlobe(e.target.checked)}
            />
            Show globe surface
          </label>
        </fieldset>

        <fieldset>
          <legend>Vertical exaggeration</legend>
          <div className="section-row">
            <input
              type="range"
              min={1}
              max={10}
              step={0.5}
              value={k}
              aria-label="Vertical exaggeration factor"
              aria-valuetext={`${k} times`}
              onChange={(e) => st.setExaggeration(Number(e.target.value))}
            />
            <span className="mono section-value">{k.toFixed(1)}×</span>
            {k !== 1 && (
              <button type="button" className="btn btn-ghost" onClick={() => st.setExaggeration(1)}>
                1×
              </button>
            )}
          </div>
        </fieldset>
      </div>
    </details>
  );
}

/** Realistic scene toggles; shown only when the asset has a built scene. */
function SceneSection() {
  const sceneShown = useWorkspace((s) => s.sceneShown);
  const realistic = useWorkspace((s) => s.realistic);
  const shadows = useWorkspace((s) => s.shadows);
  const provenance = useWorkspace((s) => s.showProvenance);
  const st = useWorkspace.getState();
  if (!sceneShown && realistic) return null;
  return (
    <fieldset>
      <legend>Scene</legend>
      <label className="inline-field">
        <input
          type="checkbox"
          checked={realistic}
          onChange={(e) => st.setRealistic(e.target.checked)}
        />
        Realistic (off: schematic BIM)
      </label>
      {realistic && (
        <>
          <label className="inline-field">
            <input
              type="checkbox"
              checked={shadows}
              onChange={(e) => st.setShadows(e.target.checked)}
            />
            Shadows
          </label>
          <label className="inline-field">
            <input
              type="checkbox"
              checked={provenance}
              onChange={(e) => st.setShowProvenance(e.target.checked)}
            />
            Tint by provenance (synthetic geometry in amber)
          </label>
        </>
      )}
    </fieldset>
  );
}
