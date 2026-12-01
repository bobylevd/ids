"""Network ownership of IPs: reverse DNS confirmed by forward DNS, the known crawler or proxy it belongs to, and the
registry record (RDAP network and holder, RIPEstat origin ASN)."""
import ipaddress
import json
import socket
import urllib.request

from tools.base import SourceError, Tool, arg

MAX_IPS = 50
TIMEOUT_S = 3
HTTP_TIMEOUT_S = 10
RDAP = 'https://rdap.org/ip/{}'
ORIGIN = 'https://stat.ripe.net/data/prefix-overview/data.json?resource={}'
# Domains that big operators use for their crawlers and fetch proxies; a match counts only when forward DNS confirms it.
OWNERS = {
    'googlebot.com': 'Google crawler', 'google.com': 'Google (fetcher or proxy)', 'googleusercontent.com': 'Google Cloud customer',
    'search.msn.com': 'Bing crawler', 'crawl.yahoo.net': 'Yahoo crawler', 'applebot.apple.com': 'Apple crawler',
    'crawl.baidu.com': 'Baidu crawler', 'yandex.ru': 'Yandex', 'yandex.net': 'Yandex', 'yandex.com': 'Yandex',
    'amazonaws.com': 'AWS customer', 'cloudfront.net': 'AWS CloudFront', 'facebook.com': 'Meta crawler',
}


def owner(ptr):
    labels = ptr.rstrip('.').lower().split('.')
    for size in range(len(labels), 1, -1):
        domain = '.'.join(labels[-size:])
        if domain in OWNERS:
            return OWNERS[domain]
    return None


def lookup(ip, reverse=socket.gethostbyaddr, forward=socket.getaddrinfo):
    try:
        ptr = reverse(ip)[0]
    except (socket.herror, socket.gaierror, OSError):
        return {'ip': ip, 'ptr': None, 'confirmed': False, 'owner': None}
    try:
        addresses = {ipaddress.ip_address(info[4][0]) for info in forward(ptr, None)}
    except (socket.gaierror, OSError):
        addresses = set()
    confirmed = ipaddress.ip_address(ip) in addresses
    return {'ip': ip, 'ptr': ptr, 'confirmed': confirmed, 'owner': owner(ptr) if confirmed else None}


def fetch_json(url):
    try:
        with urllib.request.urlopen(url, timeout=HTTP_TIMEOUT_S) as response:
            return json.load(response)
    except OSError as exc:
        raise SourceError(f'{url}: {exc}') from exc


def holder(entities):
    """Name of the registrant organisation of an RDAP network."""
    for entity in entities:
        card = dict((item[0], item[3]) for item in entity.get('vcardArray', [None, []])[1])
        if 'registrant' in entity.get('roles', []) and card.get('kind') == 'org':
            return card.get('fn')
    return None


def registry(ip, fetch=fetch_json):
    net = fetch(RDAP.format(ip))
    cidrs = [f"{c.get('v4prefix') or c.get('v6prefix')}/{c['length']}" for c in net.get('cidr0_cidrs', [])]
    asns = fetch(ORIGIN.format(ip))['data']['asns']
    return {'network': cidrs, 'net_name': net.get('name'), 'org': holder(net.get('entities', [])), 'country': net.get('country'),
            'asns': [{'asn': a['asn'], 'holder': a['holder']} for a in asns]}


def ip_owner(ctx, args):
    if len(args.ip) > MAX_IPS:
        raise SourceError(f'at most {MAX_IPS} IPs per call')
    for ip in args.ip:
        ipaddress.ip_address(ip)
    socket.setdefaulttimeout(TIMEOUT_S)
    rows = [{**lookup(ip), **registry(ip)} for ip in args.ip]
    owners = {}
    for row in rows:
        name = row['owner'] or row['org'] or 'unknown'
        owners[name] = owners.get(name, 0) + 1
    return {'owners': owners, 'ips': rows}


TOOLS = [
    Tool('ip-owner', 'Who runs these IPs: reverse DNS, confirmed by forward DNS, mapped to known crawlers and proxies '
                     '(Google, Bing, Apple, Meta, AWS, ...), and the registry record: network, net name, holder organisation, '
                     'country (RDAP) and origin ASNs (RIPEstat). A PTR that forward DNS does not confirm is not trusted. '
                     'The holder can differ from the ASN: a range announced by Cloudflare can belong to another company.', ip_owner,
         [arg('--ip', nargs='+', required=True, help=f'up to {MAX_IPS} IPs')]),
]
