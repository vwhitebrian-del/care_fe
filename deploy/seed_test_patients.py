# -*- coding: utf-8 -*-
"""بيانات تجريبية: يضيف مرضى تجريبيين حتى الوصول إلى 50 (على الأقل).
كل مريض تجريبي يبدأ اسمه بكلمة «تجريبي» ليُعرف ويُحذف لاحقاً بأمان.
ينشئ زيارات (encounters) لجزء منهم لاختبار العمليات المرتبطة بالمريض.

شغّل من داخل الحاوية بعد init_hospital.py و createsuperuser:
  docker compose cp seed_test_patients.py backend:/tmp/seed_test_patients.py
  docker compose exec -T backend python manage.py shell -c "exec(open('/tmp/seed_test_patients.py', encoding='utf-8').read())"
"""
import random

from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from care.emr.models.organization import Organization
from care.emr.models.patient import Patient
from care.facility.models.facility import Facility
from care.fixtures.base import CareFixtureBase

HOSPITAL_NAME = "مستشفى سويد"
TARGET = 50
MARKER = "تجريبي"
TEST_COUNT_ENCOUNTERS = 20

FIRST_NAMES = ["أحمد", "محمد", "خالد", "عمر", "يوسف", "سامر", "فادي", "رامي",
               "ليلى", "مريم", "سلمى", "هبة", "رنا", "دانا", "نور", "لينا"]
LAST_NAMES = ["الأحمد", "المحمد", "الخطيب", "إبراهيم", "سليمان", "حسن", "عيسى",
              "الشيخ", "ديب", "يوسف", "صالح", "الحسين"]

random.seed(20261129)

su = get_user_model().objects.filter(is_superuser=True).first()
assert su, "أنشئ مدير النظام أولاً (createsuperuser)"
facility = Facility.objects.filter(name=HOSPITAL_NAME).first()
assert facility, "شغّل init_hospital.py أولاً"
latakia = Organization.objects.filter(name="اللاذقية", org_type="govt").first()
assert latakia, "منطقة اللاذقية غير موجودة؛ شغّل init_hospital.py أولاً"

client = APIClient()
client.force_authenticate(user=su)
base = CareFixtureBase(client)
base.user = su

fid = str(facility.external_id)
existing_count = Patient.objects.filter(name__startswith=MARKER).count()
to_create = max(0, TARGET - existing_count)
print("مرضى تجريبيون موجودون:", existing_count, "| سيُنشأ:", to_create)

created_ids = []
failed = 0
for i in range(to_create):
    name = f"{MARKER} {random.choice(FIRST_NAMES)} {random.choice(LAST_NAMES)} {existing_count + i + 1:03d}"
    try:
        r = base.create_patient(latakia.external_id, name=name)
        created_ids.append(r["id"])
    except Exception as exc:  # noqa: BLE001
        failed += 1
        print("فشل إنشاء مريض:", name, "-", str(exc)[:160])

print("أُنشئ مرضى:", len(created_ids), "| فشل:", failed)

# زيارات لجزء من المرضى التجريبيين
targets = (created_ids or [str(p.external_id) for p in Patient.objects.filter(name__startswith=MARKER)])[:TEST_COUNT_ENCOUNTERS]
enc_ok = 0
enc_fail = 0
for pid in targets:
    try:
        base.create_encounter(pid, fid)
        enc_ok += 1
    except Exception as exc:  # noqa: BLE001
        enc_fail += 1
        if enc_fail <= 3:
            print("فشل إنشاء زيارة:", str(exc)[:200])
print("زيارات أُنشئت:", enc_ok, "| فشلت:", enc_fail)
print("انتهى. للحذف لاحقاً: الأسماء تبدأ بـ «", MARKER, "»")
