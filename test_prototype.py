"""Targeted checks for data-loss, time filtering, and ungrounded AI output."""
from datetime import datetime
import json
import unittest
from unittest.mock import patch

import prototype as p

INFO = {'retrieved_at': '2026-11-16T12:00:00+00:00', 'snapshot': 'data/raw/test', 'sha256': 'test'}


def event(**changes):
    result = p.make_event('test', '1', 'Nature Walk', 'Walk the woodland trail.',
                          '2026-11-17T10:00:00', '2026-11-17T11:00:00',
                          'Park A', 'Park A', None, ['Nature'], 'https://example.org/event', INFO)
    result.update(changes)
    return result


class Checks(unittest.TestCase):
    def test_cancellation_and_exact_cutoff(self):
        now = datetime(2026, 11, 17, 11, tzinfo=p.NY)
        self.assertEqual(p.display_reason(event(), now, 14), 'past')
        self.assertEqual(p.display_reason(event(status='canceled'), now, 14), 'canceled')
        self.assertEqual(p.display_reason(event(starts_at=None, ends_at=None, date=None), now, 14), 'missing_date')
        self.assertEqual(p.local_datetime('2026-07-01T12:00:00')[0][-6:], '-04:00')
        self.assertEqual(p.local_datetime('2026-11-17T12:00:00')[0][-6:], '-05:00')
        self.assertEqual(p.display_reason(event(ends_at='2026-11-17T00:00:00-05:00'), now, 14), 'invalid_interval')

    def test_dedup_keeps_distinct_sessions_and_unknown_venues(self):
        a, b = event(), event(source='second', source_event_id='2')
        c = event(source_event_id='3', starts_at='2026-11-17T12:00:00-05:00')
        d = event(source='fourth', source_event_id='4', venue=None)
        merged, count = p.deduplicate([a, b, c, d])
        self.assertEqual((len(merged), count), (3, 1))
        self.assertEqual(len(merged[0]['provenance']), 2)

    def test_ical_all_day_withheld_location_and_recurrence(self):
        body = b'''BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:date\r\nSUMMARY:All day event\r\nDTSTART;VALUE=DATE:20261117\r\nDTEND;VALUE=DATE:20261118\r\nLOCATION:Sign in to download the location\r\nEND:VEVENT\r\nBEGIN:VEVENT\r\nUID:recurring\r\nSUMMARY:Weekly event\r\nDTSTART:20261117T150000Z\r\nRRULE:FREQ=WEEKLY\r\nEND:VEVENT\r\nEND:VCALENDAR'''
        rejected = []
        rows, total = p.princeton_events(body, INFO, rejected)
        self.assertEqual((len(rows), total, len(rejected)), (1, 2, 1))
        self.assertIsNone(rows[0]['starts_at'])
        self.assertIsNone(rows[0]['location'])
        self.assertIsNone(p.display_reason(rows[0], datetime(2026, 11, 17, 15, tzinfo=p.NY), 14))
        self.assertEqual(p.display_reason(rows[0], datetime(2026, 11, 18, 0, tzinfo=p.NY), 14), 'past')

    def test_robots_wildcard_is_respected(self):
        robots = 'User-agent: *\nAllow: /\nDisallow: /*?*q=*\n'
        self.assertFalse(p.robot_allowed(robots, 'https://example.org/search?q=walks&format=json'))
        self.assertTrue(p.robot_allowed(robots, 'https://example.org/about'))
        self.assertIsNone(p.safe_url('javascript:alert(1)'))

    def test_ai_rejects_invented_evidence(self):
        class Response:
            def __init__(self, data): self.body = json.dumps(data).encode()
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self): return self.body
        row = event()
        responses = [Response({'models': [{'name': 'qwen2.5:test'}]}),
                     Response({'message': {'content': json.dumps({
                         'event_id': row['id'], 'extracted_name': row['name'], 'category': 'nature',
                         'activity_evidence': 'Free ferry ride', 'audience_evidence': None})}})]
        with patch.object(p, 'urlopen', side_effect=responses):
            result = p.enrich_ollama([row], 'http://127.0.0.1:11434', 'qwen2.5:test')
        self.assertEqual(result['status'], 'blocked')
        self.assertIn('exact source quote', result['error'])
        self.assertIsNone(row['ai'])


if __name__ == '__main__':
    unittest.main()
