"""Deterministic, explainable metadata baseline. No network, models, or catalog writes."""
from collections import Counter
from datetime import date,datetime,timezone
from functools import lru_cache
from html import unescape
import math
import re

VERSION='metadata-v1'
STOP=set('the a an and or to of for in on at with is are be by this that it our your you us from as we will can all event events ticket tickets admission registration register information please more visit pm am www com org http https price cost'.split())
ALIASES={
    'concert':'concert music band orchestra jazz rock acoustic live',
    'comedy':'comedy comedian standup improv funny',
    'musical':'musical broadway theater theatre ballet',
    'workshop':'workshop class craft create making hands learning',
    'festival':'festival fair market celebration',
    'exhibition':'exhibition exhibit museum gallery art',
    'seasonal':'seasonal holiday christmas winter autumn summer',
    'gaming':'gaming game arcade esports videogame',
}


@lru_cache(maxsize=4096)
def terms(title,description):
    def tokenize(text):
        words=re.findall(r'[a-z0-9]{3,}',unescape(re.sub(r'<[^>]+>',' ',str(text or ''))).casefold())
        return [w[:-1] if len(w)>4 and w.endswith('s') and not w.endswith('ss') else w for w in words if w not in STOP]
    result=Counter(tokenize(str(description or '')[:12000]))
    result=Counter({k:min(v,2) for k,v in result.items()})
    result.update({k:3*v for k,v in Counter(tokenize(title)).items()})
    return dict(result)


def cosine(a,b,idf):
    aa={k:v*idf.get(k,1) for k,v in a.items()};bb={k:v*idf.get(k,1) for k,v in b.items()}
    denom=math.sqrt(sum(v*v for v in aa.values())*sum(v*v for v in bb.values()))
    return sum(v*bb.get(k,0) for k,v in aa.items())/denom if denom else 0


def chronological(item):
    p=item['performances'][0]
    return str(p.get('starts_at') or p.get('start_date') or ''),item['key']


def rank(items,interests,feedback,as_of=None,*,diversify_results=True):
    """Return every already-qualified item. Feedback is current group state, not audit counts."""
    as_of=as_of or datetime.now(timezone.utc).date()
    documents={item['key']:terms(item['title'],item.get('description')) for item in items}
    for f in feedback:documents.setdefault(f['key'],terms(f['title'],f.get('description')))
    df=Counter(word for doc in documents.values() for word in doc)
    idf={word:1+math.log((1+len(documents))/(1+n)) for word,n in df.items()}
    positive=[f for f in feedback if f.get('saved') and not f.get('hidden')]
    negative=[f for f in feedback if f.get('hidden')]
    choices=list(dict.fromkeys(i.casefold().strip() for i in interests if i.strip()))
    scored=[]
    for item in items:
        doc=documents[item['key']];reasons=[];matches=[]
        for interest in choices:
            query=terms(interest+' '+ALIASES.get(interest,''),'')
            if interest in ALIASES:
                overlap=len(set(query)&set(doc))/max(1,min(3,len(query)))
            else:
                # Custom phrases require every meaningful keyword; "impact" alone is not Genshin Impact.
                metadata=set(doc)|set(terms(item.get('category') or '',''))
                overlap=1 if query and set(query)<=metadata else 0
            exact=item.get('category')==interest
            value=min(1,overlap+(0.3 if exact else 0))
            if value:matches.append((value,interest))
        interest_score=32*max((v for v,_ in matches),default=0)+12*int(item.get('category') in choices)
        if matches:reasons.append('Matches your interest in '+max(matches)[1])
        def similarity(signals):
            values=[cosine(doc,documents[f['key']],idf) for f in signals if f['key']!=item['key']]
            best=max(values,default=0)
            # One generic shared word does not establish an event-level taste preference.
            return best if best>=0.12 else 0
        liked=similarity(positive);disliked=similarity(negative)
        pos=12*liked*len(positive)/(len(positive)+5)
        neg=9*disliked*len(negative)/(len(negative)+5)
        if pos>0.4:reasons.append('Shares details with activities you saved')
        first=item['performances'][0]
        value=first.get('starts_at') or first.get('start_date')
        day=value.date() if isinstance(value,datetime) else value if isinstance(value,date) else date.fromisoformat(str(value)[:10]) if value else as_of
        days=max(0,(day-as_of).days)
        upcoming=3/(1+days/30)
        geo=3/(1+float(item.get('distance') or 0)/10)
        if not reasons:reasons.append('Upcoming within your selected area')
        scored.append({**item,'recommendation':{'score':round(interest_score+pos-neg+upcoming+geo,6),
            'why':reasons[:2],'components':{'interest':interest_score,'saved_similarity':pos,'hidden_similarity_penalty':neg,
                'upcoming':upcoming,'geographic':geo},'method':VERSION}})
    return diversify(scored) if diversify_results else scored


def diversify(scored,interest_diversity=False):
    """Shared bounded variety/exploration; baseline behavior is unchanged."""
    remaining=sorted(scored,key=lambda i:(-i['recommendation']['score'],chronological(i)))
    result=[]
    while remaining:
        recent=Counter(i.get('category') or 'other' for i in result[-4:])
        interest_counts=Counter(i['recommendation'].get('semantic',{}).get('interest') for i in result[-4:])
        def adjusted(i):
            repeat=interest_counts[i['recommendation'].get('semantic',{}).get('interest')] if interest_diversity and i['recommendation'].get('semantic',{}).get('interest') else 0
            return i['recommendation']['score']-min(3,recent[i.get('category') or 'other'])*1.5-min(3,repeat)*.75
        pick=min(remaining,key=lambda i:(-adjusted(i),chronological(i)))
        # A bounded exploration slot; never jump more than six score points below the best remaining option.
        if len(result)%7==6:
            options=[i for i in remaining if not recent[i.get('category') or 'other'] and
                     i['recommendation']['score']>=remaining[0]['recommendation']['score']-6]
            if options:
                pick=options[0]
                pick['recommendation']['why']=pick['recommendation']['why'][:1]+['A different kind of activity to explore']
        result.append(pick);remaining.remove(pick)
    return result
