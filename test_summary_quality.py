import unittest
import summary_quality as q
class QualityChecks(unittest.TestCase):
 def setUp(self):self.e={'key':'local','title':'Glass Workshop','description':'Set of 3 clear glass ornaments. Accessible only by stairs. Advance registration is required.','venue':'Venue','category':'workshop'}
 def test_spans_not_full_sentences_and_explicit_quantity(self):
  facts=q.validate_facts(self.e,{'event_key':'local','facts':[{'id':'f1','source':'description','quote':'3 clear glass ornaments'}]})
  result=q.validate_text(self.e,facts,{'event_key':'local','sentences':[{'text':'Create three clear glass ornaments.','fact_ids':['f1']}]})
  self.assertIn('three',result);self.assertIn('Accessible only by stairs.',result)
 def test_hallucinated_names_dates_prices_and_wrong_counts(self):
  facts=[{'id':'f1','quote':'3 clear glass ornaments'}]
  for text in ['Create five clear glass ornaments.','Meet Taylor Swift.','Create ornaments at 10:30.','Create ornaments for $20.']:
   with self.assertRaises(ValueError):q.validate_text(self.e,facts,{'event_key':'local','sentences':[{'text':text,'fact_ids':['f1']}]})
 def test_source_spans_must_be_exact(self):
  with self.assertRaises(ValueError):q.validate_facts(self.e,{'event_key':'local','facts':[{'id':'x','source':'description','quote':'Complimentary wine is included'}]})
 def test_optional_venue_conflict(self):
  e={**self.e,'venue':'Brewery','description':'The market is at Farm. Then make your way to Brewery for a drink.'}
  self.assertTrue(q.findings(e))
  with self.assertRaises(ValueError):q.validate_facts(e,{'event_key':'local','facts':[{'id':'f','source':'description','quote':'make your way to Brewery'}]})
 def test_procedural_location_and_citation_guards(self):
  facts=[{'id':'f1','quote':'Layer designs with fine lines.'}]
  with self.assertRaises(ValueError):q.validate_text(self.e,facts,{'event_key':'local','sentences':[{'text':'Layer fine lines inside ornaments.','fact_ids':['f1']}]})
  with self.assertRaises(ValueError):q.validate_text(self.e,facts,{'event_key':'local','sentences':[{'text':'Create glass ornaments.','fact_ids':['missing']}]})
 def test_writing_prose_and_advisories_are_separate(self):
  facts=[{'id':'f1','quote':'3 clear glass ornaments'}]
  output={'event_key':'local','sentences':[{'text':'Create three clear glass ornaments.','fact_ids':['f1']}]}
  text=q.validate_text(self.e,facts,output,include_notes=False)
  self.assertEqual(text,'Create three clear glass ornaments.')
  self.assertIn('Accessible only by stairs.',q.requirements(self.e))
  with self.assertRaises(ValueError):q.validate_text(self.e,facts,{'event_key':'local','sentences':[{'text':'Attendees can create three clear glass ornaments.','fact_ids':['f1']}]},include_notes=False)
 def test_conflict_is_preserved_without_forced_formal_rewrite(self):
  e={**self.e,'title':'Hayrides','description':'Dates: October 2. Two types of hayrides with spooky ghost stories. Advance registration is required.','start_date':'2026-11-30'}
  facts=[{'id':'f1','quote':'hayrides with spooky ghost stories'}]
  text=q.validate_text(e,facts,{'event_key':'local','sentences':[{'text':'Choose hayrides with spooky ghost stories.','fact_ids':['f1']}]},include_notes=False)
  self.assertTrue(text.startswith('Choose'));self.assertTrue(any('schedule_conflict' in v for v in q.findings(e)))
 def test_published_version_and_schedule_hold(self):
  from types import SimpleNamespace
  import experience_summaries as es
  e={**self.e,'eligible':True,'start_date':'2026-11-30','description':'Dates: October 2. Advance registration is required.','requires_review':False,'review_reasons':[]}
  base={'experience_key':'local','content_hash':es.content_hash(e),'prompt_version':es.VERSION,'status':'accepted','ai_summary':'Old accepted text.','selection':{}}
  candidate={'experience_key':'local','content_hash':q.content_hash(e),'prompt_version':q.VERSION,'status':'rejected','ai_summary':None,'fallback_summary':'Rejected fallback.','selection':{'published':True,'requirements':['Advance registration is required.']}}
  conn=SimpleNamespace(execute=lambda *a:SimpleNamespace(fetchall=lambda:[base,candidate]))
  group={'local':{'key':'local','events':[e]}};es.attach(conn,group)
  self.assertEqual(e['experience_summary'],'Old accepted text.');self.assertFalse(e['eligible']);self.assertIn('source_schedule_conflict',e['review_reasons'])
  candidate.update(status='accepted',ai_summary='New accepted prose.');es.attach(conn,group)
  self.assertEqual(e['experience_summary'],'New accepted prose.');self.assertEqual(e['summary_advisories'],['Advance registration is required.'])
 def test_current_version_hash_includes_schedule(self):
  self.assertNotEqual(q.content_hash({**self.e,'start_date':'2026-12-01'}),q.content_hash({**self.e,'start_date':'2026-12-02'}))
if __name__=='__main__':unittest.main()
