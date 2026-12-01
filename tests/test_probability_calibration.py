import unittest

from probability_calibration import (
    apply_isotonic, apply_multiclass, apply_platt,
    fit_isotonic, fit_multiclass, fit_platt,
)


class ProbabilityCalibrationTests(unittest.TestCase):
    def test_isotonic_is_monotone_and_requires_minimum_sample(self):
        self.assertEqual(fit_isotonic([.2, .8], [0, 1])['status'], 'insufficient_data')
        model = fit_isotonic([.1, .2, .3, .4, .5, .6], [0, 1, 0, 1, 1, 1], min_samples=6)
        self.assertEqual(model['status'], 'ready')
        values = [apply_isotonic(model, p) for p in (.05, .2, .35, .6, .9)]
        self.assertEqual(values, sorted(values))
        self.assertTrue(all(0 <= p <= 1 for p in values))

    def test_platt_scaling_returns_valid_probabilities(self):
        probabilities = [i/200 for i in range(1, 200)]
        outcomes = [int(p >= .62) for p in probabilities]
        model = fit_platt(probabilities, outcomes, min_samples=100)
        self.assertEqual(model['status'], 'ready')
        low = apply_platt(model, .2)
        high = apply_platt(model, .8)
        self.assertTrue(0 <= low <= 1)
        self.assertTrue(0 <= high <= 1)
        self.assertGreater(high, low)

    def test_multiclass_isotonic_preserves_probability_mass(self):
        distributions, labels = [], []
        for i in range(300):
            label = i % 3
            raw = [.2, .2, .2]
            raw[label] = .6
            distributions.append(raw)
            labels.append(label)
        model = fit_multiclass(distributions, labels, min_samples=200)
        self.assertEqual(model['status'], 'ready')
        calibrated = apply_multiclass(model, [.6, .2, .2])
        self.assertAlmostEqual(sum(calibrated), 1.0)
        self.assertTrue(all(0 <= p <= 1 for p in calibrated))

    def test_multiclass_rejects_bad_distributions_and_small_samples(self):
        model = fit_multiclass([[.5, .5, 0]], [0], min_samples=200)
        self.assertEqual(model['status'], 'insufficient_data')
        self.assertEqual(fit_multiclass([[.6, .2, .2]], [0], min_samples=1)['status'],
                         'class_fit_incomplete')


if __name__ == '__main__':
    unittest.main()
