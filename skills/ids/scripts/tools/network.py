"""Network ownership of IPs: reverse DNS confirmed by forward DNS, and the known crawler or proxy it belongs to."""
import ipaddress
import socket

from tools.base import SourceError, Tool, arg

MAX_IPS = 50
TIMEOUT_S = 3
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


def ip_owner(ctx, args):
    if len(args.ip) > MAX_IPS:
        raise SourceError(f'at most {MAX_IPS} IPs per call')
    for ip in args.ip:
        ipaddress.ip_address(ip)
    socket.setdefaulttimeout(TIMEOUT_S)
    rows = [lookup(ip) for ip in args.ip]
    owners = {}
    for row in rows:
        owners[row['owner'] or 'unknown'] = owners.get(row['owner'] or 'unknown', 0) + 1
    return {'owners': owners, 'ips': rows}


TOOLS = [
    Tool('ip-owner', 'Who runs these IPs: reverse DNS, confirmed by forward DNS, mapped to known crawlers and proxies '
                     '(Google, Bing, Apple, Meta, AWS, ...). A PTR that forward DNS does not confirm is not trusted.', ip_owner,
         [arg('--ip', nargs='+', required=True, help=f'up to {MAX_IPS} IPs')]),
]
