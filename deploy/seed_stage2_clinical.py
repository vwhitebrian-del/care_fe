# -*- coding: utf-8 -*-
"""المرحلة 2: سجلات سريرية تجريبية مرتبطة بزيارات المرضى التجريبيين.

لكل زيارة (encounter) تعود لمريض اسمه يبدأ بـ «تجريبي» تُنشأ السجلات التالية
إن لم يكن لتلك الزيارة سجل من النوع نفسه (إعادة التشغيل آمنة ولا تكرّر شيئاً):
- تشخيصات (Condition)      عبر diagnosis-list
- حساسيات (AllergyIntolerance) عبر allergy-intolerance-list (تشمل «لا توجد حساسية معروفة»)
- علامات حيوية (Observation) عبر observation-list
- إجراءات (Procedure)      عبر procedure-list

الرموز الطبية للتشخيص والحساسية والإجراء لا تُكتب يدوياً: تُبحث وقت التشغيل داخل
الـ ValueSet نفسها التي يتحقق منها الـ API. إن تعذّر البحث (مثلاً لا وصول إلى خادم
المصطلحات) يُتخطى ذلك النوع ويُذكر السبب. أما العلامات الحيوية فرموز LOINC ثابتة.

شغّل من داخل الحاوية بعد seed_test_patients.py:
  docker compose cp seed_stage2_clinical.py backend:/tmp/seed_stage2_clinical.py
  docker compose exec -T backend python manage.py shell -c "exec(open('/tmp/seed_stage2_clinical.py', encoding='utf-8').read())"
"""

import random
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from care.emr.models.allergy_intolerance import AllergyIntolerance
from care.emr.models.condition import Condition
from care.emr.models.encounter import Encounter
from care.emr.models.observation import Observation
from care.emr.models.procedure import Procedure
from care.emr.models.valueset import ValueSet
from care.fixtures.base import CareFixtureBase

MARKER = "تجريبي"
SEED = 20261201
ERR_LEN = 300
MAX_SHOWN_ERRORS = 3
SNOMED = "http://snomed.info/sct"
LOINC = "http://loinc.org"
UCUM = "http://unitsofmeasure.org"

random.seed(SEED)

# أنواع السجلات بالترتيب المعروض في التقرير
KINDS = ["تشخيص", "حساسية", "علامة حيوية", "إجراء"]

CONDITION_TERMS = [
    "hypertensive disorder",
    "type 2 diabetes mellitus",
    "asthma",
    "iron deficiency anemia",
    "urinary tract infection",
    "gastroesophageal reflux disease",
    "migraine",
]
ALLERGY_TERMS = [
    ("penicillin", "medication"),
    ("peanut", "food"),
    ("latex", "environment"),
    ("shellfish", "food"),
    ("aspirin", "medication"),
    ("pollen", "environment"),
]
NKA_TERM = "No known allergy"
PROCEDURE_TERMS = [
    "venipuncture",
    "electrocardiogram",
    "dressing of wound",
    "intramuscular injection",
    "blood glucose measurement",
]
# فئات الإجراء من ValueSet الفئات المعرّفة في care/emr/resources/procedure/valueset.py
PROCEDURE_CATEGORIES = [
    {"system": SNOMED, "code": "103693007", "display": "Diagnostic procedure"},
    {"system": SNOMED, "code": "387713003", "display": "Surgical procedure (procedure)"},
    {"system": SNOMED, "code": "409073007", "display": "Education"},
]
VITAL_CATEGORY = {
    "system": "http://terminology.hl7.org/CodeSystem/observation-category",
    "code": "vital-signs",
    "display": "Vital Signs",
}
# (رمز LOINC, الاسم، نوع القيمة، أدنى، أعلى، رمز الوحدة UCUM)
VITALS = [
    ("8480-6", "Systolic blood pressure", "integer", 100, 150, "mm[Hg]"),
    ("8462-4", "Diastolic blood pressure", "integer", 60, 95, "mm[Hg]"),
    ("8867-4", "Heart rate", "integer", 60, 100, "/min"),
    ("8310-5", "Body temperature", "decimal", 36.0, 38.5, "Cel"),
    ("2708-6", "Oxygen saturation in Arterial blood", "integer", 94, 100, "%"),
    ("29463-7", "Body weight", "decimal", 45.0, 110.0, "kg"),
    ("8302-2", "Body height", "integer", 150, 190, "cm"),
]

su = get_user_model().objects.filter(is_superuser=True).first()
assert su, "أنشئ مدير النظام أولاً (createsuperuser)"

client = APIClient()
client.force_authenticate(user=su)
base = CareFixtureBase(client)
base.user = su

# تأكد من وجود الـ ValueSets في قاعدة البيانات (idempotent: لا يكتب فوق الموجود)
call_command("sync_valueset")

encounters = list(
    Encounter.objects.filter(patient__name__startswith=MARKER)
    .select_related("patient")
    .order_by("id")
)
print("زيارات المرضى التجريبيين:", len(encounters))

stats = {k: {"created": 0, "skipped": 0, "failed": 0} for k in KINDS}
unavailable = {}
errors = []
_code_cache = {}


def bump(kind, key):
    stats[kind][key] += 1


def iso_ago(days=0, hours=0):
    return (timezone.now() - timedelta(days=days, hours=hours)).isoformat()


def resolve_codes(slug, terms, must_contain=None):
    """يبحث في الـ ValueSet نفسها ويرجع (قائمة (مصطلح, رمز), سبب_التخطي أو None)."""
    key = (slug, tuple(terms), must_contain)
    if key in _code_cache:
        return _code_cache[key]
    vs = ValueSet.objects.filter(slug=slug).first()
    if vs is None:
        result = ([], f"ValueSet «{slug}» غير موجودة في قاعدة البيانات")
    else:
        found, seen = [], set()
        try:
            for term in terms:
                for hit in vs.search(search=term, count=5):
                    if must_contain and must_contain not in hit.display.lower():
                        continue
                    if hit.code in seen:
                        continue
                    seen.add(hit.code)
                    found.append(
                        (
                            term,
                            {"system": hit.system, "code": hit.code, "display": hit.display},
                        )
                    )
                    break
        except Exception as exc:  # noqa: BLE001
            result = ([], f"تعذّر البحث في «{slug}»: {str(exc)[:200]}")
        else:
            result = (found, None) if found else ([], f"لم يُعثر على رموز في «{slug}»")
    _code_cache[key] = result
    return result


def post_record(kind, url, payload):
    try:
        base.post(url, payload)
        bump(kind, "created")
    except Exception as exc:  # noqa: BLE001
        bump(kind, "failed")
        errors.append(f"[{kind}] {exc}")


def count_present(kind, model):
    """يحسب الزيارات التي لديها سجلات من هذا النوع (تُتخطى) ويرجع الباقي."""
    todo = []
    for enc in encounters:
        if model.objects.filter(encounter=enc).exists():
            bump(kind, "skipped")
        else:
            todo.append(enc)
    return todo


# ---------- التشخيصات ----------
todo = count_present("تشخيص", Condition)
codes, reason = resolve_codes("system-condition-code", CONDITION_TERMS) if todo else ([], None)
if todo and reason:
    unavailable["تشخيص"] = reason
for enc in todo if not reason else []:
    url = reverse("diagnosis-list", kwargs={"patient_external_id": str(enc.patient.external_id)})
    picks = random.sample(codes, k=min(len(codes), random.randint(1, 3)))
    for _term, coding in picks:
        payload = {
            "encounter": str(enc.external_id),
            "clinical_status": random.choice(["active", "active", "resolved"]),
            "verification_status": "confirmed",
            "category": "encounter_diagnosis",
            "severity": random.choice(["mild", "moderate", "severe"]),
            "code": coding,
            "onset": {"onset_datetime": iso_ago(days=random.randint(30, 900))},
            "note": "سجل تشخيص تجريبي",
        }
        post_record("تشخيص", url, payload)

# ---------- الحساسيات ----------
todo = count_present("حساسية", AllergyIntolerance)
allergy_codes, allergy_reason = (
    resolve_codes("system-allergy-code", [t for t, _ in ALLERGY_TERMS]) if todo else ([], None)
)
nka_codes, _nka_reason = (
    resolve_codes("system-allergy-code", [NKA_TERM], must_contain="no known allergy")
    if todo
    else ([], None)
)
allergy_category = dict(ALLERGY_TERMS)
if todo and not allergy_codes and not nka_codes:
    unavailable["حساسية"] = allergy_reason or "لا توجد رموز حساسية متاحة"
for enc in todo if (allergy_codes or nka_codes) else []:
    url = reverse(
        "allergy-intolerance-list",
        kwargs={"patient_external_id": str(enc.patient.external_id)},
    )
    # نحو 70% من المرضى: «لا توجد حساسية معروفة» إن توفر الرمز في الـ ValueSet
    if nka_codes and random.random() < 0.7:  # noqa: PLR2004
        _term, coding = nka_codes[0]
        payload_fields = {
            "category": "medication",
            "criticality": "unable_to_assess",
            "note": "لا توجد حساسية معروفة",
        }
    elif allergy_codes:
        term, coding = random.choice(allergy_codes)
        payload_fields = {
            "category": allergy_category[term],
            "criticality": random.choice(["low", "high"]),
            "note": f"حساسية تجريبية: {term}",
        }
    else:
        continue
    payload = {
        "encounter": str(enc.external_id),
        "clinical_status": "active",
        "verification_status": "confirmed",
        "code": coding,
        "onset": {"onset_datetime": iso_ago(days=random.randint(30, 3000)), "note": ""},
        "recorded_date": iso_ago(days=random.randint(0, 30)),
        "allergy_intolerance_type": "allergy",
        **payload_fields,
    }
    post_record("حساسية", url, payload)

# ---------- العلامات الحيوية ----------
todo = count_present("علامة حيوية", Observation)
for enc in todo:
    url = reverse("observation-list", kwargs={"patient_external_id": str(enc.patient.external_id)})
    effective = iso_ago(hours=random.randint(1, 72))
    for code, display, value_type, low, high, unit in VITALS:
        if value_type == "decimal":
            value = f"{random.uniform(low, high):.1f}"
        else:
            value = str(random.randint(low, high))
        payload = {
            "encounter": str(enc.external_id),
            "status": "final",
            "category": VITAL_CATEGORY,
            "main_code": {"system": LOINC, "code": code, "display": display},
            "effective_datetime": effective,
            "value_type": value_type,
            "value": {"value": value, "unit": {"system": UCUM, "code": unit, "display": unit}},
            "performer": {"type": "user", "id": str(su.external_id)},
            "note": "",
        }
        post_record("علامة حيوية", url, payload)

# ---------- الإجراءات ----------
todo = count_present("إجراء", Procedure)
proc_codes, proc_reason = (
    resolve_codes("system-procedure-code", PROCEDURE_TERMS) if todo else ([], None)
)
if todo and not proc_codes:
    unavailable["إجراء"] = proc_reason or "لا توجد رموز إجراءات متاحة"
for enc in todo if proc_codes else []:
    url = reverse("procedure-list", kwargs={"patient_external_id": str(enc.patient.external_id)})
    _term, coding = random.choice(proc_codes)
    payload = {
        "encounter": str(enc.external_id),
        "status": "completed",
        "category": [random.choice(PROCEDURE_CATEGORIES)],
        "code": coding,
        "occurrence": {"occurrence_datetime": iso_ago(days=random.randint(0, 60), hours=1)},
        "recorded_date": iso_ago(hours=1),
        "outcome": random.choice(["successful", "successful", "partially_successful"]),
        "note": "إجراء تجريبي",
    }
    post_record("إجراء", url, payload)

# ---------- التقرير ----------
print("--- النتائج ---")
for kind in KINDS:
    if kind in unavailable:
        print(f"{kind}: تُخطّي لأن: {unavailable[kind]}")
        continue
    s = stats[kind]
    print(
        f"{kind}: أُنشئ {s['created']} | متخطّى (موجود مسبقاً) {s['skipped']} | فشل {s['failed']}"
    )
if errors:
    print(f"أول {min(MAX_SHOWN_ERRORS, len(errors))} أخطاء:")
    for msg in errors[:MAX_SHOWN_ERRORS]:
        print("-", msg[:ERR_LEN])
print("انتهى. السجلات مرتبطة بزيارات مرضى «", MARKER, "».")
