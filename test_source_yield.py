import copy
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import dynamic_discovery as x
import source_network as n
import event_db as d


class SourceYieldChecks(unittest.TestCase):
    def test_activity_evidence_outweighs_professional_address(self):
        activity={'url':'https://new-activity.invalid/','name':'Unfamiliar public workshops','category':'other',
            'place':{'precision':'mapped_node','tags':{'description':'classes and workshops'}}}
        office={'url':'https://professional.invalid/','name':'Insurance office','category':'office:insurance',
            'place':{'precision':'mapped_node','tags':{'office':'insurance','addr:housenumber':'1','addr:street':'Main','addr:city':'Mendham','addr:state':'NJ','addr:postcode':'07945'}}}
        ranked=n.rank_candidates([office,activity])
        self.assertEqual(ranked[0]['url'],activity['url']);self.assertEqual(len(ranked),2)
        self.assertFalse(ranked[0]['priority']['verified_location'])

    def test_measured_yield_and_stable_unknown_type_order(self):
        a={'url':'https://a.invalid','name':'New kind of activity','category':'unfamiliar'}
        b={'url':'https://b.invalid','name':'New kind of activity','category':'unfamiliar','yield':{'events_confirmed_nearby':4,'distinct_accepted_experiences':2,'events_accepted':4}}
        self.assertEqual(n.rank_candidates([a,b])[0]['url'],b['url'])
        zero=copy.deepcopy(b);zero['yield']={'events_accepted':0}
        self.assertLess(n.priority(zero)['score'],n.priority(a)['score'])
        self.assertEqual([c['url'] for c in n.rank_candidates([a,zero])],[c['url'] for c in n.rank_candidates([zero,a])])

    def test_deferred_mode_never_uses_geography_or_network_frontier(self):
        args=x.arguments(['--deferred-only','--max-candidates','12','--max-requests','60'])
        self.assertTrue(args.expand_network)
        with patch.object(n,'deferred_plan',return_value=([],None)) as deferred,patch.object(x,'event_first',side_effect=AssertionError('new source expansion')):
            self.assertEqual(x.create_plan(None,None,args,{}),([],None));deferred.assert_called_once()

    def test_yield_zero_and_unknown_locations_are_not_acceptances(self):
        class Conn:
            def execute(self,*a):return self
            def fetchall(self):return [{'id':'fixture','eligible':True,'latitude':None,'longitude':None,'requires_review':False,'review_reasons':[],'category':'new_type'}]
        with patch('backend.app.catalog',return_value={'g':{'events':[{'id':'fixture'}]}}):
            result=n.measure_yield(Conn(),{'fixture'},{'event_candidates':1},[],40.76729,-74.597766,20)
        self.assertEqual(result['events_accepted'],0);self.assertEqual(result['events_requiring_review'],1)
        self.assertEqual(result['distinct_stored_experiences'],1);self.assertEqual(result['distinct_nearby_experiences'],0)
        self.assertEqual(n.measure_yield(None,set(),{},['access failed'],0,0,20)['unique_event_records_stored'],0)


if __name__=='__main__':unittest.main()
