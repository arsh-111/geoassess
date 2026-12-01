# Instrument data reduction: traversing inclinometer surveys and vibrating-wire piezometers

Raw readings are kept exactly as recorded. Engineering values are derived from them with a documented method, and every correction is recorded so it can be audited and undone.

## Traversing inclinometer survey reduction

A traversing probe is lowered down a grooved casing and read at fixed depth steps equal to its wheel base (usually 0.5 m). At each step it is read twice per axis, once in the 0 orientation and once turned through 180 degrees. Subtracting the 180 reading from the 0 reading cancels the probe's own zero offset. Half that difference, scaled by the wheel base over the instrument constant, is the lateral deviation of that interval. Compare each survey's deviations with the baseline survey to get the incremental movement per interval. Sum those from the bottom of the casing upwards, where the toe is assumed to be fixed in stable ground, to get the cumulative displacement profile. A slip surface shows as a sharp kink in the cumulative profile, which is a peak in the incremental plot one or two intervals wide.

## Inclinometer checksums and bias-shift correction

The sum of the 0 and 180 readings (the checksum) should stay nearly constant through a survey and from one survey to the next. If the mean checksum jumps on one survey, suspect a bias shift: the zero offset of one face changed during the traverse, for example because the probe was knocked or warmed up. A bias shift adds the same small error to every interval. The cumulative profile then leans linearly with depth, as if the whole casing were tilting. To correct it, take the average incremental deviation over a section of casing known to be stable, such as the bottom 10 m in rock, and subtract it from every interval of that survey. Do not apply the correction if the stable section itself shows a real trend; flag the survey for review instead. Record the correction value against the survey.

## Inclinometer rotation correction after a probe change

A new probe, or a casing whose grooves are spiralled, can read with its axes turned by a small angle relative to the reference survey. Part of the A-axis profile then leaks into the B axis and vice versa, and the error grows with the original out-of-vertical shape of the casing. Estimate the angle only from a documented event, such as the first survey with the replacement probe or a spiral survey of the casing. Then rotate the deviations of every affected survey back before differencing. Never fit the angle freely to make a profile look tidy. Log the probe serial on every survey so a probe change is always a known change.

## Reading shear-zone results

The shear zone is the depth of the largest incremental resultant on the latest survey, with an uncertainty of one probe interval. Track its displacement over time. A steady rate is creep. A rate that increases from one survey to the next means the movement is accelerating and should be reviewed at once, together with pore pressure in the same zone (for example after drain clogging).

## Vibrating-wire piezometer reduction

A vibrating-wire gauge reports a resonant frequency, usually stored as digits (frequency squared divided by 1000). The calibration certificate converts digits to pressure. A linear certificate gives pressure as the gauge factor times the difference from the zero reading. A polynomial certificate gives a quadratic in digits. Many certificates have a negative factor because digits fall as pressure rises: use the sign as printed. Add the thermal correction, the thermal factor times the change in gauge temperature from the zero reading, using the thermistor built into the gauge. Always use the certificate that was valid at the time of the reading. A probe or logger swap starts a new certificate, so a step at that date is a known instrument change and not a change in the dam.

## Barometric compensation for unvented vibrating-wire gauges

A sealed (unvented) gauge measures absolute pressure, so every change in atmospheric pressure appears in its readings. Synoptic weather systems swing the barometer by one to two kPa over a few days, and a storm low can drop it further. On a gauge with a small hydraulic signal this produces false trends, false alarms and extra noise. Subtract the change in site barometric pressure since the zero reading from every reading, using a barometer on site interpolated to the reading time. To check that the compensation works, the corrected series should no longer correlate with the barometer, and its short-term scatter should drop clearly. Vented gauges and open standpipes do not need this correction.

## Manual and irregular readings

Hand-taken readings (dip meters, portable readouts) arrive at irregular times, with gaps when access is lost. Keep each reading's exact time, reader, probe serial and notes. When resampling for analysis, interpolate only across short gaps and mark longer gaps as missing; never draw a line through them. A manual check that disagrees with an automatic logger usually points to a logger zero or cable fault, so compare the two after any logger maintenance.
