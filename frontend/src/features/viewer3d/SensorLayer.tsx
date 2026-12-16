import { useEffect, useRef } from 'react';
import {
  Cartesian2,
  Cartesian3,
  Color,
  DistanceDisplayCondition,
  LabelCollection,
  LabelStyle,
  NearFarScalar,
  PointPrimitiveCollection,
  VerticalOrigin,
  type Label,
  type Matrix4,
  type PointPrimitive,
} from 'cesium';
import { useCesium } from 'resium';
import type { Sensor, Status, Timeline } from '../../api/types';
import { departureColor, windowIndexAt } from '../../components/viz/departure';
import { useWorkspace } from '../workspace/workspaceStore';
import { DRIVER_HEX, STATUS_HEX, dayStatus } from './colors';
import { bindFrame, insideSection } from './inspection';

export interface SensorPickId {
  kind: 'sensor';
  code: string;
}

interface Entry {
  sensor: Sensor;
  point: PointPrimitive;
  label: Label;
}

const COLORS: Record<Status | 'DRIVER', Color> = {
  OK: Color.fromCssColorString(STATUS_HEX.OK),
  WATCH: Color.fromCssColorString(STATUS_HEX.WATCH),
  ALERT: Color.fromCssColorString(STATUS_HEX.ALERT),
  UNKNOWN: Color.fromCssColorString(STATUS_HEX.UNKNOWN),
  DRIVER: Color.fromCssColorString(DRIVER_HEX),
};
const OUTLINE = Color.WHITE;
const SELECTED_OUTLINE = Color.fromCssColorString('#1f6feb');
const AI_OUTLINE = Color.fromCssColorString('#f5a623');
const NEAR_LABELS = new DistanceDisplayCondition(0, 450);
const FAR_LABELS = new DistanceDisplayCondition(0, 6000);
const LABEL_SCALE = new NearFarScalar(100, 1.0, 3000, 0.65);
const LABEL_OFFSET = new Cartesian2(0, -14);
const LABEL_BG = Color.fromCssColorString('#16181b').withAlpha(0.78);
/** Departure colours are a small fixed ramp: cache the Cesium Color per CSS string. */
const DEP_COLORS = new Map<string, Color>();
function depColor(css: string) {
  let c = DEP_COLORS.get(css);
  if (!c) {
    c = Color.fromCssColorString(css);
    DEP_COLORS.set(css, c);
  }
  return c;
}

/**
 * Instruments as a PointPrimitiveCollection + LabelCollection in local ENU (collection
 * modelMatrix = ENU frame). Collections are created once; sensors are diffed by code and
 * colours/sizes are mutated in place. Day and hover changes come from the store (not props)
 * and are coalesced to one update per animation frame.
 */
export function SensorLayer({
  sensors,
  timeline,
  selectedCode,
  enu,
}: {
  sensors: Sensor[];
  timeline: Timeline | undefined;
  selectedCode: string | null;
  enu: Matrix4;
}) {
  const { viewer } = useCesium();
  const collections = useRef<{ points: PointPrimitiveCollection; labels: LabelCollection } | null>(
    null,
  );
  const entries = useRef(new Map<string, Entry>());
  const timelineRef = useRef(timeline);
  timelineRef.current = timeline;
  const selectedRef = useRef(selectedCode);
  selectedRef.current = selectedCode;
  const styleRef = useRef<() => void>(() => undefined);

  // Collections: once per viewer / asset frame.
  useEffect(() => {
    if (!viewer) return;
    const scene = viewer.scene;
    const points = scene.primitives.add(
      new PointPrimitiveCollection({ modelMatrix: enu }),
    ) as PointPrimitiveCollection;
    const labels = scene.primitives.add(
      new LabelCollection({ modelMatrix: enu, scene }),
    ) as LabelCollection;
    collections.current = { points, labels };
    const map = entries.current;
    const offFrame = bindFrame(enu, (frame) => {
      points.modelMatrix = frame;
      labels.modelMatrix = frame;
      scene.requestRender();
    });

    const style = () => {
      const { dayIndex, hover, section, colorBy, departure, aiFocus } = useWorkspace.getState();
      const residual = timelineRef.current?.residual_z ?? {};
      const dep = colorBy === 'departure' ? departure : null;
      const depCol = dep
        ? windowIndexAt(dep.windowEnds, Date.parse(timelineRef.current?.timestamps[dayIndex] ?? ''))
        : -1;
      for (const [code, e] of map) {
        const status = dayStatus(e.sensor, residual[code], dayIndex);
        const base =
          dep && status !== 'DRIVER'
            ? depColor(
                departureColor(
                  depCol >= 0 ? dep.scores[code]?.[depCol] : null,
                  dep.threshold,
                  true,
                ),
              )
            : COLORS[status];
        const hovered = hover?.code === code;
        const selected = selectedRef.current === code;
        const ai = aiFocus === code; // being analysed by the assistant
        // Instruments cut away by a section plane stay visible but faded.
        const inside = insideSection(section, e.sensor.position);
        e.point.color = inside ? base : base.withAlpha(0.25);
        e.label.show = inside || hovered || selected || ai;
        e.point.pixelSize = ai ? 20 : hovered ? 17 : selected ? 15 : 11;
        e.point.outlineColor = ai ? AI_OUTLINE : selected ? SELECTED_OUTLINE : OUTLINE;
        // Drivers: same neutral family, marked by a thick ring instead of a colour.
        e.point.outlineWidth = ai ? 4 : selected ? 3 : status === 'DRIVER' ? 3.5 : 1.5;
        // Zoomed out: only hovered / selected / alerting sensors keep their label.
        const prominent =
          ai || hovered || selected || status === 'ALERT' || e.sensor.status === 'ALERT';
        e.label.distanceDisplayCondition = prominent ? FAR_LABELS : NEAR_LABELS;
      }
      scene.requestRender();
    };
    styleRef.current = style;

    let raf = 0;
    const unsub = useWorkspace.subscribe((s, prev) => {
      if (
        (s.dayIndex === prev.dayIndex &&
          s.hover?.code === prev.hover?.code &&
          s.section === prev.section &&
          s.colorBy === prev.colorBy &&
          s.departure === prev.departure &&
          s.aiFocus === prev.aiFocus) ||
        raf
      )
        return;
      raf = requestAnimationFrame(() => {
        raf = 0;
        style();
      });
    });

    return () => {
      unsub();
      offFrame();
      if (raf) cancelAnimationFrame(raf);
      styleRef.current = () => undefined;
      map.clear();
      collections.current = null;
      if (viewer.isDestroyed()) return;
      scene.primitives.remove(points);
      scene.primitives.remove(labels);
      scene.requestRender();
    };
  }, [viewer, enu]);

  // Diff the sensor list into the collections (add / move / remove), never recreate them.
  useEffect(() => {
    const c = collections.current;
    if (!c) return;
    const map = entries.current;
    const seen = new Set<string>();
    for (const s of sensors) {
      seen.add(s.code);
      const position = new Cartesian3(s.position.east, s.position.north, s.position.up);
      const existing = map.get(s.code);
      if (existing) {
        existing.sensor = s;
        if (!Cartesian3.equals(existing.point.position, position)) {
          existing.point.position = position;
          existing.label.position = position;
        }
        continue;
      }
      const id: SensorPickId = { kind: 'sensor', code: s.code };
      const point = c.points.add({
        id,
        position,
        pixelSize: 11,
        color: COLORS.UNKNOWN,
        outlineColor: OUTLINE,
        outlineWidth: 1.5,
        // Points only: keep buried instruments visible through the model.
        disableDepthTestDistance: Number.POSITIVE_INFINITY,
      });
      const label = c.labels.add({
        id,
        position,
        text: s.code,
        font: '600 12px system-ui, sans-serif',
        fillColor: Color.WHITE,
        style: LabelStyle.FILL,
        showBackground: true,
        backgroundColor: LABEL_BG,
        backgroundPadding: new Cartesian2(5, 3),
        verticalOrigin: VerticalOrigin.BOTTOM,
        pixelOffset: LABEL_OFFSET,
        scaleByDistance: LABEL_SCALE,
        distanceDisplayCondition: NEAR_LABELS,
      });
      map.set(s.code, { sensor: s, point, label });
    }
    for (const [code, e] of map) {
      if (seen.has(code)) continue;
      c.points.remove(e.point);
      c.labels.remove(e.label);
      map.delete(code);
    }
    styleRef.current();
  }, [sensors, viewer, enu]);

  // Selection / timeline changes are rare: restyle directly.
  useEffect(() => {
    styleRef.current();
  }, [selectedCode, timeline]);

  return null;
}
