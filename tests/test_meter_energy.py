import unittest

from meter_energy import integrate, meter_interval


class MeterTests(unittest.TestCase):
    def test_interpolates_both_boundaries_using_integer_timestamps(self):
        start = 1_800_000_000_000_000_000
        trace = [(start, 2), (start + 1_000_000_000, 6), (start + 2_000_000_000, 6)]
        result = integrate(trace, start + 500_000_000, start + 1_500_000_000)
        self.assertAlmostEqual(result, 5.5)

    def test_rejects_extrapolation_and_non_increasing_times(self):
        with self.assertRaisesRegex(ValueError, "entire"):
            integrate([(1, 2), (5, 6)], 0, 3)
        with self.assertRaisesRegex(ValueError, "increasing"):
            integrate([(1, 2), (1, 6), (5, 8)], 1, 3)

    def test_epoch_shift_or_missing_elapsed_markers_blocks_meter_alignment(self):
        measurement = dict(measurement_start_ns=9_000_000_000, measurement_end_ns=11_000_000_000,
                           measurement_monotonic_start_ns=1_000_000_000,
                           measurement_monotonic_end_ns=3_000_000_000)
        self.assertEqual(meter_interval(measurement, 10), (9_000_000_000, 11_000_000_000))
        measurement["measurement_end_ns"] += 1_000_000_000
        with self.assertRaisesRegex(ValueError, "disagree"):
            meter_interval(measurement, 10)
        del measurement["measurement_monotonic_start_ns"]
        with self.assertRaisesRegex(ValueError, "both epoch and monotonic"):
            meter_interval(measurement, 10)
