import unittest
from unittest.mock import patch
import experience_summaries as s
class SummaryChecks(unittest.TestCase):
 def setUp(self):self.e={'key':'local-key','title':'Judy Collins Farewell','category':'concert','description':'A live concert. Mature content, language. Adults only.','venue':'Mayo Performing Arts Center','city':'Morristown'}
 def selection(self):return {'event_key':'local-key','subject':'Judy Collins','activity':'concert','detail_quotes':[]}
 def test_grounding_and_advisories(self):
  result=s.validate(self.e,self.selection());self.assertIn('Hear Judy Collins perform live',result);self.assertIn('Adults only.',result);self.assertIn('Mature content, language.',result)
 def test_reject_invented_identity_and_details(self):
  for change in ({'event_key':'other'},{'subject':'Special guest'},{'activity':'workshop'},{'detail_quotes':['Tickets cost $50.']}):
   with self.assertRaises(ValueError):s.validate(self.e,{**self.selection(),**change})
 def test_content_versions_only_relevant_facts(self):
  self.assertEqual(s.content_hash(self.e),s.content_hash({**self.e,'distance':1}))
  self.assertNotEqual(s.content_hash(self.e),s.content_hash({**self.e,'description':'Changed facts.'}))
 def test_model_transport_failures(self):
  with patch.object(s.p,'urlopen',side_effect=TimeoutError):
   with self.assertRaises(TimeoutError):s.infer(self.e)
 def test_failed_and_invalid_generation_cache_a_safe_fallback(self):
  from types import SimpleNamespace
  class Memory:
   row=None
   def execute(self,sql,args):
    if sql.startswith('SELECT'):return SimpleNamespace(fetchone=lambda:self.row)
    self.row={'status':args[4],'ai_summary':args[5],'fallback_summary':args[6]};return None
   def commit(self):pass
  for error in (TimeoutError(),s.json.JSONDecodeError('invalid','',0)):
   conn=Memory()
   def fail(e):raise error
   first=s.process(conn,[self.e],fail)[0]
   self.assertIn(first['status'],('unavailable','invalid'));self.assertIn('Adults only.',first['summary'])
   second=s.process(conn,[self.e],lambda e:self.fail('Unexpected regeneration'))[0]
   self.assertTrue(second['cache_hit'])
 def test_title_age_and_stairs_restrictions_survive(self):
  event={**self.e,'title':'Jazz Band (21+)','description':'Make an ornament. Accessibility Notice: This workshop is accessible only by stairs. Booking Required.'}
  summary=s.compose(event,event['title'])
  self.assertIn('21+',summary);self.assertIn('accessible only by stairs.',summary);self.assertIn('Booking Required.',summary)
 def test_reject_shortening_without_context_and_category_conflict(self):
  with self.assertRaises(ValueError):s.validate({**self.e,'title':'Charles Dickens: A Christmas Carol','category':'seasonal','description':None},{'event_key':'local-key','subject':'Charles Dickens','activity':'seasonal','detail_quotes':[]})
  with self.assertRaises(ValueError):s.validate({**self.e,'title':'Nutcracker Ballet','category':'workshop'},{'event_key':'local-key','subject':'Nutcracker','activity':'workshop','detail_quotes':[]})
 def test_next_batch_is_diverse_uncached_and_bounded(self):
  from types import SimpleNamespace
  cached={**self.e,'key':'cached'}
  fresh=[{**self.e,'key':str(i),'title':'Experience '+str(i),'category':c} for i,c in enumerate(['concert','concert','workshop','festival'])]
  class Conn:
   def execute(self,*args):return SimpleNamespace(fetchall=lambda:[{'experience_key':cached['key'],'content_hash':s.content_hash(cached)}])
  selected=s.next_batch(Conn(),[cached,*fresh,{**fresh[0],'key':'same-title-other-id'}],3)
  self.assertEqual(len(selected),3);self.assertEqual(len({e['category'] for e in selected}),3)
  self.assertNotIn('cached',[e['key'] for e in selected])
  expanded=s.next_batch(Conn(),[cached,{**cached,'key':'duplicate-cached-title'},*fresh],20)
  self.assertNotIn('duplicate-cached-title',[e['key'] for e in expanded])
 def test_no_ticketmaster_processing(self):
  with self.assertRaises(ValueError):s.process(None,[{**self.e,'key':'ticketmaster:123'}],lambda e:self.fail('Protected source sent to AI'))
 def test_modest_fallback_contains_no_new_details(self):
  result=s.compose(self.e,self.e['title']);self.assertNotIn('setlist',result);self.assertIn('Morristown',result);self.assertIn('Adults only.',result)
if __name__=='__main__':unittest.main()
