#!/bin/bash
# Applies the QA fixes to an installed bakerydemo checkout.
# usage: apply_fixes.sh <path-to-bakerydemo> <new-password-for-seeded-accounts>
set -e
CMS=$1; export QA_NEW_PW=$2
HERE=$(cd "$(dirname "$0")" && pwd)
cd "$CMS"
# BUG-08, BUG-09, BUG-02: hardened local settings
cp "$HERE/local.py" bakerydemo/settings/local.py
# BUG-09, BUG-10: secret key + CSP in .env (only once)
if ! grep -q DJANGO_SECRET_KEY .env; then
  KEY=$(python -c "import secrets;print(secrets.token_urlsafe(50))")
  sed "s|__GENERATED__|$KEY|" "$HERE/env_additions.txt" >> .env
fi
# BUG-04: sanitise the public search query
python - <<'PY'
p = "bakerydemo/search/views.py"; s = open(p).read()
if "QA fix BUG-04" not in s:
    old = '    search_query = request.GET.get("q", None)\n'
    new = old + ('    if search_query:\n'
                 '        # QA fix BUG-04: the SQLite full-text backend raises OperationalError\n'
                 '        # ("unterminated string") on NUL bytes and on an odd number of double quotes.\n'
                 '        search_query = search_query.replace("\\x00", "")\n'
                 '        if search_query.count(\'"\') % 2:\n'
                 '            search_query = search_query.replace(\'"\', "")\n')
    s = s.replace(old, new, 1); open(p, "w").write(s); print("BUG-04: search view patched")
PY
# BUG-18 (cycle 2): CSP report-only for the admin
cp "$HERE/qa_security.py" bakerydemo/qa_security.py
# BUG-15 (cycle 2): serve /media/ when DEBUG=False
python - <<'PY'
p = "bakerydemo/urls.py"; s = open(p).read()
if "SERVE_MEDIA_FILES" not in s:
    old = 'urlpatterns += [\n    path("", include(wagtail_urls)),'
    new = ('# QA fix BUG-15: serve uploaded media when DEBUG is off\n'
           'if getattr(settings, "SERVE_MEDIA_FILES", False) and not settings.DEBUG:\n'
           '    from django.views.static import serve as media_serve\n\n'
           '    urlpatterns += [\n'
           '        re_path(r"^media/(?P<path>.*)$", media_serve, {"document_root": settings.MEDIA_ROOT}),\n'
           '    ]\n\n' + old)
    assert old in s
    s = s.replace(old, new, 1); open(p, "w").write(s); print("BUG-15: media route added")
PY
# BUG-07: contact form shows the errors of every field
cp "$HERE/form_page.html" bakerydemo/templates/base/form_page.html
# new tables for django-axes, static files for DEBUG=False
python manage.py migrate -v0
python manage.py collectstatic --noinput -v0
# BUG-01, BUG-03, BUG-06: data and account fixes
python manage.py shell < "$HERE/data_fixes.py" 2>&1 | grep BUG
echo "fixes applied"
