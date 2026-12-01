"""Explicit bounded local-catalog embedding batch; never discovery or provider ingestion."""
import argparse
from collections import defaultdict, deque
import json
import time
import event_db as d
from backend.app import filtered_groups
from backend import semantic as s


def select(items, limit):
    buckets = defaultdict(deque)
    for item in sorted(items, key=lambda i: (i.get('summary_version') != 'experience-v3', i['key'])):
        if s.permitted(item):
            buckets[item.get('category') or 'other'].append(item)
    result = []
    while len(result) < limit and any(buckets.values()):
        for category in sorted(buckets):
            if buckets[category] and len(result) < limit:
                result.append(buckets[category].popleft())
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--limit', type=int, default=40)
    parser.add_argument('--input', type=d.Path, help='Frozen sample; only unchanged, still-qualified local records are used')
    parser.add_argument('--interests', nargs='*', default=[])
    parser.add_argument('--report', type=d.Path, default=d.ROOT/'output/semantic-batch.json')
    args = parser.parse_args()
    if not 1 <= args.limit <= 40 or len(args.interests) > 40:
        parser.error('Use 1-40 experiences and at most 40 explicit interests per batch')
    cfg = s.settings()
    started = time.perf_counter()
    with d.connect() as conn:
        d.migrate(conn)
        if not conn.execute('SELECT pg_try_advisory_lock(87213125) locked').fetchone()['locked']:
            raise RuntimeError('Another bounded semantic batch is running')
        feed = filtered_groups(conn, 'discover', '', None, None, None, 20, 0, 10000,
            preferences={'location':'Mendham, New Jersey', 'latitude':40.76729,
                         'longitude':-74.597766, 'radius':20, 'interests':[]})
        current = {i['key']:i for i in feed['items']}
        skipped = []
        if args.input:
            frozen = json.loads(args.input.read_text(encoding='utf-8'))
            items = []
            for item in frozen['items'][:args.limit]:
                live = current.get(item['key'])
                if live is None or s.source_hash(live) != s.source_hash(item):
                    skipped.append({'key':item['key'],'reason':'No longer eligible or source content changed'})
                else:
                    items.append(live)
        else:
            # Future explicit batches prioritize missing/stale bindings, without crawling or changing the catalog.
            old = {r['experience_key']:r['source_hash'] for r in conn.execute(
                'SELECT experience_key,source_hash FROM semantic_event_bindings WHERE model=%s AND model_digest=%s AND input_version=%s',
                (s.MODEL,cfg['model_digest'],s.VERSION)).fetchall()}
            items = select([i for i in feed['items'] if old.get(i['key']) != s.source_hash(i)], args.limit)
        stats = s.process_events(conn, items, cfg)
        interest_stats = s.ensure_vectors(conn,cfg,'interest',[s.interest_text(v) for v in s.interests(args.interests)])
        report = {'model':s.MODEL,'model_digest':cfg['model_digest'],'input_version':s.VERSION,
            'origin':feed['origin_coordinates'],'radius':20,'eligible_local_groups':feed['total'],
            'events':stats,'interests':interest_stats,'skipped':skipped,
            'elapsed_seconds':round(time.perf_counter()-started,3),
            'records':[{'key':i['key'],'title':i['title'],'source_hash':s.source_hash(i),
                'input_hash':s.content_hash(s.event_text(i)),'event_ids':[p['id'] for p in i['performances']],
                'sources':i['sources']} for i in items]}
        d.write(args.report,report)
        print(d.dump({k:v for k,v in report.items() if k!='records'}))


if __name__ == '__main__':
    main()
