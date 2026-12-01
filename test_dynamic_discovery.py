import unittest
import dynamic_discovery as x


class Checks(unittest.TestCase):
    def test_scoped_html_uses_explicit_utc_dates(self):
        html=b'''<article><h1 class="eventlist-title"><a href="/example" class="eventlist-title-link">Example</a></h1><a href="http://www.google.com/calendar/event?action=TEMPLATE&amp;dates=20270101T200000Z/20270101T220000Z">Calendar</a></article>'''
        nodes,_,_=x.parse_nodes(html,{'url':'https://example.invalid/calendar'})
        self.assertEqual(nodes[0]['startDate'],'2027-01-01T20:00:00+00:00')
        with self.assertRaisesRegex(ValueError,'Merchandise'):
            x.make_record({'name':'Gift Certificates'}, {}, {})
    def test_dynamic_geography_and_diversity(self):
        data={'elements':[{'type':'node','id':1,'lat':40.77,'lon':-74.59,'tags':{'name':'Generated A','website':'https://a.invalid','amenity':'theatre'}},
                          {'type':'node','id':2,'lat':45,'lon':-74.59,'tags':{'name':'Far','website':'https://b.invalid'}},
                          {'type':'way','id':3,'center':{'lat':40.76,'lon':-74.58},'tags':{'name':'Generated B','website':'https://c.invalid','leisure':'escape_game'}}]}
        result=x.places(data,40.76729,-74.597766,20)
        self.assertEqual(len(result),2);self.assertEqual({r['name'] for r in result},{'Generated A','Generated B'})
        self.assertIn('bounding_box_center_not_entrance',[r['precision'] for r in result])
        self.assertNotIn('Generated A',x.osm_query(40,-74,20))

    def test_inventory_not_truncated(self):
        import json
        body=('<script type="application/ld+json">'+json.dumps([{'@type':'Event','name':str(i),'startDate':'2027-01-01T15:00:00-05:00'} for i in range(501)])+'</script>').encode()
        nodes,_,_=x.parse_nodes(body,{'url':'https://example.invalid/'})
        self.assertEqual(len(nodes),501)
        class Cached:
            def get(self,url):return body,{'url':'https://example.invalid/','retrieved_at':'2026-11-16T20:00:00+00:00','snapshot':'fixture','sha256':'fixture'}
        rows,_,_,_=x.inspect_candidate(Cached(),{'url':'https://example.invalid/','method':'fixture','evidence':{},'place':None})
        self.assertEqual(len(rows),501)
        self.assertEqual(len({r['source_event_id'] for r in rows}),501)

    def test_no_venue_or_rss_publication_date_invention(self):
        self.assertFalse(x.parse_nodes(b'<rss><channel><item><title>News</title><pubDate>2027-01-01</pubDate></item></channel></rss>',{'url':'https://example.invalid/'})[0])
        with self.assertRaises(ValueError):x.make_record({'name':'Venue only'}, {}, {})
        self.assertIsNone(x.canonical('file:///C:/secret'));self.assertIsNone(x.canonical('https://user:password@example.org'))

    def test_date_only_stays_unknown_and_no_centroid_assignment(self):
        node={'@type':'Event','name':'Example date','startDate':'2027-01-01','location':{'name':'Venue','address':{'streetAddress':'123 Main','addressLocality':'Example'}}}
        info={'url':'https://example.invalid/events','retrieved_at':'2026-11-16T20:00:00+00:00','snapshot':'test','sha256':'test'}
        candidate={'url':info['url'],'method':'test','evidence':{},'place':{'precision':'bounding_box_center_not_entrance'}}
        row=x.make_record(node,info,candidate)
        self.assertIsNone(row['starts_at']);self.assertNotIn('latitude',row)
        self.assertTrue(x.d.normalize(row)['facts']['requires_review'])


if __name__=='__main__':unittest.main()
