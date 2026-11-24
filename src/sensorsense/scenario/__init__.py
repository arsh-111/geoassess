"""Synthetic, physically motivated multi-asset monitoring scenarios.

The backend uses only ``sensorsense.scenario.registry`` (``get_template`` / ``list_templates``),
which serves one ``AssetTemplate`` per asset type (``templates/<type>.py``). Shared building blocks:

  physics.py    lag kernels, play-operator hysteresis, measurement noise, ramps
  loads.py      driver process models: storms, temperature, water balances, groundwater,
                excavation, blasting, traffic
  engine.py     BaseTemplate: generate() and simulate_sensor() from the template's declarations

The dam template wraps the reference dam modules (drivers.py, layout.py, sensors.py,
events.py, simulate.py). Every lag, gain and fault is known exactly, so the analytics can be
validated against ground truth.
"""
