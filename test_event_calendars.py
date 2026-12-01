import copy
from datetime import date, time
import json
from types import SimpleNamespace
import unittest
import dynamic_discovery as x
import event_calendars as c
import source_network as network


class CalendarChecks(unittest.TestCase):
    def test_weekly_season_requires_published_year_and_holiday_agreement(self):
        activity='seasonal picking'
        lines=['Available for seasonal picking:', 'Friday, November 27th (the day after Thanksgiving), and remain open',
               'Friday through Sunday, 8:00 AM – 4:00 PM, until December 20th.']
        self.assertEqual(c.weekly_schedule(lines,activity,date(2026,9,16))[:6],
                         (date(2026,11,27),date(2026,12,20),4,6,time(8),time(16)))
        self.assertEqual(c.weekly_schedule(lines,activity,date(2026,12,3))[:6],
                         (date(2026,11,27),date(2026,12,20),4,6,time(8),time(16)))
        for changed, stamp in ((lines,date(2025,9,16)),(lines,date(2026,1,1)),
                               (lines[:2]+[lines[2].replace('20th','21st')],date(2026,9,16)),
                               (lines[:2]+[lines[2].replace('20th.','20th, 2027.')],date(2026,9,16)),
                               (lines+lines,date(2026,9,16))):
            with self.subTest(changed=changed,stamp=stamp), self.assertRaises(ValueError):
                c.weekly_schedule(changed,activity,stamp)

    def test_weekly_map_selects_exact_address_and_rejects_conflicting_points(self):
        from urllib.parse import urlencode
        address={'streetAddress':'1 Fixture Road','addressLocality':'Mendham','addressRegion':'NJ','postalCode':'07945'}
        name='Fixture Farm'
        def embed(street, point):
            query=urlencode({'q':f'{street}, Mendham, NJ 07945, United States ({name})','ll':point,'output':'embed'})
            return f'<iframe src="https://maps-api-ssl.google.com/maps?{query}"></iframe>'
        good=embed('1 Fixture Road','40.7,-74.6')
        different=embed('2 Fixture Road','40.8,-74.6')
        self.assertEqual(c.weekly_map(c.SeasonPage((good+different).encode()),name,address)[0],(40.7,-74.6))
        conflict=embed('1 Fixture Road','40.8,-74.6')
        with self.assertRaisesRegex(ValueError,'one published map'):
            c.weekly_map(c.SeasonPage((good+conflict).encode()),name,address)

    def test_embedded_map_requires_exact_event_venue_and_full_address(self):
        location={'addressTitle':'Fixture studio','addressLine1':'1 Fixture Road','addressLine2':'Mendham, NJ, 07945',
                  'addressCountry':'United States','mapLat':40.76,'mapLng':-74.59}
        maps=c.embedded_site_maps("<div data-context='"+json.dumps({'location':location})+"'></div>")
        address='1 Fixture Road, Mendham, NJ 07945, United States'
        self.assertEqual(c.exact_site_map('Fixture studio',address,maps),((40.76,-74.59),location))
        self.assertIsNone(c.exact_site_map('Fixture studio','2'+address[1:],maps))
        self.assertIsNone(c.exact_site_map('Another studio',address,maps))
        self.assertIsNone(c.exact_site_map('Fixture studio',address,maps+[{**location,'mapLat':40.77}]))

    def test_dated_program_groups_only_explicit_same_act(self):
        def program(day,description,label_day=None):
            row={'name':f'Live Music in the Tasting Room | January {label_day or day}',
                 'description':description,'starts_at':f'2027-01-{day:02d}T18:00:00-05:00',
                 'timezone':'America/New_York','venue':'Fixture studio','location':'1 Fixture Road',
                 'source_event_id':f'https://fixture.invalid/events/{day}','source_url':f'https://fixture.invalid/events/{day}'}
            c.card_series(row,'https://fixture.invalid/events')
            return row
        first=program(2,'Live Music by Fixture Quartet.')
        repeat=program(9,'Live Music by Fixture Quartet.')
        other=program(9,'Live Music by Another Act.')
        self.assertEqual(first['source_event_id'],repeat['source_event_id'])
        self.assertNotEqual(first['occurrence_key'],repeat['occurrence_key'])
        self.assertNotEqual(first['source_event_id'],other['source_event_id'])
        self.assertEqual(first['category'],'concert')
        self.assertEqual(first['source_url'],'https://fixture.invalid/events/2')
        self.assertEqual(program(9,'Live Music by Fixture Quartet.',2)['source_event_id'],'https://fixture.invalid/events/9')

    def test_scoped_archive_retains_distinct_clocks_and_date_range(self):
        from zoneinfo import ZoneInfo
        from event_calendars import archive_schedule
        zone = ZoneInfo('America/New_York')
        self.assertEqual(archive_schedule('Saturday, January 16, 2027 | 5:00 & 8:00 PM', zone), [
            ('2027-01-16T17:00:00-05:00', None), ('2027-01-16T20:00:00-05:00', None)])
        self.assertEqual(archive_schedule('November 27-29, 2026', zone), [('2026-11-27', '2026-11-29')])
        self.assertEqual(archive_schedule('Wednesday, March 17, 2027 | 2:00 PM', zone),
                         [('2027-03-17T14:00:00-04:00', None)])
        with self.assertRaisesRegex(ValueError, 'weekday'):
            archive_schedule('Sunday, January 16, 2027 | 5:00 PM', zone)
        with self.assertRaisesRegex(ValueError, 'meridiem'):
            archive_schedule('Saturday, January 16, 2027 | 11:00 & 2:00 PM', zone)

    def event(self):
        return {'id':1,'title':'Unusual activity','url':'https://hub.invalid/event/one/',
            'description':'A public activity','start_date':'2027-01-02 18:00:00','end_date':'2027-01-02 20:00:00',
            'utc_start_date':'2027-01-02 23:00:00','utc_end_date':'2027-01-03 01:00:00','timezone':'America/New_York',
            'venue':{'venue':'Fixture location','address':'1 Fixture St','city':'Mendham','state':'NJ','zip':'07945','website':'https://venue.invalid/','geo_lat':40.77,'geo_lng':-74.59},
            'organizer':[{'organizer':'New organizer','website':'https://organizer.invalid/'}]}

    def test_advertisement_and_same_publisher_required(self):
        meta={'url':'https://hub.invalid/events/'}
        self.assertIsNone(c.advertised_api(b'<p>WordPress website</p>',meta))
        self.assertIsNone(c.advertised_api(b'<link rel="alternate" href="https://other.invalid/wp-json/tribe/events/v1/">',meta))
        url='https://hub.invalid/wp-json/tribe/events/v1/'
        self.assertEqual(c.advertised_api(('<link rel="alternate" href="'+url+'">').encode(),meta),url)

    def test_native_event_location_organizer_and_cancel_status(self):
        raw=self.event();raw['event_status']={'status':'canceled'}
        nodes,issues=c.event_nodes({'events':[raw]});self.assertFalse(issues)
        node=nodes[0];self.assertEqual(node['location']['address']['streetAddress'],'1 Fixture St')
        self.assertEqual(node['location']['geo']['latitude'],40.77)
        row=x.make_record(node,{'url':'https://hub.invalid/api','retrieved_at':'2026-11-17T23:00:00+00:00','snapshot':'fixture','sha256':'fixture'},
            {'url':'https://hub.invalid/events/','method':'test','evidence':{}})
        self.assertEqual(row['status'],'canceled');self.assertEqual(row['source_event_id'],raw['url'])
        self.assertEqual(row['latitude'],40.77)

    def test_conflicting_schedule_and_online_attendance_stay_review(self):
        raw=self.event();raw['is_virtual']=True;raw['json_ld']={'startDate':'2027-01-02T12:00:00-05:00','eventAttendanceMode':'https://schema.org/OnlineEventAttendanceMode'}
        node=c.event_nodes({'events':[raw]})[0][0]
        row=x.make_record(node,{'url':'https://hub.invalid/api','retrieved_at':'2026-11-17T23:00:00+00:00','snapshot':'fixture','sha256':'fixture'},
            {'url':'https://hub.invalid/events/','method':'test','evidence':{}})
        self.assertIn('api_jsonld_schedule_conflict',row['review_reasons'])
        self.assertIn('api_explicit_virtual_event',row['review_reasons'])
        self.assertIn('online_or_offsite_attendance_needs_review',row['review_reasons'])
        self.assertTrue(x.d.normalize(row)['facts']['requires_review'])

    def test_route_descriptor_and_page_budget_do_not_limit_event_rows(self):
        api='https://hub.invalid/wp-json/tribe/events/v1/'
        descriptor={'routes':{'/tribe/events/v1/events':{'methods':['GET'],'endpoints':[{'methods':['GET'],'args':{k:{} for k in ['start_date','end_date','page','per_page']}}]}}}
        payload={'events':[dict(self.event(),id=i,url='https://hub.invalid/event/'+str(i)) for i in range(501)],'total_pages':2}
        class Client:
            def get(self,url):
                value=descriptor if url==api else payload
                return json.dumps(value).encode(),{'url':url,'sha256':url,'snapshot':'fixture','retrieved_at':'2026-11-17T23:00:00+00:00'}
        client=Client();pages,issues=c.collect(client,api,{'start_date':'2026-11-17','end_date':'2027-11-17'},page_limit=1)
        self.assertFalse(issues);self.assertEqual(len(client.calendar_nodes[pages[0][1]['sha256']]),501)
        self.assertIsNotNone(client.calendar_diagnostics[0]['next_unfetched_url'])
        self.assertNotIn('calendar_nodes',pages[0][1])
        class Unsupported:
            def get(self,url):return b'{"routes":{}}',{'url':url}
        with self.assertRaisesRegex(ValueError,'document'):c.collect(Unsupported(),api)

    def test_only_real_upcoming_listing_organizer_links_expand(self):
        node=c.event_nodes({'events':[self.event()]})[0][0]
        row={'name':node['name'],'source_url':node['url'],'starts_at':'2099-01-01T12:00:00+00:00','status':'listed','source_jsonld':node,'provenance':[]}
        links=network.organizer_links([row])
        self.assertEqual({r['url'] for r in links},{'https://venue.invalid/','https://organizer.invalid/'})
        self.assertTrue(all(r['method'].startswith('event_first_listing_') for r in links))
        row['status']='canceled';self.assertEqual(network.organizer_links([row]),[])
        row['status']='listed';row['starts_at']='2020-01-01T12:00:00+00:00';self.assertEqual(network.organizer_links([row]),[])

    def test_event_first_arguments_are_bounded(self):
        args=x.arguments(['--event-first']);self.assertEqual(args.max_requests,60);self.assertEqual(args.max_candidates,18)
        self.assertTrue(args.expand_network)
        self.assertTrue(x.arguments([]).event_first)
        self.assertFalse(x.arguments(['--expand-network']).event_first)
        self.assertFalse(x.arguments(['--replay','older-report.json']).event_first)

    def test_normalization_retains_existing_app_category(self):
        node=c.event_nodes({'events':[dict(self.event(),title='Ceramics Workshop')]})[0][0]
        row=x.make_record(node,{'url':'https://hub.invalid/api','retrieved_at':'2026-11-17T23:00:00+00:00','snapshot':'fixture','sha256':'fixture'},
            {'url':'https://hub.invalid/events/','method':'test','evidence':{}})
        self.assertEqual(row['source_categories'],['workshop'])
        self.assertEqual(x.d.normalize(row)['facts']['category'],'workshop')


if __name__=='__main__':unittest.main()
