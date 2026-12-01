import copy
import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
import event_db as d
import venue_resolution as v


class VenueChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary=TemporaryDirectory(dir=d.ROOT)
        cls.addClassCleanup(temporary.cleanup)
        cls.fixture_dir=Path(temporary.name)
        cls.venue={'id':1,'name':'Fixture Brewing','address':'2 Fixture Lane','city':'Fixture','state':'NJ',
            'latitude':40.4976832,'longitude':-74.6275391,'evidence':{},
            'policy':{'calendar_url':'https://brewery.example.invalid/events','calendar_statement':'Programs at the Barn',
                      'relationship':'explicit_brewery_description'}}
        cls.theater={**cls.venue,'name':'Fixture Theater','address':'8 Stage Lane',
            'policy':{'calendar_url':'https://theater.example.invalid/events','calendar_statement':'Upcoming Productions',
                      'relationship':'theater_productions'}}
        cls.raw,cls.ambiguous,cls.puzzle=cls.calendar(cls.venue,[
            ('Book Club Fixture','Meet at the Barn'),('Open Mic Fixture','First location to be announced'),
            ('Puzzle Fixture','Come to the Barn from 7:00 to 9:00 pm'),
        ])
        cls.show,=cls.calendar(cls.theater,[('Theater Fixture','The performance begins at 8 pm')])

    @classmethod
    def calendar(cls,venue,events):
        policy=venue['policy']
        start='2026-12-08T19:00:00-05:00'
        nodes=[{'@type':'Event','name':title,'description':description,'url':f"{policy['calendar_url']}/{index}",
                'startDate':start} for index,(title,description) in enumerate(events)]
        body=(f"<p>{policy['calendar_statement']}</p><script type=\"application/ld+json\">"
              +json.dumps(nodes)+'</script>').encode('utf-8')
        snapshot=cls.fixture_dir/(policy['relationship']+'.html')
        snapshot.write_bytes(body)
        sha=hashlib.sha256(body).hexdigest()
        snapshot.with_suffix('.json').write_text(json.dumps({'url':policy['calendar_url'],'sha256':sha}),encoding='utf-8')
        proof={'snapshot':str(snapshot.relative_to(d.ROOT)),'snapshot_sha256':sha,'retrieved_at':'2026-11-17T00:00:00Z'}
        return [{'name':node['name'],'source_url':node['url'],'source_jsonld':node,'starts_at':start,
                 'date':'2026-12-08','discovered_at':proof['retrieved_at'],'provenance':[proof]} for node in nodes]

    def test_scoped_onsite_and_ambiguous(self):
        self.assertEqual(v.relationship(self.raw,self.venue)[0],'located')
        self.assertEqual(v.relationship(self.ambiguous,self.venue)[0],'review')
        missing=copy.deepcopy(self.raw);missing['provenance']=[]
        self.assertEqual(v.relationship(missing,self.venue)[0],'review')

    def test_conflicts_and_non_activities(self):
        for location in [{'name':'Different venue'}, {'address':{'streetAddress':'99 Other Road'}},
                         {'address':{'addressLocality':'New York'}}, {'geo':{'latitude':1,'longitude':1}}]:
            raw=copy.deepcopy(self.raw);raw['source_jsonld']['location']=location
            self.assertEqual(v.relationship(raw,self.venue)[0],'review')
        raw=copy.deepcopy(self.raw);raw['source_jsonld']['description']='Off-site event at another venue'
        self.assertEqual(v.relationship(raw,self.venue)[0],'review')
        raw['source_jsonld']['name']='Gift Certificates'
        self.assertEqual(v.relationship(raw,self.venue)[0],'rejected')

    def test_theater_time_conflict(self):
        venue=self.theater
        class Connection:
            def execute(self,*args):return self
            def fetchone(self):return venue
        enriched,_=v.enrich_record(Connection(),d.normalize(self.show,d.Evidence()))
        self.assertTrue(enriched['facts']['requires_review'])
        self.assertIn('publisher_visible_time_conflicts_with_structured_time',enriched['facts']['review_reasons'])

    def test_brewery_description_range_conflict(self):
        venue=self.venue
        class Connection:
            def execute(self,*args):return self
            def fetchone(self):return venue
        record=d.normalize(self.puzzle,d.Evidence())
        enriched,_=v.enrich_record(Connection(),record)
        self.assertFalse(enriched['facts']['requires_review'])
        record['facts']['starts_at']='2026-12-08T23:00:00+00:00'
        enriched,_=v.enrich_record(Connection(),record)
        self.assertIn('description_time_range_conflicts_with_calendar_start',enriched['facts']['review_reasons'])


if __name__=='__main__':unittest.main()
