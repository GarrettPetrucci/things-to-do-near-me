"""Focused feed/approval/security fixtures. No live publisher requests."""
from contextlib import nullcontext
from datetime import datetime,timedelta,timezone
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch
from urllib.error import HTTPError
from urllib.request import Request
import event_db as d
import dynamic_discovery as x
import source_onboarding as o
import public_fetch as secure
from backend.app import app
from fastapi.testclient import TestClient


URL='https://fixture.example.org/events/one/'
NODE={'@type':'Event','name':'Synthetic pottery class','url':URL,
    'description':'Shape clay by hand.','startDate':'2027-01-05T18:00:00-05:00','endDate':'2027-01-05T20:00:00-05:00',
    'location':{'name':'Fixture studio','address':{'streetAddress':'1 Example Road','addressLocality':'Mendham','addressRegion':'NJ','postalCode':'07945'},
                'geo':{'latitude':40.76729,'longitude':-74.597766}}}


class SourceChecks(unittest.TestCase):
    def test_alternate_route_only_reconsiders_proven_missing_page(self):
        conn=Mock()
        conn.execute.return_value.fetchone.return_value=None
        prior={'canonical_url':URL,'discovery_method':'existing_discovery',
               'diagnostics':{'permission':{'detail':'Page unavailable'}}}
        conn.execute.return_value.fetchall.return_value=[prior]
        other='https://fixture.example.org/current-calendar/'
        with patch.object(x.Client,'raw',return_value=(b'',{'status':404})) as raw:
            self.assertIsNone(o.prior_hold(conn,other,'source'))
            self.assertIsNotNone(o.prior_hold(conn,URL,'source'))
            raw.assert_called_once_with(URL)
        with patch.object(x.Client,'raw',return_value=(b'',{'status':403})):
            self.assertIsNotNone(o.prior_hold(conn,other,'source'))
        prior['diagnostics']['permission']['detail']='Robots denied'
        with patch.object(x.Client,'raw') as raw:
            self.assertIsNotNone(o.prior_hold(conn,other,'source'))
            raw.assert_not_called()

    def test_public_urls_reject_private_credentials_ports_and_controls(self):
        bad=['file:///C:/secret','http://127.0.0.1/','http://[::1]/','http://10.1.2.3/',
            'http://169.254.169.254/','http://localhost/','https://host.local/','https://host.internal/',
            'http://user:pass@example.org/','https://example.org:8000/','https://example.org/\nnext',
            'https://example.org/?access_token=synthetic','http://[::ffff:127.0.0.1]/']
        for url in bad:
            with self.subTest(url=url),self.assertRaises(ValueError):secure.validate(url)
        self.assertEqual(secure.validate('https://EXAMPLE.ORG/events#fragment'),'https://example.org/events')

    def test_dns_rebinding_and_mixed_private_answers_are_refused(self):
        entries=lambda ips:[(2,1,6,'',(ip,443)) for ip in ips]
        for ips in (['127.0.0.1'],['8.8.8.8','10.0.0.1'],['100.64.0.1']):
            with patch.object(secure.socket,'getaddrinfo',return_value=entries(ips)),patch.object(secure.socket,'create_connection') as connect:
                with self.assertRaises(ValueError):secure.PublicOpener().open(Request(URL))
                connect.assert_not_called()

    def test_transport_pins_public_ip_and_keeps_tls_hostname(self):
        conn=Mock();conn.getresponse.return_value.status=200;conn.getresponse.return_value.headers={}
        sock=Mock();sock.getpeername.return_value=('8.8.8.8',443)
        ctx=Mock();ctx.wrap_socket.return_value=sock
        with patch.object(secure.socket,'getaddrinfo',return_value=[(2,1,6,'',('8.8.8.8',443))]) as dns,patch.object(secure.socket,'create_connection',return_value=sock) as connect,patch.object(secure.ssl,'create_default_context',return_value=ctx),patch.object(secure.http.client,'HTTPConnection',return_value=conn):
            with secure.PublicOpener().open(Request(URL)):pass
        self.assertEqual(dns.call_count,1)
        self.assertEqual(connect.call_args.args[0],('8.8.8.8',443))
        self.assertEqual(ctx.wrap_socket.call_args.kwargs['server_hostname'],'fixture.example.org')

    def test_redirects_do_not_auto_follow_and_size_caps_apply(self):
        response=Mock(status=302);response.headers={'Location':'http://127.0.0.1/secret'}
        conn=Mock();conn.getresponse.return_value=response;sock=Mock();sock.getpeername.return_value=('8.8.8.8',80)
        with patch.object(secure,'addresses',return_value=['8.8.8.8']),patch.object(secure.socket,'create_connection',return_value=sock) as connect,patch.object(secure.http.client,'HTTPConnection',return_value=conn):
            with self.assertRaises(HTTPError):secure.PublicOpener().open(Request('http://fixture.example.org/'))
            self.assertEqual(connect.call_count,1)
        raw=Mock(status=200);raw.headers={'Content-Length':'2000001'}
        with self.assertRaises(ValueError):secure.Response(raw,Mock()).read()
        raw.headers={};raw.read.return_value=b'x'*2000001
        with self.assertRaises(ValueError):secure.Response(raw,Mock()).read()

    def test_ticketmaster_and_login_sources_stay_out(self):
        for url in ('https://www.ticketmaster.com/event/one','https://www.facebook.com/events/one','https://accounts.google.com/login'):
            with self.assertRaises(ValueError):o.allowed_url(url)

    def test_ics_date_end_geo_uid_and_cancellation(self):
        body=b'BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:one\r\nSUMMARY:Fixture\r\nDTSTART;VALUE=DATE:20270105\r\nDTEND;VALUE=DATE:20270107\r\nGEO:40.76729;-74.597766\r\nSTATUS:CANCELLED\r\nEND:VEVENT\r\nEND:VCALENDAR'
        nodes,_,issues=x.parse_nodes(body,{'url':URL})
        self.assertFalse(issues);self.assertEqual(nodes[0]['endDate'],'2027-01-06')
        self.assertEqual(nodes[0]['location']['geo']['latitude'],40.76729)
        self.assertEqual(nodes[0]['_uid'],'one');self.assertEqual(nodes[0]['eventStatus'],'EventCancelled')

    def test_rss_atom_require_event_dates_not_news_publication(self):
        rss=b'<rss><channel><item><title>News</title><pubDate>Tue, 05 Jan 2027 18:00:00 GMT</pubDate></item></channel></rss>'
        nodes,_,issues=x.parse_nodes(rss,{'url':URL});self.assertFalse(nodes);self.assertIn('event date',issues[0]['reason'])
        atom=b'<feed xmlns="http://www.w3.org/2005/Atom" xmlns:e="http://example.org/event"><entry><title>Fixture</title><e:dtstart>2027-01-05T18:00:00Z</e:dtstart><link href="https://fixture.example.org/events/one/"/></entry></feed>'
        nodes,_,issues=x.parse_nodes(atom,{'url':URL});self.assertEqual(len(nodes),1);self.assertFalse(issues)

    def test_direct_and_html_jsonld_and_advertised_feeds(self):
        direct,_,_=x.parse_nodes(json.dumps(NODE).encode(),{'url':URL})
        html=('<html><link rel="alternate" type="text/calendar" href="/feed.ics"><script type="application/ld+json">'+json.dumps(NODE)+'</script></html>').encode()
        embedded,links,_=x.parse_nodes(html,{'url':URL})
        self.assertEqual(direct,embedded);self.assertIn(('https://fixture.example.org/feed.ics','calendar feed text/calendar'),links)
        nodes,_,_=x.parse_nodes(json.dumps([NODE]*501).encode(),{'url':URL});self.assertEqual(len(nodes),501)

    def test_untrusted_coordinate_shapes_are_reviewed_not_crashed(self):
        node={**NODE,'location':{**NODE['location'],'geo':'untrusted string'}}
        with self.assertRaisesRegex(ValueError,'coordinate structure'):
            x.make_record(node,{'url':URL,'retrieved_at':'2026-11-22T18:00:00Z','snapshot':'fixture','sha256':'fixture'},
                {'method':'fixture','url':URL,'evidence':{},'place':None})

    def test_permalink_identity_matches_calendar_and_individual_preview(self):
        with tempfile.TemporaryDirectory(dir=d.ROOT/'data') as directory:
            body=json.dumps(NODE).encode();path=Path(directory)/'event.body';path.write_bytes(body)
            client=Mock();client.get.return_value=(body,{'url':URL,'retrieved_at':'2026-11-22T18:00:00Z',
                'snapshot':str(path.relative_to(d.ROOT)),'sha256':hashlib.sha256(body).hexdigest()})
            row=o.collect(client,{'url':URL,'method':'fixture','evidence':{},'place':None},'event')[0][0]
            self.assertEqual(row['source_event_id'],URL)

    def test_preview_never_imports_and_unsupported_is_not_eligible(self):
        for body,eligible in ((json.dumps(NODE).encode(),True),(b'<html>Generic business</html>',False)):
            with tempfile.TemporaryDirectory(dir=d.ROOT/'data') as directory:
                snapshot=Path(directory)/'fixture.body';snapshot.write_bytes(body)
                meta={'url':URL,'retrieved_at':'2026-11-22T18:00:00+00:00','snapshot':str(snapshot.relative_to(d.ROOT)),'sha256':hashlib.sha256(body).hexdigest()}
                client=Mock();client.get.return_value=(body,meta);client.log=[];client.formats={};client.calendar_diagnostics=[]
                conn=Mock();conn.execute.return_value.fetchone.return_value=None;conn.execute.return_value.fetchall.return_value=[]
                conn.transaction.return_value=nullcontext()
                with patch('venue_resolution.enrich_record',side_effect=lambda c,r:(r,None)),patch.object(d,'upsert') as ingest:
                    preview=o.inspect(conn,URL,'event',client,preferences={'location':'Fixture origin','latitude':40.76729,'longitude':-74.597766,'radius':20})
                self.assertEqual(preview['eligible'],eligible);self.assertTrue(preview['approval_required']);ingest.assert_not_called()
                sql=' '.join(c.args[0] for c in conn.execute.call_args_list)
                self.assertNotIn('INSERT INTO sources(',sql);self.assertNotIn('INSERT INTO events',sql)
                self.assertIn("'disabled'",sql)  # Existing automatic discovery cannot activate preview-only candidates.

    def test_explicit_approval_and_expiry_guards(self):
        conn=Mock()
        with self.assertRaisesRegex(ValueError,'Explicit'):o.approve(conn,'fixture',False)
        conn.execute.assert_not_called()
        conn.execute.return_value.fetchone.return_value={'approved_at':None,'expires_at':datetime.now(timezone.utc)-timedelta(seconds=1)}
        with self.assertRaisesRegex(ValueError,'expired'):o.approve(conn,'fixture',True)

    def test_routes_keep_origin_guard_and_approval_contract(self):
        client=TestClient(app,base_url='http://127.0.0.1',headers={'Origin':'http://127.0.0.1:5173'})
        with patch.object(o,'inspect') as inspect:
            response=client.post('/api/admin/onboarding/preview',json={'url':URL,'mode':'event'},headers={'Origin':'https://untrusted.example'})
            self.assertEqual(response.status_code,403);inspect.assert_not_called()
        response=client.post('/api/admin/onboarding/00000000-0000-0000-0000-000000000001/approve',json={'approved':False})
        self.assertEqual(response.status_code,422)


if __name__=='__main__':unittest.main()
