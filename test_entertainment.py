import unittest
from datetime import datetime
import refresh_entertainment as r


class Checks(unittest.TestCase):
    def test_main_show_excludes_related_dates_and_keeps_two_performances(self):
        raw='<span class="txt">Nov 27, 2026 @ 2:00 PM</span><span class="txt">Nov 27, 2026 @ 5:00 PM</span><div class="share w-pad-top"><div class="datetime">Jan 27, 2027 @ 7:00 PM</div>'
        self.assertEqual(r.mayo_dates(raw),['Nov 27, 2026 @ 2:00 PM','Nov 27, 2026 @ 5:00 PM'])
    def test_visible_local_time_overrides_naive_schema(self):
        node={'name':'Example musical','startDate':'2026-11-19T00:30:00','endDate':'2026-11-19T00:30:00',
              'location':{'name':'Example venue','address':{'streetAddress':'100 Example St','addressLocality':'Example'}}}
        info={'url':'https://example.invalid/show','retrieved_at':'2026-11-16T20:00:00+00:00','snapshot':'test','sha256':'test'}
        e=r.record(node,info,{'key':'mayo','connector':'mayo'},info['url'],start=datetime(2026,11,18,19,30,tzinfo=r.p.NY))
        self.assertEqual(e['starts_at'],'2026-11-18T19:30:00-05:00');self.assertIsNone(e['ends_at'])
        self.assertEqual(e['category'],'musical')

    def test_expired_description_is_rejected(self):
        self.assertEqual(r.range_in_description('On view September 25 through December 7, 2026')[1].isoformat(),'2026-12-07')
        self.assertIsNone(r.range_in_description('An activity without a known schedule'))
        node={'name':'Example','description':'June 18-November 8, 2026','startDate':'2026-11-20T10:00:00-05:00'}
        with self.assertRaisesRegex(ValueError,'expired'):
            r.record(node,{}, {'key':'somerset','connector':'somerset'},'https://example.invalid')


if __name__=='__main__':unittest.main()
