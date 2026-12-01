"""Seed a fresh, dedicated local demo database with original fictional records."""

from datetime import datetime, time, timedelta
import os
from urllib.parse import unquote, urlsplit
from uuid import uuid4

import event_db as db
from backend.app import PROFILE, group_key


SOURCE = 'https://willow-glen.example.invalid'
ZONE = db.ZoneInfo('America/New_York')
ORIGIN = (40.76729, -74.597766)
VENUES = [
    ('Juniper Listening Room', 0.028, -0.030),
    ('Willow Glen Arts Hall', 0.061, 0.037),
    ('Foundry Studio', -0.058, -0.042),
    ('Clover Market Square', -0.045, 0.084),
    ('Lantern Field Center', 0.049, -0.106),
    ('Alder Creek Trailhead', -0.085, 0.013),
    ('Paper Mill Gallery', 0.001, 0.132),
]
EVENTS = [
    ('Juniper Jazz Sessions', 'concert', 0, 'A small-group jazz set with piano, upright bass, and brushed drums.'),
    ('Clay and Color Workshop', 'workshop', 2, 'Hand-build a small ceramic bowl and explore two glazing techniques.'),
    ('Willow Glen Makers Market', 'festival', 3, 'Browse small-batch ceramics, prints, and stationery from fictional local makers.'),
    ('The Borrowed Moon', 'musical', 1, 'A chamber musical about two neighbors searching for a lost telescope.'),
    ('Alder Creek Bird Walk', 'outdoor', 5, 'Follow the creek on a guided walk and practice recognizing common bird calls.'),
    ('Prints of the River', 'exhibition', 6, 'A small exhibit of relief prints inspired by imagined rivers and footbridges.'),
    ('Laugh Lines', 'comedy', 1, 'An evening of clean short-form improv with an optional audience prompt.'),
    ('Seasonal Lantern Trail', 'seasonal', 4, 'Walk a short loop past paper lanterns and stop at the craft table.'),
    ('Tasting Table', 'food', 3, 'Sample four nonalcoholic orchard drinks and compare their tasting notes.'),
    ('Foundry Sketch Club', 'workshop', 2, 'Bring a pencil for a guided session on light, shape, and still life.'),
    ('Strings at Juniper', 'concert', 0, 'A fictional string quartet plays three contemporary miniatures.'),
    ('Puppet Picnic', 'family', 4, 'A short outdoor puppet show followed by a hands-on paper puppet activity.'),
    ('Nature Notebook Walk', 'outdoor', 5, 'Practice quick field sketches and make a simple trail journal.'),
    ('Layers of Light', 'exhibition', 6, 'An exhibit of colorful paper constructions and small shadow boxes.'),
    ('Clover Evening Fair', 'festival', 3, 'Explore a small evening fair with craft demonstrations and music.'),
    ('The Listening Hour', 'entertainment', 0, 'Hear fictional local stories read aloud in the listening room.'),
    ('Weekend Stage Lab', 'theater', 1, 'Watch a staged reading and a conversation with the fictional cast.'),
    ('Alder Creek Photo Walk', 'outdoor', 5, 'Explore framing and natural light on a slow walk along the creek.'),
]


def main():
    target = urlsplit(os.environ.get('DATABASE_URL', ''))
    if (target.scheme not in ('postgresql', 'postgres') or target.hostname not in ('localhost', '127.0.0.1', '::1')
            or unquote(target.path) != '/things_to_do_demo' or target.query or target.fragment):
        raise SystemExit('Set DATABASE_URL to the dedicated local things_to_do_demo database.')

    now = datetime.now(ZONE)
    first_day = now.date() + timedelta(days=1)
    with db.connect() as conn:
        conn.execute('SELECT pg_advisory_xact_lock(87213101)')
        identity = conn.execute(
            "SELECT current_database() AS db, current_schema() AS schema, inet_server_addr()::text AS address"
        ).fetchone()
        if (identity['db'] != 'things_to_do_demo' or identity['schema'] != 'public'
                or identity['address'] not in ('127.0.0.1/32', '::1/128', '127.0.0.1', '::1')):
            raise SystemExit('Demo seeding requires a loopback connection to things_to_do_demo/public.')
        if conn.execute("SELECT 1 FROM pg_tables WHERE schemaname='public' LIMIT 1").fetchone():
            raise SystemExit('Demo seeding requires an empty database. Existing data is intact.')

        db.migrate(conn)
        conn.execute('UPDATE local_profiles SET preferences=%s WHERE id=%s', (db.Jsonb({
            'location': 'Willow Glen · Demo', 'latitude': ORIGIN[0], 'longitude': ORIGIN[1],
            'radius': 8, 'interests': [],
        }), PROFILE))
        source = conn.execute(
            "INSERT INTO sources(publisher,base_url,collection_method) VALUES(%s,%s,'manual') RETURNING id",
            ('Willow Glen demo catalog', SOURCE),
        ).fetchone()['id']
        for index, (title, category, venue_index, description) in enumerate(EVENTS):
            venue, lat_delta, lon_delta = VENUES[venue_index]
            address = f'{10 + venue_index} Sample Lane, Willow Glen'
            starts = datetime.combine(first_day + timedelta(days=index // 3), time(11 + (index % 3) * 3), ZONE)
            event_id = uuid4()
            event_url = f'{SOURCE}/events/{index + 1}'
            conn.execute('''INSERT INTO events (id,title,category,description,experience_type,start_date,end_date,
                            starts_at,ends_at,time_zone,venue,address,city,state,latitude,longitude,coordinates_evidence,
                            status,first_discovered_at,last_verified_at,facts_hash)
                            VALUES (%s,%s,%s,%s,'scheduled',%s,%s,%s,%s,%s,%s,%s,%s,'NJ',%s,%s,%s,'scheduled',%s,%s,%s)''',
                         (event_id, title, category, description, starts.date(), starts.date(), starts,
                          starts + timedelta(hours=1), ZONE.key, venue, address, 'Willow Glen',
                          ORIGIN[0] + lat_delta, ORIGIN[1] + lon_delta, db.Jsonb({'verification':'synthetic_demo'}),
                          now, now, db.digest([title, description, starts.isoformat(), address])))
            conn.execute('''INSERT INTO event_sources(event_id,source_id,external_id,original_url,collection_method,
                            discovered_at,latest_observed_at,latest_payload_hash)
                            VALUES(%s,%s,%s,%s,'manual',%s,%s,%s)''',
                         (event_id, source, event_url, event_url, now, now, db.digest([event_url, title])))
            if index < 3:
                key = group_key({'id': event_id, 'title': title, 'venue': venue, 'address': address},
                                {'base_url': SOURCE, 'external_id': event_url})
                conn.execute('INSERT INTO profile_event_state(profile_id,group_key,saved_event_id) VALUES(%s,%s,%s)',
                             (PROFILE, key, event_id))

        plan_id = uuid4()
        conn.execute('INSERT INTO itineraries(id,profile_id,name,start_date,end_date) VALUES(%s,%s,%s,%s,%s)',
                     (plan_id, PROFILE, 'A Willow Glen weekend', first_day, first_day + timedelta(days=1)))
        for position, (title, hour, slot, location) in enumerate([
            ('Meet at Clover Square', 10, 'morning', 'Clover Market Square'),
            ('Sketchbook stop', 14, 'afternoon', 'Foundry Studio'),
        ]):
            conn.execute('''INSERT INTO itinerary_items(id,itinerary_id,kind,title,visit_date,slot,position,
                            custom_time,location,status) VALUES(%s,%s,'custom',%s,%s,%s,%s,%s,%s,'confirmed')''',
                         (uuid4(), plan_id, title, first_day, slot, position, time(hour), location))

    print(f'Seeded {len(EVENTS)} synthetic events, three saved cards, and one plan.')


if __name__ == '__main__':
    main()
