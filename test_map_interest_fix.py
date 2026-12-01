from datetime import date
import unittest
import event_db as d
from pydantic import ValidationError
from backend.app import Preferences
from backend.recommendations import rank


class InterestFixChecks(unittest.TestCase):
    def preferences(self,values):return Preferences(location='Mendham',latitude=40.76729,longitude=-74.597766,radius=20,interests=values)

    def test_arbitrary_count_normalization_and_duplicates(self):
        values=['  Genshin   Impact  ','genshin impact','NFL','nfl','Wine tasting']+[f'Custom interest {i}' for i in range(40)]
        result=self.preferences(values).interests
        self.assertEqual(result[:3],['Genshin Impact','NFL','Wine tasting'])
        self.assertEqual(len(result),43)
        for bad in [['   '],['x'*121]]:
            with self.assertRaises(ValidationError):self.preferences(bad)

    def test_custom_metadata_matches_and_partial_phrase_does_not(self):
        def item(key,title,description):return {'key':key,'title':title,'description':description,'category':'other','distance':3,
            'performances':[{'start_date':'2026-12-01'}]}
        # Controlled metadata fixtures, not invented catalog events.
        items=[item('genshin','Genshin Impact music','A performance of Genshin Impact music'),
               item('impact','Community Impact','A fundraiser supporting neighborhood projects'),
               item('nfl','NFL watch party','National Football League game'),
               item('wine','Wine tasting','Sample regional wines'),item('other','Art show','Watercolor paintings')]
        for interest,expected in [('Genshin Impact','genshin'),('NFL','nfl'),('Wine tasting','wine')]:
            ranked=rank(items,[interest],[],date(2026,11,17));self.assertEqual(ranked[0]['key'],expected)
            self.assertGreater(ranked[0]['recommendation']['components']['interest'],0)
        ranked=rank(items,['Genshin Impact'],[],date(2026,11,17))
        self.assertEqual(next(i for i in ranked if i['key']=='impact')['recommendation']['components']['interest'],0)
        self.assertTrue(all(i['recommendation']['components']['interest']==0 for i in rank(items,[],[],date(2026,11,17))))


if __name__=='__main__':unittest.main()
