import unittest
import event_db as d


def row(**changes):
    result={'id':'test','source_event_id':'test','name':'Test activity','date':'2026-11-20',
            'starts_at':'2026-11-20T23:30:00-05:00','ends_at':'2026-11-21T00:30:00-05:00',
            'end_date':'2026-11-21','timezone':'America/New_York','venue':'Test venue',
            'location':'Test address','source_url':'https://example.invalid/test','status':'listed',
            'discovered_at':'2026-11-16T20:00:00-05:00'}
    result.update(changes);return result


class Validation(unittest.TestCase):
    def test_midnight_and_timezone(self):
        r=d.normalize(row())
        self.assertEqual(r['facts']['starts_at'],'2026-11-21T04:30:00+00:00')
        self.assertEqual(r['facts']['start_date'],'2026-11-20')
        with self.assertRaises(ValueError):d.normalize(row(starts_at='2026-11-20T23:30:00'))
        with self.assertRaises(ValueError):d.normalize(row(date='2026-11-21'))

    def test_unknowns_not_invented(self):
        facts=d.normalize(row())['facts']
        self.assertIsNone(facts['latitude']);self.assertIsNone(facts['state'])
        with self.assertRaises(ValueError):d.normalize(row(latitude=40,longitude=-74))

    def test_explicit_experience_types(self):
        with self.assertRaises(ValueError):d.normalize(row(experience_type='limited_time',end_date=None))
        facts=d.normalize(row(starts_at=None,ends_at=None,date=None,end_date=None,experience_type='ongoing'))['facts']
        self.assertEqual(facts['experience_type'],'ongoing');self.assertIsNone(facts['starts_at'])

    def test_conservative_identity(self):
        a=d.normalize(row());b=d.normalize(row(starts_at='2026-11-20T22:30:00-05:00'))
        self.assertNotEqual(a['match_key'],b['match_key'])
        self.assertEqual(a['external_id'],b['external_id'])
        self.assertIsNone(d.normalize(row(location=None))['match_key'])
        with self.assertRaises(ValueError):d.normalize(row(quality_flags=['jsonld_time_conflict']))


if __name__=='__main__':unittest.main()
