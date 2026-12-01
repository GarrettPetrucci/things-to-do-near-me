"""Small pinned-IP GET transport for user-submitted public calendar URLs."""
import http.client
import ipaddress
import socket
import ssl
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlunsplit, parse_qs

MAX_BYTES = 2_000_000


def validate(url):
    if not isinstance(url,str) or len(url)>2048 or any(ord(c)<33 for c in url) or '\\' in url:
        raise ValueError('Enter a public HTTP/HTTPS URL without credentials or control characters')
    try:
        p=urlsplit(url)
        host=(p.hostname or '').rstrip('.').encode('idna').decode('ascii').lower()
        port=p.port
    except (ValueError,UnicodeError):
        raise ValueError('Invalid public URL') from None
    if (p.scheme not in ('http','https') or not host or p.username is not None or p.password is not None
        or port not in (None,80 if p.scheme=='http' else 443) or '%' in host
        or host in ('localhost','metadata.google.internal') or host.endswith(('.localhost','.local','.internal'))):
        raise ValueError('Local/private targets, credentials and nonstandard ports are not allowed')
    if any(k.casefold() in ('access_token','api_key','apikey','token','password') for k in parse_qs(p.query)):
        raise ValueError('Only public sources without credential-bearing query parameters are allowed')
    try:
        address=ipaddress.ip_address(host)
    except ValueError:
        address=None
    if address is not None and not address.is_global:
        raise ValueError('Non-public network target refused')
    netloc=('['+host+']') if ':' in host else host
    return urlunsplit((p.scheme,netloc,p.path or '/',p.query,''))


def addresses(host,port):
    entries=socket.getaddrinfo(host,port,type=socket.SOCK_STREAM)
    result=list(dict.fromkeys(e[4][0] for e in entries))
    if not result or any(not ipaddress.ip_address(ip).is_global for ip in result):
        raise ValueError('Non-public DNS result refused')
    return result


class Response:
    def __init__(self,response,connection):
        self.response=response;self.connection=connection;self.status=response.status;self.headers=response.headers
    def __enter__(self):return self
    def __exit__(self,*_):self.response.close();self.connection.close()
    def read(self,n=-1):
        if self.headers.get('Content-Encoding','identity').lower() not in ('','identity'):
            raise ValueError('Compressed source response is unsupported; no decompression bypass')
        if self.headers.get('Content-Length') and int(self.headers['Content-Length'])>MAX_BYTES:
            raise ValueError('Source response exceeds 2 MB limit')
        data=self.response.read(min(MAX_BYTES+1,n) if n>=0 else MAX_BYTES+1)
        if len(data)>MAX_BYTES:raise ValueError('Source response exceeds 2 MB limit')
        return data


class PublicOpener:
    def open(self,request,timeout=12):
        url=validate(request.full_url);p=urlsplit(url)
        if request.get_method()!='GET' or request.data is not None:
            raise ValueError('Public source onboarding permits GET only')
        port=443 if p.scheme=='https' else 80
        # Connect to a validated literal address. TLS still verifies the original hostname.
        # No proxy environment, second hostname lookup, cookies, scripts, or redirects.
        ip=addresses(p.hostname,port)[0]
        connection=http.client.HTTPConnection(p.hostname,port,timeout=min(timeout,12))
        try:
            sock=socket.create_connection((ip,port),timeout=min(timeout,12))
            if ipaddress.ip_address(sock.getpeername()[0])!=ipaddress.ip_address(ip):
                sock.close();raise ValueError('Public network peer mismatch')
            connection.sock=ssl.create_default_context().wrap_socket(sock,server_hostname=p.hostname) if p.scheme=='https' else sock
            headers={'User-Agent':'ThingsToDoNearMe/0.3 (local personal discovery; no AI training)',
                'Accept':'text/html,application/ld+json,text/calendar,application/rss+xml,application/atom+xml,application/json;q=0.9',
                'Accept-Encoding':'identity'}
            connection.request('GET',p.path+('?' +p.query if p.query else ''),headers=headers)
            response=connection.getresponse()
            if response.status!=200:
                status,headers=response.status,response.headers
                response.close();connection.close()
                raise HTTPError(url,status,'Public source HTTP '+str(status),headers,None)
            return Response(response,connection)
        except http.client.HTTPException:
            connection.close();raise RuntimeError('Public source returned an invalid HTTP response') from None
        except Exception:
            connection.close();raise
