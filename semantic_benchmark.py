"""Frozen real-record evaluation. Reads cached vectors only; no model or provider calls."""
from collections import Counter
from datetime import date
import json
import math
import time
import event_db as d
from backend.recommendations import rank
from backend import semantic as s


def metrics(order, labels):
    grades = {r['key']:r['grade'] for r in labels}
    relevant = sum(g>0 for g in grades.values())
    precision = sum(grades.get(i['key'],0)>0 for i in order[:5])/min(5,len(order))
    ideal = sum((2**g-1)/math.log2(n+2) for n,g in enumerate(sorted(grades.values(),reverse=True)[:5]))
    dcg = sum((2**grades.get(i['key'],0)-1)/math.log2(n+2) for n,i in enumerate(order[:5]))
    return {'precision_at_5':precision,'ndcg_at_5':dcg/ideal if ideal else None,
        'relevant_in_sample':relevant,'top_5_category_count':len({i['category'] for i in order[:5]}),
        'top_5':[{'key':i['key'],'title':i['title'],'grade':grades[i['key']],
            'score':i['recommendation']['score'],'semantic':i['recommendation'].get('semantic')} for i in order[:5]]}


def evaluate():
    frozen = json.loads((d.ROOT/'output/phase3y-input.json').read_text(encoding='utf-8'))
    labels = json.loads((d.ROOT/'output/phase3y-labels.json').read_text(encoding='utf-8'))
    assert labels['input_sha256']==d.digest(frozen),'Frozen evidence changed after labeling'
    cfg = s.settings()
    items = frozen['items'];day = date.fromisoformat(frozen['as_of'])
    results = []
    with d.connect() as conn:
        for profile in labels['profiles']:
            vectors, queries = s.context(conn,items,profile['interests'],[],cfg)
            assert len(vectors)==len(items) and len(queries)==len(profile['interests']),'Finish only the bounded embedding batch first'
            methods = {};orders = {}
            for name,callback in (
                ('baseline',lambda:rank(items,profile['interests'],[],day)),
                ('semantic',lambda:s.hybrid(items,profile['interests'],[],vectors,queries,cfg,day,semantic_only=True)),
                ('hybrid',lambda:s.hybrid(items,profile['interests'],[],vectors,queries,cfg,day))):
                start=time.perf_counter();order=callback();duration=(time.perf_counter()-start)*1000
                orders[name]=order
                methods[name]={**metrics(order,profile['labels']),'ranking_ms':round(duration,3)}
            lexical_misses = []
            semantic_misses = []
            grades={r['key']:r['grade'] for r in profile['labels']}
            baseline_by={i['key']:i for i in orders['baseline']}
            for n,item in enumerate(orders['hybrid'][:5]):
                if grades[item['key']] and not baseline_by[item['key']]['recommendation']['components']['interest']:
                    lexical_misses.append({'title':item['title'],'key':item['key'],'hybrid_rank':n+1,
                        'baseline_rank':next(n+1 for n,i in enumerate(orders['baseline']) if i['key']==item['key'])})
            for n,item in enumerate(orders['semantic'][:5]):
                if grades[item['key']] and not baseline_by[item['key']]['recommendation']['components']['interest']:
                    semantic_misses.append({'title':item['title'],'key':item['key'],'semantic_rank':n+1,
                        'baseline_rank':next(n+1 for n,i in enumerate(orders['baseline']) if i['key']==item['key'])})
            results.append({'profile':profile['interest'],'rubric':profile['rubric'],'methods':methods,
                'relevant_without_keyword_interest_signal':lexical_misses,
                'semantic_relevant_without_keyword_interest_signal':semantic_misses})
    aggregate={}
    for method in ('baseline','semantic','hybrid'):
        values=[r['methods'][method] for r in results]
        positive=[v for v in values if v['relevant_in_sample']>0]
        aggregate[method]={'macro_precision_at_5':sum(v['precision_at_5'] for v in values)/len(values),
            'positive_profile_precision_at_5':sum(v['precision_at_5'] for v in positive)/len(positive),
            'positive_profile_ndcg_at_5':sum(v['ndcg_at_5'] for v in positive)/len(positive),
            'mean_top_5_categories':sum(v['top_5_category_count'] for v in values)/len(values),
            'mean_rank_ms':sum(v['ranking_ms'] for v in values)/len(values)}
    a,b=aggregate['baseline'],aggregate['hybrid']
    improved=(b['macro_precision_at_5']>a['macro_precision_at_5'] and
        b['positive_profile_ndcg_at_5']>a['positive_profile_ndcg_at_5'])
    result={'experiences':len(items),'profiles':len(results),'pair_labels':len(items)*len(results),
        'label_method':labels['method'],'labels_sha256':d.digest(labels),'input_sha256':d.digest(frozen),
        'parameters':cfg,'parameters_chosen_before_inference':True,'aggregate':aggregate,'profiles_detail':results,
        'hybrid_improves_benchmark':improved,
        'gate':'Enable only if macro Precision@5 AND positive-profile graded nDCG@5 improve; no inference or label retuning in this evaluation.',
        'limitations':['Small single-engineer labels, no user satisfaction study or independent holdout.',
            'Cold-start example profiles are simulated; saved user interests remain unchanged.',
            'No video-game/anime, NFL, escape-room or wine-tasting inventory in this sample.',
            'Two Kringle listings have distinct source descriptions and remain separate catalog groups; no identity merge performed.',
            'Pure semantic ties are deterministically ordered, not claimed relevant when all labels are zero.']}
    d.write(d.ROOT/'output/phase3y-benchmark.json',result)
    return result


if __name__=='__main__':
    result=evaluate();print(d.dump({k:v for k,v in result.items() if k not in ('profiles_detail','parameters')}))
