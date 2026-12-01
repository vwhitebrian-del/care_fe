# -*- coding: utf-8 -*-
"""المرحلة الأولى: إثراء بيانات المرضى التجريبيين وزياراتهم.

- يكمل البيانات الديمغرافية لكل مريض اسمه يبدأ بكلمة «تجريبي»:
  الجنس، الهاتف، هاتف الطوارئ، العنوان، العنوان الدائم، الرمز البريدي،
  تاريخ الميلاد، فصيلة الدم.
- يحدّث الزيارات الموجودة (الحالة، الأولوية، الفترة، الإيواء، ملخص الخروج)،
  وينشئ زيارة واحدة لكل مريض تجريبي ليس له أي زيارة في المستشفى.
- يضيف فريق الرعاية للزيارات الجارية، ويسند سريراً فارغاً للزيارات الجارية.
- آمن للتكرار: لا ينشئ مرضى، ولا يعيد إثراء ما سبق إثراؤه.

شغّل من داخل الحاوية بعد init_hospital.py و createsuperuser وseed_test_patients.py:
  docker compose cp seed_stage1_details.py backend:/tmp/seed_stage1_details.py
  docker compose exec -T backend python manage.py shell -c "exec(open('/tmp/seed_stage1_details.py', encoding='utf-8').read())"
"""
import datetime
import random

import phonenumbers
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from care.emr.models.encounter import Encounter
from care.emr.models.location import FacilityLocation, FacilityLocationEncounter
from care.emr.models.patient import Patient
from care.emr.resources.encounter.constants import (
    AdmitSourcesChoices,
    ClassChoices,
    DietPreferenceChoices,
    DischargeDispositionChoices,
    EncounterPriorityChoices,
    StatusChoices,
)
from care.emr.resources.location.spec import LocationEncounterAvailabilityStatusChoices
from care.emr.resources.patient.spec import BloodGroupChoices, GenderChoices
from care.facility.models.facility import Facility
from care.fixtures.base import CareFixtureBase

HOSPITAL_NAME = "مستشفى سويد"
MARKER = "تجريبي"
SEED = 20261201
ERROR_PRINT_LIMIT = 3
MSG_LIMIT = 300

MALE_NAMES = ["أحمد", "محمد", "خالد", "عمر", "يوسف", "سامر", "فادي", "رامي"]
FEMALE_NAMES = ["ليلى", "مريم", "سلمى", "هبة", "رنا", "دانا", "نور", "لينا"]
LATAKIA_AREAS = [
    "الصليبة",
    "الزراعة",
    "الرمل الجنوبي",
    "الشيخ ضاهر",
    "المشروع الأخضر",
    "دوار الأزهري",
]
PERMANENT_CITIES = ["اللاذقية", "جبلة", "القرداحة", "بانياس", "طرطوس"]
DISCHARGE_ADVICE = [
    "مراجعة العيادة الخارجية بعد أسبوعين مع إحضار التحاليل والصور السابقة.",
    "الالتزام بالدواء الموصوف وبالجرعات المحددة، وعدم إيقافه دون استشارة الطبيب.",
    "الراحة التامة لمدة أسبوع، والعودة إلى الطوارئ عند ظهور ألم شديد أو ارتفاع في الحرارة.",
]

S = StatusChoices
C = ClassChoices
P = EncounterPriorityChoices
ACTIVE_STATUSES = [S.in_progress.value, S.on_hold.value]
CLOSED_STATUSES = [S.discharged.value, S.completed.value]
ERROR_STATUSES = [S.cancelled.value, S.discontinued.value, S.entered_in_error.value]
VALID_STATUSES = {s.value for s in S if s != S.unknown}
NEW_STATUSES = [
    S.in_progress.value,
    S.in_progress.value,
    S.in_progress.value,
    S.discharged.value,
    S.discharged.value,
    S.on_hold.value,
    S.planned.value,
    S.completed.value,
]
NEW_CLASSES = [C.amb.value, C.amb.value, C.imp.value, C.imp.value, C.emer.value, C.obsenc.value]
PRIORITY_BY_CLASS = {
    C.emer.value: [P.emergency.value, P.ASAP.value, P.stat.value],
    C.imp.value: [P.routine.value, P.urgent.value],
    C.amb.value: [P.routine.value, P.elective.value],
    C.obsenc.value: [P.routine.value, P.urgent.value],
    C.vr.value: [P.routine.value],
    C.hh.value: [P.routine.value],
}
ADMIT_SOURCES = [AdmitSourcesChoices.emd.value, AdmitSourcesChoices.outp.value, AdmitSourcesChoices.gp.value]
DIET_PREFERENCES = [
    DietPreferenceChoices.none.value,
    DietPreferenceChoices.halal.value,
    DietPreferenceChoices.vegetarian.value,
    DietPreferenceChoices.gluten_free.value,
]
DISCHARGE_DISPOSITIONS = [
    DischargeDispositionChoices.home.value,
    DischargeDispositionChoices.alt_home.value,
    DischargeDispositionChoices.hosp.value,
]
BLOOD_GROUPS = [b.value for b in BloodGroupChoices if b != BloodGroupChoices.unknown]
CARE_TEAM_ROLE = {"code": "NURSE", "system": "local"}

random.seed(SEED)

su = get_user_model().objects.filter(is_superuser=True).first()
assert su, "أنشئ مدير النظام أولاً (createsuperuser)"
facility = Facility.objects.filter(name=HOSPITAL_NAME).first()
assert facility, "شغّل init_hospital.py أولاً"

client = APIClient()
client.force_authenticate(user=su)
base = CareFixtureBase(client)
base.user = su

fid = str(facility.external_id)
now = timezone.now()
today = now.date()
errors = []


def note_error(step, exc):
    errors.append((step, str(exc)))


def pick_gender(name):
    parts = name.split()
    first = parts[1] if len(parts) > 1 and parts[0] == MARKER else ""
    if first in MALE_NAMES:
        return GenderChoices.male.value
    if first in FEMALE_NAMES:
        return GenderChoices.female.value
    return random.choice([GenderChoices.male.value, GenderChoices.female.value])


def syrian_mobile():
    for _ in range(100):
        digits = "".join(random.choice("0123456789") for _ in range(8))
        number = f"+9639{digits}"
        if phonenumbers.is_valid_number(phonenumbers.parse(number, None)):
            return number
    raise ValueError("تعذّر توليد رقم هاتف صالح")


def random_birth_date():
    age = random.randint(1, 85)
    return datetime.date(
        today.year - age, random.randint(1, 12), random.randint(1, 28)
    )


def enrich_patient(patient):
    area = random.choice(LATAKIA_AREAS)
    data = {
        "gender": pick_gender(patient.name),
        "phone_number": syrian_mobile(),
        "emergency_phone_number": syrian_mobile(),
        "address": f"حي {area}، اللاذقية، سوريا",
        "permanent_address": f"{random.choice(PERMANENT_CITIES)}، سوريا",
        "pincode": random.randint(10000, 99999),
        "date_of_birth": random_birth_date().isoformat(),
        "blood_group": random.choice(BLOOD_GROUPS),
    }
    url = reverse("patient-detail", kwargs={"external_id": str(patient.external_id)})
    return base.patch(url, data)


def encounter_fields(status, enc_class):
    """يبني الحقول المرتبطة بالحالة. الفترة متسقة مع الحالة."""
    priority = random.choice(PRIORITY_BY_CLASS.get(enc_class, [P.routine.value]))
    if status == S.planned.value:
        start = now + datetime.timedelta(days=random.randint(1, 7))
        end = None
    elif status in ACTIVE_STATUSES:
        start = now - datetime.timedelta(
            days=random.randint(0, 10), hours=random.randint(1, 20)
        )
        end = None
    else:
        start = now - datetime.timedelta(
            days=random.randint(3, 40), hours=random.randint(0, 20)
        )
        end = min(
            start + datetime.timedelta(hours=random.randint(2, 96)),
            now - datetime.timedelta(hours=1),
        )
    hospitalization = {}
    if (
        enc_class == C.imp.value
        and status != S.planned.value
        and status not in ERROR_STATUSES
    ):
        hospitalization = {
            "admit_source": random.choice(ADMIT_SOURCES),
            "diet_preference": random.choice(DIET_PREFERENCES),
            "re_admission": random.random() < 0.2,  # noqa: PLR2004
        }
        if status in CLOSED_STATUSES:
            hospitalization["discharge_disposition"] = random.choice(
                DISCHARGE_DISPOSITIONS
            )
    return {
        "priority": priority,
        "period": {
            "start": start.isoformat(),
            "end": end.isoformat() if end else None,
        },
        "hospitalization": hospitalization,
        "discharge_summary_advice": (
            random.choice(DISCHARGE_ADVICE) if status in CLOSED_STATUSES else None
        ),
    }


patients = list(Patient.objects.filter(name__startswith=MARKER).order_by("id"))
print("مرضى تجريبيون:", len(patients))

# 1) المرضى: إثراء البيانات الديمغرافية
p_done = 0
p_skip = 0
for patient in patients:
    if patient.emergency_phone_number:
        p_skip += 1
        continue
    try:
        enrich_patient(patient)
        p_done += 1
    except Exception as exc:  # noqa: BLE001
        note_error("إثراء مريض", exc)
print("مرضى أُثريت بياناتهم:", p_done, "| سبق إثراؤهم:", p_skip)

# 2) زيارات جديدة لمن ليس له أي زيارة في المستشفى
patients_with_visits = set(
    Encounter.objects.filter(facility=facility).values_list("patient_id", flat=True)
)
enc_created = 0
for patient in patients:
    if patient.id in patients_with_visits:
        continue
    status = random.choice(NEW_STATUSES)
    enc_class = random.choice(NEW_CLASSES)
    try:
        base.create_encounter(
            str(patient.external_id),
            fid,
            status=status,
            encounter_class=enc_class,
            **encounter_fields(status, enc_class),
        )
        enc_created += 1
    except Exception as exc:  # noqa: BLE001
        note_error("إنشاء زيارة", exc)
print("زيارات جديدة أُنشئت:", enc_created)

# 3) الزيارات الموجودة: إثراء الحقول (الحالة الحالية تبقى كما هي إن كانت صالحة)
visits = Encounter.objects.filter(
    facility=facility, patient__name__startswith=MARKER
).select_related("patient").order_by("id")
enc_done = 0
enc_skip = 0
for enc in visits:
    if enc.period:
        enc_skip += 1
        continue
    status = enc.status if enc.status in VALID_STATUSES else random.choice(NEW_STATUSES)
    fields = encounter_fields(status, enc.encounter_class or C.amb.value)
    url = reverse("encounter-detail", kwargs={"external_id": str(enc.external_id)})
    try:
        base.patch(url, {"status": status, **fields})
        enc_done += 1
    except Exception as exc:  # noqa: BLE001
        note_error("إثراء زيارة", exc)
print("زيارات أُثريت:", enc_done, "| سبق إثراؤها:", enc_skip)

# 4) فريق الرعاية للزيارات الجارية
care_done = 0
care_skipped = 0
care_blocked = False  # التحقق من الرمز يتطلب خادم المصطلحات؛ نتوقف عند أول خطأ
in_progress = Encounter.objects.filter(
    facility=facility,
    patient__name__startswith=MARKER,
    status=S.in_progress.value,
).order_by("id")
for enc in in_progress:
    if enc.care_team_users:
        continue
    if care_blocked:
        care_skipped += 1
        continue
    url = reverse(
        "encounter-set-care-team-members", kwargs={"external_id": str(enc.external_id)}
    )
    try:
        base.post(
            url,
            {"members": [{"user_id": str(su.external_id), "role": CARE_TEAM_ROLE}]},
        )
        care_done += 1
    except Exception as exc:  # noqa: BLE001
        note_error("فريق الرعاية", exc)
        care_blocked = True
print("فرق رعاية أُضيفت:", care_done, "| متروكة بعد الخطأ:", care_skipped)

# 5) إسناد سرير فارغ للزيارات الجارية التي ليس لها سرير
beds = list(
    FacilityLocation.objects.filter(facility=facility, form="bd", mode="instance").order_by("id")
)
busy_beds = set(
    FacilityLocationEncounter.objects.filter(
        status__in=[
            LocationEncounterAvailabilityStatusChoices.active.value,
            LocationEncounterAvailabilityStatusChoices.planned.value,
        ]
    ).values_list("location_id", flat=True)
)
free_beds = [b for b in beds if b.id not in busy_beds and b.current_encounter_id is None]
bed_done = 0
bed_unavailable = 0
for enc in in_progress:
    if enc.current_location_id or FacilityLocationEncounter.objects.filter(
        encounter=enc, status=LocationEncounterAvailabilityStatusChoices.active.value
    ).exists():
        continue
    if not free_beds:
        bed_unavailable += 1
        continue
    bed = free_beds.pop(0)
    url = reverse(
        "association-list",
        kwargs={"facility_external_id": fid, "location_external_id": str(bed.external_id)},
    )
    start = (enc.period or {}).get("start") or now.isoformat()
    try:
        base.post(
            url,
            {
                "status": LocationEncounterAvailabilityStatusChoices.active.value,
                "encounter": str(enc.external_id),
                "start_datetime": start,
                "end_datetime": None,
            },
        )
        bed_done += 1
    except Exception as exc:  # noqa: BLE001
        note_error("إسناد سرير", exc)
print("أسرّة أُسندت:", bed_done, "| لا يوجد سرير فارغ:", bed_unavailable)

print("الأخطاء:", len(errors))
for step, msg in errors[:ERROR_PRINT_LIMIT]:
    print("خطأ (" + step + "):", msg[:MSG_LIMIT])
print("انتهت المرحلة الأولى. الأسماء تبدأ بـ «", MARKER, "»")
