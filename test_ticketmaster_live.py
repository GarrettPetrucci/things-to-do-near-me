import copy
from datetime import datetime,timedelta,timezone
import json
import unittest
from unittest.mock import patch
import event_db as d
from fastapi.testclient import TestClient
from backend.app import app
from backend import ticketmaster_live as live


CFG={'TTDN_TICKETMASTER_ENABLED':'0','TTDN_TICKETMASTER_DEV_PREVIEW':'1','TICKETMASTER_API_KEY':'fixture-private-key',
    'EVENT_ORIGIN_LAT':'40.76729','EVENT_ORIGIN_LON':'-74.597766','EVENT_RADIUS_MILES':'20'}
PREFERENCES={'latitude':40.76729,'longitude':-74.597766,'radius':20,'interests':['musical']}


def fixture(identifier='one',attraction='same-show',days=2):
    start=(datetime.now(timezone.utc)+timedelta(days=days)).replace(microsecond=0)
    return {'id':identifier,'name':'Fixture show','url':'https://www.ticketmaster.com/event/'+identifier+'?apikey=fixture-private-key',
        'dates':{'start':{'dateTime':start.isoformat(),'localDate':start.date().isoformat()},'timezone':'America/New_York','status':{'code':'onsale'}},
        'classifications':[{'segment':{'name':'Arts & Theatre'},'genre':{'name':'Theatre'}}],
        'images':[{'url':'https://image.invalid/private-art.jpg'}],
        '_embedded':{'attractions':[{'id':attraction,'images':[{'url':'https://image.invalid/artist.jpg'}]}],
            'venues':[{'id':'venue-one','name':'Fixture venue','city':{'name':'Mendham'},'address':{'line1':'1 Fixture Road'},'location':{'latitude':'40.76729','longitude':'-74.597766'}}]}}


class FakeClient:
    events=[fixture(),fixture('two',days=3),fixture('three','different-show',days=4)]
    last_params=None
    failure=False
    partial=False
    def __init__(self,*args,**kwargs):self.requests=[]
    def page(self,params):
        type(self).last_params=params
        if self.failure or self.partial and params['page']==1:self.requests.append({'status':401,'error':'authentication_rejected'});return None
        self.requests.append({'status':200})
        return {'page':{'totalElements':len(self.events),'totalPages':2 if self.partial else 1},'_embedded':{'events':copy.deepcopy(self.events)}}


class LiveChecks(unittest.TestCase):
    def setUp(self):
        self.service=live.LiveService();self.service.client_factory=FakeClient
        self.patchers=[patch.object(live,'read_preferences',return_value=PREFERENCES),patch.object(d,'config',return_value=CFG),patch.object(live,'read_catalog',return_value=[]),patch.object(live,'service',self.service)]
        for p in self.patchers:p.start();self.addCleanup(p.stop)
        self.client=TestClient(app,base_url='http://127.0.0.1',headers={'Origin':'http://127.0.0.1:5173'})
        self.addCleanup(self.client.close)

    def test_live_metadata_uses_existing_ranker_without_filtering_low_scores(self):
        reply=self.client.post('/api/ticketmaster/search',json={})
        self.assertEqual(reply.status_code,200)
        self.assertEqual(reply.json()['total'],2)
        self.assertTrue(all(e['recommendation']['method']=='metadata-v1' for e in reply.json()['items']))

    def test_keyword_filter_is_applied_to_normalized_source_facts(self):
        reply=self.client.post('/api/ticketmaster/search',json={'q':'absent phrase'})
        self.assertEqual(reply.status_code,200)
        self.assertEqual(reply.json()['total'],0)
        self.assertEqual(reply.json()['excluded_or_review_reasons']['different_selected_keyword'],3)

    def test_default_flag_off_and_no_api_or_database_call(self):
        with patch.object(d,'config',return_value={}),patch.object(live,'read_catalog') as database,patch.object(self.service,'client_factory') as remote:
            status=self.client.get('/api/ticketmaster/status');self.assertFalse(status.json()['available'])
            reply=self.client.post('/api/ticketmaster/search',json={});self.assertEqual(reply.status_code,403)
            self.assertIn('no-store',reply.headers['cache-control']);database.assert_not_called();remote.assert_not_called()
        with patch.object(d,'config',return_value={**CFG,'TTDN_TICKETMASTER_ENABLED':'1'}):
            self.assertFalse(self.client.get('/api/ticketmaster/status').json()['public_enabled'])
            self.assertEqual(self.client.post('/api/ticketmaster/search',json={}).status_code,403)

    def test_live_read_model_groups_with_identity_and_contains_no_images_or_key(self):
        reply=self.client.post('/api/ticketmaster/search',json={});self.assertEqual(reply.status_code,200)
        data=reply.json();self.assertTrue(data['developer_preview']);self.assertEqual(data['total'],2);self.assertEqual(data['occurrences'],3)
        self.assertTrue(all(e['key'].startswith('ticketmaster:') and e['image'] is None and not any(e['capabilities'].values()) for e in data['items']))
        self.assertEqual(sorted(len(e['performances']) for e in data['items']),[1,2])
        self.assertNotIn('fixture-private-key',reply.text);self.assertNotIn('image.invalid',reply.text);self.assertNotIn('apikey=',reply.text)
        self.assertIn('no-store',reply.headers['cache-control']);self.assertEqual(data['server_cache'],'none')
        self.assertEqual(FakeClient.last_params['radius'],20);self.assertEqual(len(FakeClient.last_params['geoPoint']),9)

    def test_radius_classification_and_selected_map_bounds_are_not_expanded(self):
        event=fixture();event['_embedded']['venues'][0]['location']['latitude']='40.8'
        with patch.object(FakeClient,'events',[event]):
            data=self.service.search(live.Search(radius=1,classification='Unfamiliar activity'))
            self.assertEqual(data['occurrences'],0);self.assertEqual(FakeClient.last_params['radius'],1)
            self.assertEqual(FakeClient.last_params['classificationName'],'Unfamiliar activity')
            self.assertIn('outside_1_miles',data['excluded_or_review_reasons'])
            another=live.LiveService();another.client_factory=FakeClient
            data=another.search(live.Search(radius=20,near_lat=40.76729,near_lon=-74.597766,near_radius=1))
            self.assertEqual(data['occurrences'],0);self.assertIn('outside_selected_map_area',data['excluded_or_review_reasons'])

    def test_errors_and_cooldown_do_not_crash_main_app(self):
        with patch.object(FakeClient,'failure',True):
            reply=self.client.post('/api/ticketmaster/search',json={});self.assertEqual(reply.status_code,503)
            self.assertNotIn('fixture-private-key',reply.text)
        reply=self.client.post('/api/ticketmaster/search',json={});self.assertEqual(reply.status_code,429)
        self.assertIn('Retry-After',reply.headers)

    def test_fractional_radius_uses_integer_envelope_and_exact_local_filter(self):
        event=fixture();event['_embedded']['venues'][0]['location']['latitude']='40.8'
        with patch.object(FakeClient,'events',[event]):
            result=self.service.search(live.Search(radius=2.1))
        self.assertEqual(FakeClient.last_params['radius'],3);self.assertIsInstance(FakeClient.last_params['radius'],int)
        self.assertEqual(result['radius'],2.1);self.assertEqual(result['total'],0)
        self.assertIn('outside_2.1_miles',result['excluded_or_review_reasons'])

    def test_partial_results_are_explicit_and_never_reported_complete(self):
        with patch.object(FakeClient,'partial',True):
            result=self.service.search(live.Search());self.assertFalse(result['complete']);self.assertIsNotNone(result['notice']);self.assertEqual(result['api_requests'],2)

    def test_missing_time_canceled_and_offsite_results_stay_out(self):
        one=fixture();one['dates']['status']['code']='cancelled'
        two=fixture('two');two['dates']['start'].pop('dateTime');two['dates']['start']['timeTBA']=True
        three=fixture('three');three['_embedded']['venues'][0]['location']['latitude']='42'
        with patch.object(FakeClient,'events',[one,two,three]):
            data=self.service.search(live.Search());self.assertEqual(data['total'],0)
            self.assertIn('canceled',data['excluded_or_review_reasons']);self.assertIn('exact_start_unavailable',data['excluded_or_review_reasons'])

    def test_overlap_is_annotated_without_overwriting_catalog(self):
        event=fixture();start=d.timestamp(event['dates']['start']['dateTime'])
        row={'id':'catalog-id','title':event['name'],'venue':'Fixture venue','address':'1 Fixture Road','city':'Mendham','latitude':40.76729,'longitude':-74.597766,'starts_at':start,'start_date':start.date(),'end_date':None,'experience_type':'scheduled'}
        with patch.object(live,'read_catalog',return_value=[row]),patch.object(FakeClient,'events',[event]):
            result=self.service.search(live.Search());self.assertEqual(result['items'][0]['catalog_overlap'],'existing')
            self.assertEqual(result['items'][0]['matched_catalog_ids'],['catalog-id'])

    def test_origin_guard_and_invalid_scope_make_no_source_requests(self):
        self.assertEqual(self.client.post('/api/ticketmaster/search',json={'latitude':40}).status_code,422)
        self.assertEqual(self.client.post('/api/ticketmaster/search',json={},headers={'Origin':'https://elsewhere.invalid'}).status_code,403)

    def test_selected_origin_replaces_default_without_nj_leakage(self):
        local=fixture('alternate-region');venue=local['_embedded']['venues'][0]
        venue['location']={'latitude':'40.009376','longitude':'-75.133346'}
        venue['city']={'name':'Philadelphia'}
        selected={**PREFERENCES,'latitude':40.009376,'longitude':-75.133346,'radius':10}
        with patch.object(live,'read_preferences',return_value=selected),patch.object(FakeClient,'events',[local,fixture('old-region')]):
            rejected=self.client.post('/api/ticketmaster/search',json={'latitude':40.76729,'longitude':-74.597766,'radius':20})
            self.assertEqual(rejected.status_code,409)
            self.assertEqual(self.service.next_allowed,0)
            reply=self.client.post('/api/ticketmaster/search',json={'latitude':40.009376,'longitude':-75.133346})
        self.assertEqual(reply.status_code,200);data=reply.json()
        self.assertEqual(data['origin_coordinates'],{'latitude':40.009376,'longitude':-75.133346})
        self.assertEqual(data['total'],1);self.assertEqual(data['occurrences'],1)
        self.assertEqual(FakeClient.last_params['geoPoint'],live.tm.geohash(40.009376,-75.133346))
        self.assertEqual(FakeClient.last_params['radius'],10)
        self.assertEqual(data['excluded_or_review_reasons']['outside_10_miles'],1)
        self.assertFalse(live.feature_status()['public_enabled'])


if __name__=='__main__':unittest.main()
