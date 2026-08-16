"""Proxy-aware middleware for deployments behind Cloudflare and Railway."""

import ipaddress
import os


def _parse_networks(raw):
    networks = []
    for item in raw:
        item = item.strip()
        if not item:
            continue
        try:
            networks.append(ipaddress.ip_network(item, strict=False))
        except ValueError:
            continue
    return networks


# Published Cloudflare edge ranges (https://www.cloudflare.com/ips/). Only
# requests coming from these networks (or from the private Railway network in
# front of the app) are allowed to override the client IP.
CLOUDFLARE_IP_RANGES = _parse_networks([
    '173.245.48.0/20', '103.21.244.0/22', '103.22.200.0/22', '103.31.4.0/22',
    '141.101.64.0/18', '108.162.192.0/18', '190.93.240.0/20', '188.114.96.0/20',
    '197.234.240.0/22', '198.41.128.0/17', '162.158.0.0/15', '104.16.0.0/13',
    '104.24.0.0/14', '172.64.0.0/13', '131.0.72.0/22',
    '2400:cb00::/32', '2606:4700::/32', '2803:f800::/32', '2405:b500::/32',
    '2405:8100::/32', '2a06:98c0::/29', '2c0f:f248::/32',
    # Private ranges: Railway's internal proxy sits between Cloudflare and the app.
    '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '127.0.0.0/8', 'fd00::/8',
])

EXTRA_TRUSTED_PROXIES = _parse_networks(
    os.environ.get('DJANGO_TRUSTED_PROXY_IPS', '').split(',')
)


def _is_trusted_proxy(address):
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return any(ip in net for net in CLOUDFLARE_IP_RANGES + EXTRA_TRUSTED_PROXIES)


class CloudflareRealIPMiddleware:
    """Rewrite ``REMOTE_ADDR`` with the real visitor IP.

    Cloudflare sends the visitor address in ``CF-Connecting-IP`` and appends it
    to ``X-Forwarded-For``. The header is only trusted when the immediate peer
    is a Cloudflare edge or an internal proxy address, so a client cannot spoof
    its IP by sending the header directly. The original value is preserved in
    ``REMOTE_ADDR_ORIGINAL``.
    """

    def __init__(self, get_response):
        self.get_response = get_response
        self.trust_all = os.environ.get('DJANGO_TRUST_ALL_PROXIES', '').lower() in {
            '1', 'true', 'yes', 'on',
        }

    def __call__(self, request):
        peer = request.META.get('REMOTE_ADDR', '')
        if self.trust_all or _is_trusted_proxy(peer):
            client_ip = request.META.get('HTTP_CF_CONNECTING_IP')
            if not client_ip:
                forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '')
                client_ip = forwarded.split(',')[0].strip() if forwarded else ''
            if client_ip:
                request.META['REMOTE_ADDR_ORIGINAL'] = peer
                request.META['REMOTE_ADDR'] = client_ip
        return self.get_response(request)
