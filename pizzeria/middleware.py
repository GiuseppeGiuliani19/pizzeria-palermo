from django.conf import settings

CSP = "; ".join([
    "default-src 'self'", "img-src 'self' data:", "object-src 'none'", "base-uri 'self'",
    "form-action 'self'", "frame-ancestors 'none'",
])


class SecurityHeaders:
    """Nessuno script o stile esterno: il browser blocca tutto ciò che non arriva dal sito."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.headers.setdefault('Content-Security-Policy', CSP)
        if settings.DEMO:
            response.headers['X-Robots-Tag'] = 'noindex'
        if request.path.startswith((f'/{settings.STAFF_PATH}/', '/prenotazione/')):
            response.headers['Cache-Control'] = 'no-store'
            response.headers['X-Robots-Tag'] = 'noindex'
        return response
