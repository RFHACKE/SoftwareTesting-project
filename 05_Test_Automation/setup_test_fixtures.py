"""Test-data preconditions: run with `python manage.py shell < setup_test_fixtures.py`.
Creates the dedicated accounts used by TC-07 (brute-force) and TC-13..17 (password reset)."""
from django.contrib.auth.models import User
for name, email, pw in [("qa_lock", "qa.lock@example.com", "Lock#Test2026"),
                        ("qa_reset", "qa.reset@example.com", "Reset#Start2026")]:
    u, _ = User.objects.get_or_create(username=name, defaults={"email": email})
    u.email = email; u.is_active = True; u.is_staff = True; u.set_password(pw); u.save()
    from django.contrib.auth.models import Permission
    u.user_permissions.add(Permission.objects.get(codename="access_admin"))
print("fixtures ready")
