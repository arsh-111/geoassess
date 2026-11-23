"""BIM model of the dam for 3D visualisation.

An IFC-style element model: every element has an IFC class, a 22-character IFC GlobalId, a
property set and a triangulated mesh. Instruments are ``IfcSensor`` elements linked to the
element that hosts them. Geometry is generated from ``scenario.layout``, the same source the
simulator uses, so the model and the physics cannot drift apart.

Coordinates are local East-North-Up metres around the site origin:
    east  = station - CREST_LENGTH / 2   (dam axis runs west -> east)
    north = offset                       (river flows north; the reservoir lies to the south)
    up    = elevation - FOUNDATION_LEVEL (river bed at the axis = 0)
A client places the model with an ENU frame at (ORIGIN_LON, ORIGIN_LAT); CesiumJS does this
with ``Transforms.eastNorthUpToFixedFrame``.

To bring in a real model, export IFC from the design tool and convert it to glTF / 3D Tiles
(IfcOpenShell or Cesium ion); the instrument records here carry the host element GlobalId
needed to link them.
"""

from .model import build_bim_model, ifc_guid

__all__ = ["build_bim_model", "ifc_guid"]
