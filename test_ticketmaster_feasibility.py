from datetime import datetime,timedelta,timezone
import io
import json
import unittest
from urllib.error import HTTPError
from unittest.mock import patch
import ticketmaster_feasibility as t


class TicketmasterChecks(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,11,17,12,tzinfo=timezone.utc)
        self.event={'id':'fixture-one','name':'Unusual activity','url':'https://www.ticketmaster.com/fixture/event/one?apikey=not-a-real-key',
            'dates':{'start':{'dateTime':'2026-11-20T20:00:00Z','localDate':'2026-11-20'},'status':{'code':'onsale'}},
            '_embedded':{'venues':[{'id':'venue-fixture','name':'Fixture','city':{'name':'Mendham'},'address':{'line1':'1 Fixture Road'},'location':{'latitude':'40.76729','longitude':'-74.597766'}}]}}
    def record(self,event=None):return t.interpreted(event or self.event,40.76729,-74.597766,self.now,self.now+timedelta(days=90))

    def test_geohash_and_exact_radius_filter(self):
        self.assertEqual(t.geohash(42.6,-5.6,5),'ezs42')
        self.assertEqual(len(t.geohash(40.76729,-74.597766)),9)
        event=self.record();self.assertEqual(event['distance_miles'],0);self.assertFalse(event['review_reasons'])
        self.event['_embedded']['venues'][0]['location']['latitude']='41.8'
        self.assertIn('outside_20_miles',self.record()['review_reasons'])

    def test_unknown_canceled_and_ambiguous_events_are_reviewed(self):
        self.event['dates']['status']['code']='cancelled';self.assertIn('canceled',self.record()['review_reasons'])
        self.event['dates']['start'].pop('dateTime');self.assertIn('exact_start_unavailable',self.record()['review_reasons'])
        self.event['_embedded']['venues']*=2;self.assertIn('ambiguous_or_missing_venue',self.record()['review_reasons'])

    def test_repeated_performances_group_without_losing_dates(self):
        first=self.record();self.event['id']='fixture-two';self.event['dates']['start']['dateTime']='2026-11-21T20:00:00Z'
        second=self.record();self.assertEqual(first['group_key'],second['group_key']);self.assertNotEqual(first['starts_at'],second['starts_at'])

    def test_database_comparison_keeps_fuzzy_matches_uncertain(self):
        event=self.record();row={'id':'old','title':event['title'],'venue':'Fixture','address':None,'city':'Mendham',
            'latitude':40.76729,'longitude':-74.597766,'starts_at':event['starts_at'],'start_date':None,'end_date':None,'experience_type':'scheduled'}
        self.assertEqual(t.match_catalog(event,[row])[0],'existing')
        row['title']='Unusual activity with a guest';self.assertEqual(t.match_catalog(event,[row])[0],'possible_overlap')
        row['title']='Entirely different experience';self.assertEqual(t.match_catalog(event,[row])[0],'unmatched')

    def test_credentials_are_not_in_errors_links_or_serialized_output(self):
        secret='fixture-secret-value'
        fault=json.dumps({'errors':[{'code':'fixture','detail':'bad '+secret+' https://app.ticketmaster.com/?apikey='+secret}]}).encode()
        error=HTTPError('https://app.ticketmaster.com/?apikey='+secret,401,'bad '+secret,{},io.BytesIO(fault))
        client=t.AssessmentClient(secret)
        with patch.object(client.opener,'open',side_effect=error),patch.object(t.time,'sleep'):
            self.assertIsNone(client.page({'page':0}))
        self.assertNotIn(secret,json.dumps(client.requests));self.assertEqual(client.requests[0]['error'],'authentication_rejected')
        self.assertNotIn('https://',json.dumps(client.requests))
        self.assertNotIn('?',t.public_link(self.event['url']))
        self.assertIsNone(t.public_link('https://app.ticketmaster.com/discovery?apikey='+secret))
        safe=t.clean_output({'error':secret,'text':'apikey='+secret},[secret]);self.assertNotIn(secret,json.dumps(safe))

    def test_images_are_metadata_only_and_requests_are_capped(self):
        event={**self.event,'images':[{'url':'https://image.invalid/art.jpg','width':640,'height':360,'ratio':'16_9','fallback':False}]}
        images=t.image_summary([event]);self.assertEqual(images['events_with_image_urls'],1);self.assertEqual(images['image_requests'],0)
        self.assertNotIn('image.invalid',json.dumps(images));self.assertFalse(images['visual_type_verified'])
        client=t.AssessmentClient('fixture-key');client.requests=[{}]*5
        with self.assertRaisesRegex(RuntimeError,'Five-request'):client.page({'page':5})


if __name__=='__main__':unittest.main()
