"""QA fix BUG-18 (regression cycle 2).

Wagtail 8.1's page editor still initialises several widgets (image/snippet choosers,
date pickers, Draftail styles) with inline <script>/<style>. An enforced CSP therefore
breaks the editor. Keep the policy ENFORCED on the public site and switch it to
REPORT-ONLY for /admin/ until the admin is fully CSP-compatible upstream."""


class AdminCSPReportOnlyMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.path.startswith("/admin/") and "Content-Security-Policy" in response:
            response["Content-Security-Policy-Report-Only"] = response["Content-Security-Policy"]
            del response["Content-Security-Policy"]
        return response
