"""المرحلة 3: أوامر دوائية وطلبات فحص ونتائج وعمليات جراحية تجريبية.

تعمل على زيارات المرضى الذين اسمهم يبدأ بـ «تجريبي» بعد تشغيل المرحلة 2.
لكل زيارة تُنشأ السجلات التالية إن لم يكن لها سجل من النوع نفسه يحمل
الملاحظة «تجريبي - مرحلة 3» (إعادة التشغيل آمنة ولا تكرّر شيئاً):
- أوامر دوائية (MedicationRequest) مع وصفة (MedicationRequestPrescription)
  الأدوية من مخزون المستشفى الفعلي (ProductKnowledge) ولا تُكتب رموزها يدوياً.
- طلبات فحص (ServiceRequest) للتحاليل والأشعة، ونتائج (DiagnosticReport + Observation)
  للطلبات المكتملة. رموز الطلب والتقرير تُبحث وقت التشغيل داخل الـ ValueSet نفسها،
  ورموز القيم المخبرية LOINC ثابتة كما في المرحلة 2.
- عمليات جراحية (Procedure) لعدد محدود من الزيارات، مع تقرير عملية من قالب
  «تقرير عملية» الموجود في deploy/templates/questionnaires.json.
- زيارات «العناية المشددة» (الزيارات الجارية في أسرّة هذه الوحدة) تأخذ أوامر وفحوصاً أكثر.

الرموز الطبية للـ ValueSet (إجراءات، تصنيف التقارير، إجراءات الجراحة) تحتاج خادم المصطلحات.
إن تعذّر البحث يُتخطى ذلك النوع ويُذكر السبب.

شغّل من داخل الحاوية بعد seed_stage2_clinical.py:
  docker compose cp seed_stage3_orders.py backend:/tmp/seed_stage3_orders.py
  docker compose exec -T backend python manage.py shell -c "exec(open('/tmp/seed_stage3_orders.py', encoding='utf-8').read())"
"""

import random
from datetime import timedelta

from care.emr.models.diagnostic_report import DiagnosticReport
from care.emr.models.encounter import Encounter
from care.emr.models.location import FacilityLocation
from care.emr.models.medication_request import MedicationRequest
from care.emr.models.procedure import Procedure
from care.emr.models.product_knowledge import ProductKnowledge
from care.emr.models.questionnaire import Questionnaire, QuestionnaireResponse
from care.emr.models.service_request import ServiceRequest
from care.emr.models.valueset import ValueSet
from care.emr.resources.encounter.constants import COMPLETED_CHOICES
from care.fixtures.base import CareFixtureBase
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

MARKER = "تجريبي"
NOTE = "تجريبي - مرحلة 3"
SEED = 20261201
ERR_LEN = 300
MAX_SHOWN_ERRORS = 3
ICU_WARD = "العناية المشددة"
SNOMED = "http://snomed.info/sct"
LOINC = "http://loinc.org"
UCUM = "http://unitsofmeasure.org"
OBS_CATEGORY_LAB = {
    "system": "http://terminology.hl7.org/CodeSystem/observation-category",
    "code": "laboratory",
    "display": "Laboratory",
}
SURGERY_CATEGORY = {
    "system": SNOMED,
    "code": "387713003",
    "display": "Surgical procedure (procedure)",
}

random.seed(SEED)

KINDS = ["دواء", "طلب فحص", "نتيجة فحص", "عملية جراحية", "تقرير عملية"]

# ---------- الأدوية: أسماء تُطابق مخزون المستشفى (ProductKnowledge) ----------
MED_GROUPS = {
    "iv": ["Sodium Chloride", "Ringer", "Dextrose"],
    "abx": [
        "Ceftriaxone",
        "Vancomycin",
        "Metronidazole",
        "Piperacillin",
        "Amoxicillin",
    ],
    "gen": [
        "Paracetamol",
        "Omeprazole",
        "Enalapril",
        "Metformin",
        "Salbutamol",
        "Furosemide",
        "Amlodipine",
    ],
}
DOSAGE_TEXT = {
    "iv": ["محلول وريدي بمعدل 80 مل/ساعة", "محلول وريدي بمعدل 125 مل/ساعة"],
    "abx": ["وريدياً كل 12 ساعة لمدة 5 أيام", "وريدياً كل 8 ساعات لمدة 7 أيام"],
    "gen": ["عن طريق الفم مرة يومياً", "عن طريق الفم كل 8 ساعات عند الحاجة"],
}

# ---------- الفحوص: البحث في ValueSet الإجراءات (SNOMED) ----------
# (المفتاح، مصطلح البحث، نص يجب أن يوجد في الاسم، العنوان، الفئة، مفتاح تصنيف التقرير)
LAB_TESTS = [
    {
        "key": "cbc",
        "term": "full blood count",
        "must": "full blood count",
        "title": "صورة دم كاملة (CBC)",
        "category": "laboratory",
        "dr_cat": "lab",
    },
    {
        "key": "crp",
        "term": "C-reactive protein",
        "must": "c-reactive protein",
        "title": "بروتين سي التفاعلي (CRP)",
        "category": "laboratory",
        "dr_cat": "lab",
    },
    {
        "key": "glucose",
        "term": "glucose measurement",
        "must": "glucose",
        "title": "سكر الدم",
        "category": "laboratory",
        "dr_cat": "lab",
    },
    {
        "key": "renal",
        "term": "renal function",
        "must": "renal function",
        "title": "وظائف الكلى",
        "category": "laboratory",
        "dr_cat": "lab",
    },
    {
        "key": "electrolytes",
        "term": "electrolytes",
        "must": "electrolyte",
        "title": "الشوارد (الصوديوم والبوتاسيوم)",
        "category": "laboratory",
        "dr_cat": "lab",
    },
    {
        "key": "ecg",
        "term": "electrocardiogram",
        "must": "electrocardiogram",
        "title": "تخطيط القلب الكهربائي (ECG)",
        "category": "imaging",
        "dr_cat": "ecg",
    },
    {
        "key": "cxr",
        "term": "chest x-ray",
        "must": "chest x-ray",
        "title": "أشعة سينية للصدر",
        "category": "imaging",
        "dr_cat": "rad",
    },
]
# تصنيفات التقرير من ValueSet الأقسام التشخيصية (جدول HL7 v2-0074)
DR_CATEGORY_TERMS = [
    ("lab", "laboratory", "laborator"),
    ("ecg", "electrocardiac", "electrocardi"),
    ("rad", "radiology", "radiolog"),
]
# قيم LOINC ثابتة (كما في المرحلة 2): (الرمز، الاسم، نوع القيمة، أدنى، أعلى، الوحدة)
LAB_RESULTS = {
    "cbc": [
        ("718-7", "Hemoglobin", "decimal", 12.0, 16.0, "g/dL"),
        ("6690-2", "Leukocytes", "decimal", 4.0, 11.0, "10*3/uL"),
        ("777-3", "Platelets", "integer", 150, 400, "10*3/uL"),
    ],
    "crp": [("1988-5", "C reactive protein", "decimal", 0.5, 8.0, "mg/L")],
    "glucose": [("2345-7", "Glucose", "integer", 70, 140, "mg/dL")],
    "renal": [
        ("2160-0", "Creatinine", "decimal", 0.6, 1.3, "mg/dL"),
        ("3094-0", "Urea nitrogen", "integer", 7, 20, "mg/dL"),
    ],
    "electrolytes": [
        ("2951-2", "Sodium", "integer", 135, 145, "mmol/L"),
        ("2823-3", "Potassium", "decimal", 3.5, 5.0, "mmol/L"),
    ],
}
LAB_CONCLUSIONS = {
    "ecg": "إيقاع جيبي منتظم دون تغيّرات حادة في تخطيط القلب",
    "cxr": "لا توجد علامات التهاب رئوي حاد في صورة الصدر",
}

# ---------- العمليات: البحث في ValueSet الإجراءات (SNOMED) ----------
SURGERY_WARD = [
    {
        "key": "appendectomy",
        "term": "appendicectomy",
        "must": "appendic",
        "title": "استئصال الزائدة الدودية",
    },
    {
        "key": "cholecystectomy",
        "term": "cholecystectomy",
        "must": "cholecyst",
        "title": "استئصال المرارة بالمنظار",
    },
    {
        "key": "hernia",
        "term": "hernia repair",
        "must": "hernia",
        "title": "إصلاح فتق البطن",
    },
]
SURGERY_ICU = [
    {
        "key": "laparotomy",
        "term": "exploratory laparotomy",
        "must": "laparotomy",
        "title": "شق بطني استكشافي",
    },
    {
        "key": "tracheostomy",
        "term": "tracheostomy",
        "must": "tracheostomy",
        "title": "فتح القصبة الهوائية",
    },
]
SURGERY_ALL = SURGERY_WARD + SURGERY_ICU
SURGERY_TOTAL = 7
SURGERY_ICU_MAX = 2

su = get_user_model().objects.filter(is_superuser=True).first()
assert su, "أنشئ مدير النظام أولاً (createsuperuser)"

client = APIClient()
client.force_authenticate(user=su)
base = CareFixtureBase(client)
base.user = su

call_command("sync_valueset")

encounters = list(
    Encounter.objects.filter(patient__name__startswith=MARKER)
    .select_related("patient", "facility")
    .order_by("id")
)
print("زيارات المرضى التجريبيين:", len(encounters))

icu_enc_ids = set(
    FacilityLocation.objects.filter(
        parent__name=ICU_WARD, current_encounter__isnull=False
    ).values_list("current_encounter_id", flat=True)
)
icu_encounters = [e for e in encounters if e.id in icu_enc_ids]
print("زيارات العناية المشددة (مرتبطة بأسرّة حالية):", len(icu_encounters))

stats = {k: {"created": 0, "skipped": 0, "failed": 0, "closed": 0} for k in KINDS}
unavailable = {}
errors = []
_resolved = {}
_products = {}


def bump(kind, key):
    stats[kind][key] += 1


def iso_ago(days=0, hours=0):
    return (timezone.now() - timedelta(days=days, hours=hours)).isoformat()


def enc_rng(kind, enc):
    """عشوائية حتمية لكل زيارة ونوع، فلا تتغيّر القيم عند إعادة التشغيل."""
    return random.Random(f"{SEED}:{kind}:{enc.id}")


def record_error(kind, exc):
    bump(kind, "failed")
    errors.append(f"[{kind}] {exc}")


def post_record(kind, url, payload, count=True):
    try:
        result = base.post(url, payload)
    except Exception as exc:
        record_error(kind, exc)
        return None
    if count:
        bump(kind, "created")
    return result


def patch_record(kind, url, payload):
    try:
        base.patch(url, payload)
    except Exception as exc:
        record_error(kind, exc)
        return False
    return True


def resolve_codes(slug, specs):
    """يبحث في الـ ValueSet نفسها التي يتحقق منها الـ API.

    specs: قائمة (المفتاح، المصطلح، نص يجب أن يوجد في الاسم بحروف صغيرة).
    يرجع (قاموس المفتاح -> الرمز، سبب_التخطي أو None).
    """
    cache_key = (slug, tuple(specs))
    if cache_key in _resolved:
        return _resolved[cache_key]
    vs = ValueSet.objects.filter(slug=slug).first()
    if vs is None:
        result = (
            {},
            "قائمة الرموز المطلوبة غير موجودة في قاعدة البيانات (شغّل مزامنة القوائم)",
        )
        _resolved[cache_key] = result
        return result
    found = {}
    try:
        for key, term, must in specs:
            for hit in vs.search(search=term, count=10):
                if must and must not in (hit.display or "").lower():
                    continue
                found[key] = {
                    "system": hit.system,
                    "code": hit.code,
                    "display": hit.display,
                }
                break
    except Exception as exc:
        result = (
            found,
            f"تعذّر البحث في قائمة الرموز (خادم المصطلحات غير متاح): {str(exc)[:200]}",
        )
    else:
        result = (found, None if found else "لم يُعثر على رموز مطابقة في قائمة الرموز")
    _resolved[cache_key] = result
    return result


def is_open(enc):
    """الزيارة المغلقة (مكتملة/ملغاة/خاطئة/متوقفة) لا تقبل كتابة سريرية في الـ API."""
    return enc.status not in COMPLETED_CHOICES


def count_present(kind, model):
    """يحسب الزيارات التي لديها سجل بالملاحظة نفسها (تُتخطى) والمغلقة (تُتخطى)، ويرجع المفتوحة."""
    todo = []
    for enc in encounters:
        if model.objects.filter(encounter=enc, note=NOTE).exists():
            bump(kind, "skipped")
        elif not is_open(enc):
            bump(kind, "closed")
        else:
            todo.append(enc)
    return todo


def products_for(facility):
    """أدوية المخزون المفعّلة المتاحة لهذه المستشفى، مجمّعة حسب الدور العلاجي."""
    if facility.id in _products:
        return _products[facility.id]
    qs = (
        ProductKnowledge.objects.filter(product_type="medication", status="active")
        .filter(Q(facility=facility) | Q(facility__isnull=True))
        .order_by("id")
    )
    groups = {}
    for group, names in MED_GROUPS.items():
        picked = []
        for name in names:
            pk = qs.filter(name__icontains=name).first()
            if pk and pk.id not in {p.id for p in picked}:
                picked.append(pk)
        groups[group] = picked
    _products[facility.id] = groups
    return groups


def med_plan(enc, icu):
    groups = products_for(enc.facility)
    rng = enc_rng("دواء", enc)
    if icu:
        chosen = []
        for group in ("iv", "abx"):
            if groups[group]:
                chosen.append((group, rng.choice(groups[group])))
        taken = {p.id for _g, p in chosen}
        pool = [
            (g, p) for g in ("iv", "abx", "gen") for p in groups[g] if p.id not in taken
        ]
        rng.shuffle(pool)
        want = rng.randint(4, 6)
        chosen.extend(pool[: max(0, want - len(chosen))])
    else:
        pool = [("gen", p) for p in groups["gen"]]
        rng.shuffle(pool)
        chosen = pool[: rng.randint(1, 3)]
    return chosen, rng


def question_ids(questionnaire):
    """خريطة link_id -> id لأسئلة القالب (تُقرأ من القالب نفسه)."""
    out = {}

    def walk(items):
        for item in items or []:
            if isinstance(item, dict):
                if item.get("link_id") and item.get("id"):
                    out[item["link_id"]] = item["id"]
                walk(item.get("questions"))

    walk(questionnaire.questions)
    return out


# ---------- الأدوية ----------
if encounters and not any(
    any(products_for(f).values()) for f in {e.facility for e in encounters}
):
    unavailable["دواء"] = "لا توجد أدوية مفعّلة في مخزون المستشفى (ProductKnowledge)"
todo = count_present("دواء", MedicationRequest)
for enc in todo if "دواء" not in unavailable else []:
    icu = enc.id in icu_enc_ids
    chosen, rng = med_plan(enc, icu)
    if not chosen:
        continue
    url = reverse(
        "medication-request-list",
        kwargs={"patient_external_id": str(enc.patient.external_id)},
    )
    for group, product in chosen:
        payload = {
            "encounter": str(enc.external_id),
            "status": "active",
            "intent": "order",
            "category": "inpatient",
            "priority": "urgent" if (icu and group == "abx") else "routine",
            "do_not_perform": False,
            "requested_product": str(product.external_id),
            "dosage_instruction": [
                {
                    "sequence": 1,
                    "text": rng.choice(DOSAGE_TEXT[group]),
                    "as_needed_boolean": False,
                }
            ],
            "authored_on": iso_ago(hours=rng.randint(1, 96)),
            "note": NOTE,
            "create_prescription": {
                "name": "وصفة تجريبية",
                "note": NOTE,
                "alternate_identifier": f"RX3-{enc.id}",
            },
        }
        post_record("دواء", url, payload)

# ---------- طلبات الفحص والنتائج ----------
lab_codes, lab_reason = resolve_codes(
    "system-procedure-code",
    [(t["key"], t["term"], t["must"]) for t in LAB_TESTS],
)
dr_codes, dr_reason = resolve_codes(
    "system-diagnostic-service-sections-code",
    DR_CATEGORY_TERMS,
)
if not lab_codes:
    unavailable["طلب فحص"] = lab_reason or "لا توجد رموز فحوص متاحة"
todo = count_present("طلب فحص", ServiceRequest)
for enc in todo if "طلب فحص" not in unavailable else []:
    icu = enc.id in icu_enc_ids
    rng = enc_rng("طلب فحص", enc)
    available = [t for t in LAB_TESTS if t["key"] in lab_codes]
    count = rng.randint(5, 6) if icu else rng.randint(1, 3)
    tests = rng.sample(available, k=min(count, len(available)))
    sr_url = reverse(
        "service_request-list",
        kwargs={"facility_external_id": str(enc.facility.external_id)},
    )
    for test in tests:
        completed = rng.random() < (0.75 if icu else 0.6)
        sr = post_record(
            "طلب فحص",
            sr_url,
            {
                "encounter": str(enc.external_id),
                "title": test["title"],
                "status": "active",
                "intent": "order",
                "priority": "urgent" if icu else "routine",
                "category": test["category"],
                "do_not_perform": False,
                "note": NOTE,
                "code": lab_codes[test["key"]],
                "occurance": iso_ago(hours=rng.randint(2, 72)),
            },
        )
        if sr is None or not completed:
            continue
        dr_key = test["dr_cat"]
        if dr_key not in dr_codes:
            unavailable.setdefault(
                "نتيجة فحص", dr_reason or "لم يُعثر على تصنيف التقرير المطلوب"
            )
            continue
        pid = str(enc.patient.external_id)
        conclusion = LAB_CONCLUSIONS.get(test["key"])
        dr = post_record(
            "نتيجة فحص",
            reverse("diagnostic_report-list", kwargs={"patient_external_id": pid}),
            {
                "service_request": sr.id,
                "status": "registered",
                "category": dr_codes[dr_key],
                "note": NOTE,
                **({"conclusion": conclusion} if conclusion else {}),
            },
        )
        if dr is None:
            continue
        dr_url = reverse(
            "diagnostic_report-detail",
            kwargs={"patient_external_id": pid, "external_id": dr.id},
        )
        items = []
        effective = iso_ago(hours=rng.randint(1, 48))
        for code, display, value_type, low, high, unit in LAB_RESULTS.get(
            test["key"], []
        ):
            if value_type == "decimal":
                value = f"{rng.uniform(low, high):.1f}"
            else:
                value = str(rng.randint(int(low), int(high)))
            items.append(
                {
                    "observation": {
                        "status": "final",
                        "category": OBS_CATEGORY_LAB,
                        "main_code": {
                            "system": LOINC,
                            "code": code,
                            "display": display,
                        },
                        "effective_datetime": effective,
                        "value_type": value_type,
                        "value": {
                            "value": value,
                            "unit": {"system": UCUM, "code": unit, "display": unit},
                        },
                        "note": "",
                    }
                }
            )
        if items:
            try:
                base.post(
                    reverse(
                        "diagnostic_report-upsert-observations",
                        kwargs={"patient_external_id": pid, "external_id": dr.id},
                    ),
                    {"observations": items},
                )
            except Exception as exc:
                record_error("نتيجة فحص", exc)
                continue
        final_payload = {"status": "final", "category": dr_codes[dr_key]}
        if conclusion:
            final_payload["conclusion"] = conclusion
        patch_record("نتيجة فحص", dr_url, final_payload)
        try:
            base.post(
                reverse(
                    "service_request-complete",
                    kwargs={
                        "facility_external_id": str(enc.facility.external_id),
                        "external_id": sr.id,
                    },
                ),
                {},
            )
        except Exception as exc:
            record_error("طلب فحص", exc)

# ---------- العمليات الجراحية وتقرير العملية ----------
surg_codes, surg_reason = resolve_codes(
    "system-procedure-code",
    [(s["key"], s["term"], s["must"]) for s in SURGERY_ALL],
)
surg_rng = random.Random(f"{SEED}:surgery-select")
open_icu = [e for e in icu_encounters if is_open(e)]
open_others = [e for e in encounters if e.id not in icu_enc_ids and is_open(e)]
icu_pick = surg_rng.sample(open_icu, k=min(SURGERY_ICU_MAX, len(open_icu)))
other_pick = surg_rng.sample(
    open_others, k=min(SURGERY_TOTAL - len(icu_pick), len(open_others))
)
surgery_plan = []
for enc in icu_pick + other_pick:
    rng = enc_rng("عملية جراحية", enc)
    icu = enc.id in icu_enc_ids
    pool = [s for s in (SURGERY_ICU if icu else SURGERY_WARD) if s["key"] in surg_codes]
    if not pool:
        continue
    spec = rng.choice(pool)
    surgery_plan.append(
        {
            "enc": enc,
            "spec": spec,
            "days": rng.randint(1, 40),
            "outcome": rng.choice(
                ["partially_successful", "successful"]
                if icu
                else ["successful", "successful", "partially_successful"]
            ),
        }
    )
if not surg_codes:
    unavailable["عملية جراحية"] = surg_reason or "لا توجد رموز إجراءات جراحية متاحة"
    unavailable["تقرير عملية"] = "لا توجد عمليات جراحية لربط التقرير بها"

for plan in surgery_plan if "عملية جراحية" not in unavailable else []:
    enc = plan["enc"]
    spec = plan["spec"]
    occurred = timezone.now() - timedelta(days=plan["days"], hours=3)
    if Procedure.objects.filter(encounter=enc, note=NOTE).exists():
        bump("عملية جراحية", "skipped")
    else:
        post_record(
            "عملية جراحية",
            reverse(
                "procedure-list",
                kwargs={"patient_external_id": str(enc.patient.external_id)},
            ),
            {
                "encounter": str(enc.external_id),
                "status": "completed",
                "category": [SURGERY_CATEGORY],
                "code": surg_codes[spec["key"]],
                "occurrence": {"occurrence_datetime": occurred.isoformat()},
                "recorded_date": iso_ago(hours=1),
                "outcome": plan["outcome"],
                "note": NOTE,
            },
        )

    if "تقرير عملية" in unavailable:
        continue
    if QuestionnaireResponse.objects.filter(
        encounter=enc, questionnaire__slug="operation-report"
    ).exists():
        bump("تقرير عملية", "skipped")
        continue
    if not Procedure.objects.filter(encounter=enc, note=NOTE).exists():
        continue
    template = Questionnaire.objects.filter(
        slug="operation-report",
        facility=enc.facility,
        auth_context="facility",
        latest_revision__isnull=True,
        deleted=False,
    ).first()
    if template is None:
        unavailable["تقرير عملية"] = (
            "قالب «تقرير عملية» غير موجود لهذه المستشفى (شغّل تحميل القوالب أولاً)"
        )
        continue
    ids = question_ids(template)
    rng = enc_rng("تقرير عملية", enc)
    answers = {
        "procedure": spec["title"],
        "date": occurred.date().isoformat(),
        "surgeon": "الجراح تجريبي",
        "anesthesiologist": "المخدِّر تجريبي",
        "duration-min": str(rng.randint(45, 180)),
        "procedure-details": f"وصف تجريبي للإجراء - {NOTE}",
        "complications": "لا توجد مضاعفات تُذكر",
        "post-op-recommendations": "متابعة العلامات الحيوية ومراجعة الجرح بعد 48 ساعة",
    }
    results = [
        {"question_id": str(ids[link]), "values": [{"value": value}]}
        for link, value in answers.items()
        if link in ids
    ]
    post_record(
        "تقرير عملية",
        reverse(
            "questionnaire-submit", kwargs={"external_id": str(template.external_id)}
        ),
        {
            "resource_id": str(enc.external_id),
            "patient": str(enc.patient.external_id),
            "encounter": str(enc.external_id),
            "results": results,
        },
    )

# ---------- التقرير ----------
print("--- النتائج ---")
for kind in KINDS:
    s = stats[kind]
    if kind in unavailable:
        print(f"{kind}: تُخطّي لأن: {unavailable[kind]}")
        if not s["created"]:
            continue
    print(
        f"{kind}: أُنشئ {s['created']} | متخطّى (موجود مسبقاً) {s['skipped']} | "
        f"متخطّى (زيارة مغلقة) {s['closed']} | فشل {s['failed']}"
    )
for enc in icu_encounters:
    print(
        "العناية المشددة - زيارة",
        enc.id,
        "| أوامر دوائية:",
        MedicationRequest.objects.filter(encounter=enc, note=NOTE).count(),
        "| طلبات فحص:",
        ServiceRequest.objects.filter(encounter=enc, note=NOTE).count(),
        "| تقارير فحص:",
        DiagnosticReport.objects.filter(encounter=enc, note=NOTE).count(),
        "| عمليات:",
        Procedure.objects.filter(encounter=enc, note=NOTE).count(),
    )
if errors:
    print(f"أول {min(MAX_SHOWN_ERRORS, len(errors))} أخطاء:")
    for msg in errors[:MAX_SHOWN_ERRORS]:
        print("-", msg[:ERR_LEN])
print("انتهى. السجلات مرتبطة بزيارات مرضى «", MARKER, "».")
