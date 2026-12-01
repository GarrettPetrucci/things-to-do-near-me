import unittest
from unittest.mock import patch
from backend.app import app,group_key,Preferences
from fastapi.testclient import TestClient
from pydantic import ValidationError


class Checks(unittest.TestCase):
    def test_unified_inventory_is_discover_only_and_bypasses_local_pagination(self):
        client=TestClient(app,base_url='http://127.0.0.1')
        for query in ('screen=saved','offset=1'):
            self.assertEqual(client.get('/api/events?unified=true&'+query).status_code,422)
        with patch('backend.app.filtered_groups',return_value={'items':[]}) as groups, patch('backend.app.d.connect'):
            self.assertEqual(client.get('/api/events?unified=true&mode=for_you').status_code,200)
            self.assertTrue(groups.call_args.kwargs['unified'])

    def test_web_origins_match_frontend_and_backend_ports(self):
        client=TestClient(app)
        for host in ('127.0.0.1','localhost'):
            for port,status in ((5173,200),(8010,200),(8000,403)):
                with self.subTest(host=host,port=port):
                    response=client.get('http://127.0.0.1/openapi.json',headers={'Origin':f'http://{host}:{port}'})
                    self.assertEqual(response.status_code,status)

    def test_group_requires_verified_source_identity_and_location(self):
        event={'id':'a','title':'Same name','venue':'Venue','address':'Address'}
        identity={'base_url':'https://mayoarts.org','external_id':'https://mayoarts.org/shows/one/'}
        self.assertEqual(group_key(event,identity),group_key({**event,'id':'b'},identity))
        self.assertNotEqual(group_key(event,identity),group_key(event,{**identity,'external_id':'https://mayoarts.org/shows/two/'}))
        self.assertNotEqual(group_key(event,identity),group_key({**event,'venue':'Other venue'},identity))
        self.assertNotEqual(group_key({**event,'address':None},identity),group_key({**event,'id':'b','address':None},identity))

    def test_somerset_explicit_recurrence_identity(self):
        event={'id':'a','title':'Series','venue':'Venue','address':'Address'}
        a={'base_url':'https://visitsomersetnj.org','external_id':'https://visitsomersetnj.org/event/series/2026-11-20/'}
        b={**a,'external_id':'https://visitsomersetnj.org/event/series/2026-11-21/'}
        self.assertEqual(group_key(event,a),group_key(event,b))

    def test_preferences_reject_nonfinite_coordinates(self):
        with self.assertRaises(ValidationError):Preferences(location='Test',latitude=float('nan'),longitude=0,radius=20)
        with self.assertRaises(ValidationError):Preferences(location='Test',latitude=40,longitude=-74,radius=-1)


if __name__=='__main__':unittest.main()
