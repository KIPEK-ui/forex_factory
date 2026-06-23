# tests/test_day_breaker.py

import unittest
from unittest.mock import MagicMock, Mock
from datetime import datetime
from dateutil.tz import gettz
from src.forexfactory.scraper import get_day_from_day_breaker


class TestDayBreakerWithMock(unittest.TestCase):

    def test_valid_daybreaker_row(self):
        tz = gettz("Asia/Tehran")
        fallback = datetime(2025, 1, 1, tzinfo=tz)
        # Suppose row's day-breaker cell text is "Sun Jan 5"
        row_mock = Mock()
        cell_mock = Mock()
        cell_mock.text = "Sun Jan 5"
        row_mock.find_element.return_value = cell_mock
        
        result = get_day_from_day_breaker(row_mock, fallback, "Asia/Tehran")
        
        self.assertIsNotNone(result)
        if result is not None:
            self.assertEqual(result.year, 2025)
            self.assertEqual(result.month, 1)
            self.assertEqual(result.day, 5)

    def test_invalid_daybreaker_row(self):
        tz = gettz("Asia/Tehran")
        fallback = datetime(2025, 1, 1, tzinfo=tz)
        # Suppose row's day-breaker cell text is "????"
        row_mock = Mock()
        cell_mock = Mock()
        cell_mock.text = "????"
        row_mock.find_element.return_value = cell_mock
        
        result = get_day_from_day_breaker(row_mock, fallback, "Asia/Tehran")
        
        self.assertIsNone(result)

    def test_daybreaker_year_rollover(self):
        """Test year rollover detection (early month after late month)"""
        tz = gettz("Asia/Tehran")
        fallback = datetime(2025, 11, 15, tzinfo=tz)  # late year
        
        # Mock row parsing January (early month)
        row_mock = Mock()
        cell_mock = Mock()
        cell_mock.text = "Wed Jan 8"
        row_mock.find_element.return_value = cell_mock
        
        result = get_day_from_day_breaker(row_mock, fallback, "Asia/Tehran")
        
        # Should infer next year
        self.assertIsNotNone(result)
        if result is not None:
            self.assertEqual(result.year, 2026)
            self.assertEqual(result.month, 1)
            self.assertEqual(result.day, 8)

if __name__ == '__main__':
    unittest.main()
