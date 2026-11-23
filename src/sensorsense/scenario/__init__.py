"""Synthetic but physically motivated dam-monitoring scenario.

The scenario is built in three layers, each in its own module:

  drivers.py    environmental loads: rainfall, air temperature, reservoir water balance
  layout.py     dam geometry and where each instrument sits (used by the BIM model too)
  sensors.py    how each instrument responds to the drivers (known lags, gains, hysteresis)
  events.py     injected incidents and instrument faults = the ground truth for RCA
  simulate.py   puts it all together and caches the result

Every lag, gain and fault is known exactly, so the analytics can be validated against truth
before they are trusted on real data.
"""

from .simulate import Scenario, get_scenario

__all__ = ["Scenario", "get_scenario"]
