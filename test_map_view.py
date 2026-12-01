import unittest
from urllib.parse import urlsplit,parse_qs
import event_db
from fastapi import HTTPException
from backend.map_view import distance_miles,validate_nearby,map_payload,directions_url


class MapChecks(unittest.TestCase):
    def test_exact_location_grouping_preserves_experiences(self):
        a={'key':'one','latitude':40.7,'longitude':-74.6,'coordinate_verification':'publisher_point',
            'performances':[{'id':'first'},{'id':'second'}]}
        b={**a,'key':'two','performances':[{'id':'third'}]}
        unknown={**a,'key':'unknown','latitude':None,'longitude':None}
        result=map_payload({'items':[a,b,unknown],'total':3,'occurrences':4})
        self.assertEqual(result['marker_count'],1)
        self.assertEqual(result['mapped_experience_count'],2)
        self.assertEqual(len(result['markers'][0]['experiences'][0]['performances']),2)
        self.assertEqual(result['excluded_map_group_keys'],['unknown'])
        self.assertEqual(result['markers'][0]['latitude'],a['latitude'])

    def test_nearby_validation_and_distance(self):
        self.assertIsNone(validate_nearby(None,None,None))
        for values in [(40,None,3),(float('nan'),-74,3),(91,-74,3),(40,-74,0)]:
            with self.assertRaises(HTTPException):validate_nearby(*values)
        self.assertEqual(distance_miles(40,-74,40,-74),0)
        self.assertGreater(distance_miles(40.76729,-74.597766,40.7128,-74.006),20)

    def test_no_key_directions_url(self):
        url=urlsplit(directions_url(40.7,-74.6));query=parse_qs(url.query)
        self.assertEqual((url.scheme,url.netloc,url.path),('https','www.google.com','/maps/dir/'))
        self.assertEqual(query,{'api':['1'],'destination':['40.7,-74.6']})
        self.assertIsNone(directions_url(None,None))


if __name__=='__main__':unittest.main()
