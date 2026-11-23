# Telemetry and datalogger faults

Remote monitoring stations rely on dataloggers, power supplies and communication links. Most apparent sensor problems are really telemetry problems.

## Missing data

Gaps in the record usually come from a communications outage, a flat battery or a failed solar panel, or a datalogger that has stopped. Check the station power supply and signal strength first, then request the buffered data from the logger once the link is restored.

## Flat-lined readings

A value that never changes, even by noise, suggests a frozen logger, a stuck multiplexer or a disconnected sensor reporting its last value. Compare against neighbouring instruments and power-cycle the logger if the fault is confirmed.

## Timestamp errors

Clock drift or a wrong time zone setting shifts readings in time and breaks correlation with reservoir level and rainfall. Synchronise logger clocks regularly.
