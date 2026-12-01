"""Local, content-addressed embeddings. Feed reads never generate vectors."""
from collections import Counter
from functools import lru_cache
from html import unescape
import json
import math
import os
import re
from threading import Lock
import time
from urllib.request import Request, urlopen
import event_db as d

MODEL = 'qwen3-embedding:0.6b'
VERSION = 'semantic-input-v1'
METHOD = 'hybrid-semantic-v1'
DIMENSIONS = 1024
MAX_BATCH = 40
INSTRUCTION = 'Given a personal activity interest, retrieve local experiences that genuinely match it.'
CONFIG = d.ROOT / 'config/semantic-recommendations.json'
INTEREST_LOCK = Lock()


def settings():
    cfg = json.loads(CONFIG.read_text(encoding='utf-8'))
    if os.environ.get('TTDN_SEMANTIC_ENABLED') is not None:
        cfg['enabled'] = os.environ['TTDN_SEMANTIC_ENABLED'].lower() in ('1', 'true', 'yes')
    if (cfg['model'] != MODEL or not re.fullmatch(r'[a-f0-9]{64}', cfg['model_digest'])
        or not 0 <= cfg['semantic_weight'] <= 20
        or not 0 <= cfg['similarity_floor'] < cfg['similarity_ceiling'] <= 1
        or not cfg['similarity_floor'] <= cfg['explanation_threshold'] <= 1):
        raise ValueError('Invalid pinned local semantic configuration')
    return cfg


def permitted(item):
    # Also reject protected content at the cache boundary, not just in the caller.
    return not (item.get('temporary') or item.get('provider') == 'ticketmaster'
        or str(item.get('key', '')).lower().startswith('ticketmaster')
        or 'ticketmaster' in json.dumps([item.get('sources', []),
            [p.get('sources',[]) for p in item.get('performances',[])]], default=str).lower())


def clean(text):
    return ' '.join(unescape(re.sub(r'<[^>]*>', ' ', str(text or ''))).split())


@lru_cache(maxsize=2048)
def document(title, category, description, summary):
    # Preserve exact source words, omit long biographies and generic sales sentences.
    sentences = re.split(r'(?<=[.!?])\s+', clean(description))
    useful = [s for s in sentences if not re.search(
        r'\b(million records|platinum albums|gold albums|greatest singers|top-selling|buy tickets|'
        r'parking information|all rights reserved|privacy policy)\b', s, re.I)]
    parts = ['Title: ' + clean(title), 'Category: ' + clean(category)]
    if summary:
        parts.append('Experience: ' + clean(summary)[:900])
    if useful:
        parts.append('Source description: ' + ' '.join(useful)[:2200])
    return '\n'.join(parts)


def event_text(item):
    if not permitted(item):
        raise ValueError('Temporary/Ticketmaster content is excluded from semantic processing')
    summary = item.get('experience_summary') if (item.get('summary_version') == 'experience-v3'
        and item.get('summary_status') == 'accepted') else ''
    return document(item['title'], item.get('category'), item.get('description'), summary)


def interests(values):
    return list(dict.fromkeys(clean(v).casefold() for v in values if clean(v)))


def interest_text(value):
    return 'Instruct: ' + INSTRUCTION + '\nQuery: ' + clean(value).casefold()


def content_hash(text):
    return d.digest(text)


def source_hash(item):
    return d.digest({k:item.get(k) for k in ('title','category','description',
        'experience_summary','summary_version','summary_status')})


def normalize(vector):
    if (not isinstance(vector, list) or len(vector) != DIMENSIONS
        or any(isinstance(x, bool) or not isinstance(x, (float, int)) or not math.isfinite(x) for x in vector)):
        raise ValueError('Invalid local embedding dimensions/values')
    length = math.sqrt(sum(x*x for x in vector))
    if not length:
        raise ValueError('Zero embedding')
    return [float(x)/length for x in vector]


def similarity(a, b):
    if len(a) != len(b):
        raise ValueError('Embedding dimension mismatch')
    return max(-1., min(1., sum(x*y for x, y in zip(a, b))))


class LocalUnavailable(Exception):
    pass


class Ollama:
    """Fixed loopback transport. Only /api/embed does inference; never auto-pulls."""
    def __init__(self):
        self.checked = 0
        self.digest = None
        self.error = 'Local embedding model has not been checked'
        self.lock = Lock()
        self.inference_calls = 0

    def model(self, force=False):
        with self.lock:
            if force or time.monotonic() - self.checked > (30 if self.digest else 5):
                self.digest = None
                try:
                    with urlopen('http://127.0.0.1:11434/api/tags', timeout=.35) as response:
                        models = json.load(response)['models']
                    self.digest = next((m['digest'] for m in models if m['name'] == MODEL), None)
                    self.error = 'Approved local embedding model is not installed'
                except Exception:
                    self.error = 'Local Ollama API unavailable; using metadata ranking'
                self.checked = time.monotonic()
            if not self.digest:
                raise LocalUnavailable(self.error)
            return self.digest

    def embed(self, texts, digest):
        if not 1 <= len(texts) <= 8 or self.model() != digest:
            raise LocalUnavailable('Embedding batch or pinned model revision mismatch')
        request = Request('http://127.0.0.1:11434/api/embed',
            data=json.dumps({'model': MODEL, 'input': texts, 'truncate': False,
                             'keep_alive': '5m'}).encode(), headers={'Content-Type': 'application/json'})
        self.inference_calls += 1
        try:
            with urlopen(request, timeout=90) as response:
                result = json.load(response)
            if result.get('model') != MODEL or len(result['embeddings']) != len(texts):
                raise ValueError('Unexpected embedding response')
            vectors = [normalize(v) for v in result['embeddings']]
            if self.model(force=True) != digest:
                raise ValueError('Model revision changed during inference')
            return vectors
        except Exception as exc:
            raise LocalUnavailable('Local embedding inference failed; no vectors saved for this batch') from exc


client = Ollama()


def vector_rows(conn, cfg, kind, hashes):
    if not hashes:
        return {}
    rows = conn.execute('''SELECT content_hash,embedding FROM semantic_vectors
        WHERE model=%s AND model_digest=%s AND input_version=%s AND kind=%s
        AND content_hash=ANY(%s)''', (MODEL, cfg['model_digest'], VERSION, kind, list(hashes))).fetchall()
    return {r['content_hash']: normalize(r['embedding']) for r in rows}


def ensure_vectors(conn, cfg, kind, texts, transport=None):
    transport = transport or client
    unique = {content_hash(text): text for text in texts}
    cached = vector_rows(conn, cfg, kind, unique)
    missing = [(h, text) for h, text in unique.items() if h not in cached]
    calls = writes = 0
    for n in range(0, len(missing), 8):
        batch = missing[n:n+8]
        vectors = transport.embed([text for _, text in batch], cfg['model_digest'])
        calls += 1
        for (h, text), vector in zip(batch, vectors):
            writes += conn.execute('''INSERT INTO semantic_vectors
                (model,model_digest,input_version,kind,content_hash,input_text,embedding)
                VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
                (MODEL, cfg['model_digest'], VERSION, kind, h, text, vector)).rowcount
        conn.commit()
    return {'unique_inputs': len(unique), 'cache_hits': len(cached),
            'inference_calls': calls, 'vector_writes': writes}


def process_events(conn, items, cfg, transport=None):
    transport = transport or client
    if len(items) > MAX_BATCH:
        raise ValueError('At most 40 local experiences per explicit batch')
    texts = [event_text(item) for item in items]  # Reject protected inputs BEFORE any writes/inference.
    if transport.model(force=True) != cfg['model_digest']:
        raise LocalUnavailable('Installed embedding revision differs from pinned configuration')
    stats = ensure_vectors(conn, cfg, 'event', texts, transport)
    writes = 0
    for item, text in zip(items, texts):
        ids = sorted({str(p['id']) for p in item['performances']})
        writes += conn.execute('''INSERT INTO semantic_event_bindings
            (experience_key,model,model_digest,input_version,content_hash,source_hash,event_ids)
            VALUES(%s,%s,%s,%s,%s,%s,%s::uuid[]) ON CONFLICT(experience_key,model,model_digest,input_version)
            DO UPDATE SET content_hash=excluded.content_hash,source_hash=excluded.source_hash,event_ids=excluded.event_ids,updated_at=now()
            WHERE semantic_event_bindings.content_hash IS DISTINCT FROM excluded.content_hash
               OR semantic_event_bindings.source_hash IS DISTINCT FROM excluded.source_hash
               OR semantic_event_bindings.event_ids IS DISTINCT FROM excluded.event_ids''',
            (item['key'], MODEL, cfg['model_digest'], VERSION, content_hash(text), source_hash(item), ids)).rowcount
    conn.commit()
    return {**stats, 'experiences': len(items), 'binding_writes': writes}


def prepare_interests(values):
    """Only explicit changed interests, after the profile response; no event inference."""
    try:
        cfg = settings()
        if not cfg['enabled'] or not values:
            return {'status': 'disabled_or_empty'}
        # Keep arbitrary custom-interest counts; each inference request still holds at most 8 inputs.
        # Only this explicit preference list is processed, never additional catalog events.
        queries = [interest_text(v) for v in interests(values)]
        with INTEREST_LOCK, d.connect() as conn:
            if client.model(force=True) != cfg['model_digest']:
                raise LocalUnavailable('Pinned embedding model revision mismatch')
            return {'status': 'ready', **ensure_vectors(conn, cfg, 'interest', queries)}
    except Exception:
        return {'status': 'unavailable', 'diagnostic': 'Interest embeddings unavailable; metadata ranking retained'}


def context(conn, items, choices, feedback, cfg):
    candidates = [i for i in [*items, *feedback] if permitted(i)]
    hashes = {i['key']: content_hash(event_text(i)) for i in candidates}
    sources = {i['key']: source_hash(i) for i in candidates}
    bindings = conn.execute('''SELECT experience_key,content_hash,source_hash FROM semantic_event_bindings
        WHERE model=%s AND model_digest=%s AND input_version=%s AND experience_key=ANY(%s)''',
        (MODEL, cfg['model_digest'], VERSION, list(hashes))).fetchall()
    matched = {r['experience_key']: r['content_hash'] for r in bindings
               if hashes.get(r['experience_key']) == r['content_hash'] and sources.get(r['experience_key']) == r['source_hash']}
    vectors = vector_rows(conn, cfg, 'event', set(matched.values()))
    queries = {v: content_hash(interest_text(v)) for v in interests(choices)}
    query_vectors = vector_rows(conn, cfg, 'interest', queries.values())
    return ({key: vectors[h] for key, h in matched.items() if h in vectors},
            {v: query_vectors[h] for v, h in queries.items() if h in query_vectors})


def hybrid(items, choices, feedback, vectors, query_vectors, cfg, as_of=None, semantic_only=False):
    from backend.recommendations import rank, diversify
    base = rank(items, choices, feedback, as_of)
    positive = [f for f in feedback if f.get('saved') and not f.get('hidden')]
    negative = [f for f in feedback if f.get('hidden')]
    def scale(value):
        return max(0., min(1., (value-cfg['similarity_floor']) /
                            (cfg['similarity_ceiling']-cfg['similarity_floor'])))
    scored = []
    for item in base:
        rec = {**item['recommendation'], 'why': list(item['recommendation']['why']),
               'components': dict(item['recommendation']['components'])}
        matches = sorted([(similarity(vectors[item['key']], v), label)
            for label, v in query_vectors.items()], reverse=True) if item['key'] in vectors else []
        best, label = matches[0] if matches else (0., '')
        # Max, not a sum over every interest; multiple interests cannot inflate score without bound.
        interest = cfg['semantic_weight'] * scale(best)
        def feedback_score(signals):
            sims = [similarity(vectors[item['key']], vectors[f['key']]) for f in signals
                    if f['key'] != item['key'] and f['key'] in vectors] if item['key'] in vectors else []
            # Event-to-event similarity has a separate, conservative specificity threshold.
            return max(0., (max(sims, default=0.)-.75)/.25) * len(signals)/(len(signals)+5)
        pos, neg = 6*feedback_score(positive), 4.5*feedback_score(negative)
        rec['components'].update(semantic_interest=interest, semantic_saved=pos, semantic_hidden_penalty=neg)
        rec['semantic'] = {'available': item['key'] in vectors, 'similarity': best,
                           'interest': label if interest else None}
        # The evaluation's semantic-only arm is RAW cosine, without the hybrid confidence gate.
        rec['score'] = round(best if semantic_only else rec['score']+interest+pos-neg, 6)
        rec['method'] = 'semantic-only-v1' if semantic_only else METHOD
        if best >= cfg['explanation_threshold'] and interest > 0:
            rec['why'] = ['Related to your interest in ' + label, *rec['why']][:2]
        elif pos > .4:
            rec['why'] = ['Similar to experiences you saved', *rec['why']][:2]
        scored.append({**item, 'recommendation': rec})
    if semantic_only:
        return sorted(scored, key=lambda i: (-i['recommendation']['score'], i['key']))
    return diversify(scored, interest_diversity=len(query_vectors)>1)


def rank_cached(conn, items, choices, feedback):
    from backend.recommendations import rank
    baseline = lambda: rank(items, choices, feedback)
    try:
        cfg = settings()
        if not cfg['enabled']:
            return baseline(), {'status': 'disabled', 'method': 'metadata-v1'}
        if client.model() != cfg['model_digest']:
            raise LocalUnavailable('Installed model revision differs from pinned cache; metadata ranking retained')
        vectors, queries = context(conn, items, choices, feedback, cfg)
        if set(queries) != set(interests(choices)):
            return baseline(), {'status': 'interest_cache_pending', 'method': 'metadata-v1',
                                'diagnostic': 'Changed interest embeddings are pending or unavailable; metadata ranking retained'}
        if not vectors:
            return baseline(), {'status': 'no_event_embeddings', 'method': 'metadata-v1'}
        return hybrid(items, choices, feedback, vectors, queries, cfg), {
            'status': 'ready' if all(i['key'] in vectors for i in items) else 'partial_event_cache',
            'method': METHOD, 'embedded_experiences': sum(i['key'] in vectors for i in items),
            'eligible_experiences': len(items), 'model': MODEL, 'inference_on_read': False}
    except LocalUnavailable as exc:
        return baseline(), {'status': 'unavailable', 'method': 'metadata-v1', 'diagnostic': str(exc)}
    except Exception:
        return baseline(), {'status': 'unavailable', 'method': 'metadata-v1',
                            'diagnostic': 'Local embeddings/model/cache unavailable; metadata ranking retained'}
