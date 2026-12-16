import { useEffect, useRef } from 'react';
import {
  Cartesian2,
  Cartesian3,
  Color,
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
import type { ZoneState } from '../../api/types';
import { ZONE_HEX, zoneText, zoneTone } from '../twin/zones';
import { useWorkspace } from '../workspace/workspaceStore';
import { bindFrame } from './inspection';

interface Entry {
  point: PointPrimitive;
  label: Label;
}

const LABEL_BG = Color.fromCssColorString('#16181b').withAlpha(0.82);
const LABEL_OFFSET = new Cartesian2(0, -30);
const LABEL_SCALE = new NearFarScalar(100, 1.0, 4000, 0.7);

/**
 * v0.7 zone layer: one translucent disc + label per zone at the centroid of its instruments,
 * toned by the zone's worst state (grey normal, amber, red; the label names each signal).
 * Collections are created once per viewer; zones are diffed by name; visibility follows the
 * store's `showZones` imperatively (no React re-render around the viewer).
 */
export function ZoneLayer({ zones, enu }: { zones: ZoneState[]; enu: Matrix4 }) {
  const { viewer } = useCesium();
  const collections = useRef<{ points: PointPrimitiveCollection; labels: LabelCollection } | null>(
    null,
  );
  const entries = useRef(new Map<string, Entry>());

  useEffect(() => {
    if (!viewer) return;
    const scene = viewer.scene;
    const show = useWorkspace.getState().showZones;
    const points = scene.primitives.add(
      new PointPrimitiveCollection({ modelMatrix: enu, show }),
    ) as PointPrimitiveCollection;
    const labels = scene.primitives.add(
      new LabelCollection({ modelMatrix: enu, scene, show }),
    ) as LabelCollection;
    collections.current = { points, labels };
    const map = entries.current;
    const offFrame = bindFrame(enu, (frame) => {
      points.modelMatrix = frame;
      labels.modelMatrix = frame;
      scene.requestRender();
    });
    const unsub = useWorkspace.subscribe((s, prev) => {
      if (s.showZones === prev.showZones) return;
      points.show = s.showZones;
      labels.show = s.showZones;
      scene.requestRender();
    });
    return () => {
      unsub();
      offFrame();
      map.clear();
      collections.current = null;
      if (viewer.isDestroyed()) return;
      scene.primitives.remove(points);
      scene.primitives.remove(labels);
      scene.requestRender();
    };
  }, [viewer, enu]);

  useEffect(() => {
    const c = collections.current;
    if (!c) return;
    const map = entries.current;
    const seen = new Set<string>();
    for (const z of zones) {
      seen.add(z.zone);
      const position = new Cartesian3(z.centroid.east, z.centroid.north, z.centroid.up);
      const color = Color.fromCssColorString(ZONE_HEX[zoneTone(z)]);
      let e = map.get(z.zone);
      if (!e) {
        e = {
          point: c.points.add({
            position,
            pixelSize: 44,
            disableDepthTestDistance: Number.POSITIVE_INFINITY,
          }),
          label: c.labels.add({
            position,
            font: '600 12px system-ui, sans-serif',
            fillColor: Color.WHITE,
            style: LabelStyle.FILL,
            showBackground: true,
            backgroundColor: LABEL_BG,
            backgroundPadding: new Cartesian2(6, 4),
            verticalOrigin: VerticalOrigin.BOTTOM,
            pixelOffset: LABEL_OFFSET,
            scaleByDistance: LABEL_SCALE,
            disableDepthTestDistance: Number.POSITIVE_INFINITY,
          }),
        };
        map.set(z.zone, e);
      }
      e.point.position = position;
      e.point.color = color.withAlpha(0.28);
      e.point.outlineColor = color;
      e.point.outlineWidth = 2;
      e.label.position = position;
      e.label.text = zoneText(z);
    }
    for (const [name, e] of map) {
      if (seen.has(name)) continue;
      c.points.remove(e.point);
      c.labels.remove(e.label);
      map.delete(name);
    }
    viewer?.scene.requestRender();
  }, [zones, viewer, enu]);

  return null;
}
