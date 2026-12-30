"""Browser isolation and cache boundaries for public JSON and private jobs."""

from starlette.datastructures import MutableHeaders


COMMON_SECURITY_HEADERS = {
    'X-Content-Type-Options': 'nosniff',
    'X-Frame-Options': 'DENY',
    'Referrer-Policy': 'strict-origin-when-cross-origin',
    'Permissions-Policy': 'camera=(), microphone=(), geolocation=(), payment=(), usb=()',
    'Cross-Origin-Opener-Policy': 'same-origin',
}
API_CONTENT_SECURITY_POLICY = (
    "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)


def response_security_headers(path, *, authorized_request=False):
    headers = dict(COMMON_SECURITY_HEADERS)
    if path == '/api' or path.startswith('/api/'):
        headers['Content-Security-Policy'] = API_CONTENT_SECURITY_POLICY
    if (authorized_request or path.startswith('/api/internal/')
        or path == '/api/analytics/profile' or path.startswith('/api/analytics/profile/')):
        headers.update({
            'Cache-Control': 'private, no-store',
            'CDN-Cache-Control': 'no-store',
            'Vercel-CDN-Cache-Control': 'no-store',
        })
    return headers


class SecurityHeadersMiddleware:
    """Apply to errors and streamed responses without buffering their bodies."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        values = response_security_headers(scope.get('path',''), authorized_request=any(
            name.lower()==b'authorization' for name,_ in scope.get('headers',[])))

        async def secure_send(message):
            if message['type']=='http.response.start':
                headers = MutableHeaders(scope=message)
                for key,value in values.items():
                    headers[key] = value
            await send(message)

        await self.app(scope, receive, secure_send)
