"""Data / account fixes. Run with: python manage.py shell < data_fixes.py   (env QA_NEW_PW must be set)"""
import os
import shutil

from django.conf import settings
from django.contrib.auth.models import User
from wagtail.documents.models import Document
from wagtail.models import APIToken

# BUG-01: revoke the API token that is published in .env.example
n = APIToken.objects.count()
APIToken.objects.all().delete()
print(f"BUG-01: revoked {n} API token(s)")

# BUG-03: rotate the documented default password on every seeded account
new_pw = os.environ["QA_NEW_PW"]
for u in User.objects.filter(username__in=["admin", "editor", "moderator", "inactive", "german", "arabic"]):
    u.set_password(new_pw); u.save()
print("BUG-03: rotated passwords of seeded accounts")

# BUG-06: seeded Document records point at file names that do not exist in media/documents
fixtures = os.path.join(settings.PROJECT_DIR, "base", "fixtures", "media", "documents")
pairs = {"Cookbook_Christmas_Mince_Pies_(Meat-Free).pdf": "Cookbook_Christmas_Mince_Pies_Meat-Free.pdf",
         "Cookbook_Skillet_Cornbread.pdf": "Cookbook_Skillet_Cornbread_CUlyevp.pdf"}
for src, dst in pairs.items():
    target = os.path.join(settings.MEDIA_ROOT, "documents", dst)
    if not os.path.exists(target):
        shutil.copyfile(os.path.join(fixtures, src), target)
print("BUG-06: document files now present:", [os.path.exists(d.file.path) for d in Document.objects.all()])

# BUG-17 (cycle 2): the e-mail field was pre-filled with the real value "you@example.com"
from bakerydemo.base.models import FormField
FormField.objects.filter(clean_name="your_email", default_value="you@example.com").update(
    default_value="", help_text="e.g. you@example.com")
print("BUG-17: contact form e-mail default cleared")
