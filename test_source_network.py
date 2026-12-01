import unittest
import json
import dynamic_discovery as x
import source_network as n


class NetworkChecks(unittest.TestCase):
    def test_directory_place_and_temporary_organizer(self):
        nodes=[{'@type':'Place','name':'Generated attraction','url':'https://directory.invalid/venue/example/',
                'sameAs':'https://novel.invalid/','address':{'streetAddress':'123 Main St','addressLocality':'Town'},
                'geo':{'latitude':40.7,'longitude':-74.6}},
               {'@type':'Organization','name':'Temporary pop-up organizer','url':'https://popup.invalid/'}]
        html=('<script type="application/ld+json">'+json.dumps(nodes)+'</script>').encode()
        rows=n.links_from_page(html,{'url':'https://directory.invalid/calendar','sha256':'fixture'})
        self.assertEqual({r['url'] for r in rows},{'https://directory.invalid/venue/example/','https://novel.invalid/','https://popup.invalid/'})
        place=next(r['place'] for r in rows if r['url']=='https://novel.invalid/')
        self.assertEqual(place['precision'],'publisher_venue_point')
        self.assertEqual(n.links_from_page(html,{'url':'https://directory.invalid/'},2),[])

    def test_no_calendar_export_or_social_candidates(self):
        body=b'<a href="https://calendar.invalid/calendar/event?action=TEMPLATE">Calendar</a><a href="https://instagram.com/one">Official website</a><a href="https://real.invalid/activities">Visit activities</a>'
        rows=n.links_from_page(body,{'url':'https://directory.invalid/'})
        self.assertEqual([r['url'] for r in rows],['https://real.invalid/activities'])

    def test_sitemap_and_diversity(self):
        body=b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>https://one.invalid/events</loc></url></urlset>'
        self.assertEqual(x.parse_nodes(body,{'url':'https://one.invalid/sitemap.xml'})[1],[('https://one.invalid/events','sitemap entry')])
        rows=[{'url':'https://one.invalid/'+str(i),'category':'artist'} for i in range(5)]+[{'url':'https://two.invalid/','category':'Place'}]
        self.assertIn('https://two.invalid/',[r['url'] for r in n.diverse(rows)[:2]])

    def test_page_budget(self):
        client=x.Client();client.expand_network=True;client.inspected_pages={str(i) for i in range(40)}
        with self.assertRaises(x.Budget):client.get('https://example.invalid/new')

    def test_exhibition_alias_identity(self):
        node={'@type':'Event','@id':'https://unknown.invalid/event/exhibit/2026-11-30/#event',
              'url':'https://unknown.invalid/event/exhibit/2026-11-30/',
              'name':'New exhibit','description':'An exhibition on view November 1 through December 7, 2026.',
              'startDate':'2026-11-30T12:00:00-05:00'}
        meta={'url':'https://unknown.invalid/calendar','retrieved_at':'2026-11-17T00:00:00+00:00','snapshot':'fixture','sha256':'fixture'}
        row=x.make_record(node,meta,{'url':meta['url'],'method':'test','evidence':{}})
        self.assertEqual(row['source_event_id'],'https://unknown.invalid/event/exhibit/')
        self.assertEqual(row['occurrence_key'],'')


if __name__=='__main__':unittest.main()
