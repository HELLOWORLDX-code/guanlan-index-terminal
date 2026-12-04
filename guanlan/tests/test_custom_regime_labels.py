import json
import unittest
from unittest.mock import patch
from daily_valuation.chart import classify, load_config, segments


class CustomRegimeLabelTests(unittest.TestCase):
    def test_renaming_preserves_low_high_dates(self):
        config = load_config()
        for entry, label in zip(config['levels'], ['便宜A', '便宜B', '中间', '昂贵A', '昂贵B']):
            entry['label'] = label
        values = [5, 20, 50, 80, 95, None, 5]
        rows = [dict(tradeDate=f'2024-01-{i+2:02}', closePrice=100+i,
                     percentile=value, valuationLevel=classify(value, config)) for i, value in enumerate(values)]
        groups, stats = segments(rows, config)
        self.assertEqual(stats['lastLowDate'], '2024-01-08')
        self.assertEqual(stats['lastHighDate'], '2024-01-06')
        self.assertEqual(stats['missingTradingDays'], 1)
        self.assertEqual(stats['currentDuration'], 1)
        self.assertEqual(len(groups), 6)

    def test_duplicate_names_rejected_before_statistics_overwrite(self):
        for key in ('levels', 'details'):
            config = load_config()
            config[key][1]['label'] = config[key][0]['label']
            with self.subTest(key=key), patch('pathlib.Path.read_text', return_value=json.dumps(config)), \
                 self.assertRaisesRegex(ValueError, 'duplicate_chart_labels'):
                load_config()


if __name__ == '__main__':
    unittest.main()
