from config.views import healthz


class HealthCheckMiddleware:
    """Answer /healthz/ before anything reads the Host header or redirects to HTTPS.

    Load balancer probes use plain HTTP and the instance IP as Host, so they must skip
    ALLOWED_HOSTS and SECURE_SSL_REDIRECT.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path_info == "/healthz/":
            return healthz(request)
        return self.get_response(request)
