"""Seed development data: users for every role, customers (with consent records), policies per
category, demo claims and the identity-verification example (Naveen Reddy).

    python -m app.database.seed            # after `alembic upgrade head`
    python -m app.database.seed --create-all   # quick start without Alembic (e.g. SQLite)

All data is fictitious.
"""
from __future__ import annotations

import random
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select

from app.database.session import Base, SessionLocal, engine
from app.models import Claim, ClaimDecision, Customer, InsurancePolicy, InsuranceProduct, User
from app.models.enums import ClaimStatus, DocumentType, InsuranceCategory, OfficerDecision, Recommendation, UserRole
from app.schemas.claim import ClaimCreate
from app.schemas.customer import CustomerCreate
from app.services import biometrics
from app.services import documents as doc_service
from app.services.claims import ClaimService
from app.services.customers import CustomerService

SAMPLES = Path(__file__).resolve().parents[3] / "sample_documents"

USERS = [
    ("admin@insureverify.dev", "Asha Admin", UserRole.ADMIN),
    ("officer@insureverify.dev", "Omar Officer", UserRole.CLAIMS_OFFICER),
    ("analyst@insureverify.dev", "Anita Analyst", UserRole.CLAIMS_ANALYST),
    ("underwriter@insureverify.dev", "Uma Underwriter", UserRole.UNDERWRITER),
    ("investigator@insureverify.dev", "Ivan Investigator", UserRole.FRAUD_INVESTIGATOR),
    ("auditor@insureverify.dev", "Audrey Auditor", UserRole.AUDITOR),
    ("viewer@insureverify.dev", "Victor Viewer", UserRole.VIEWER),
]

POLICIES = [
    dict(policy_number="HLT-2026-0001", category=InsuranceCategory.HEALTH, product_name="CarePlus Family Floater",
         holder_name="Priya Sharma", sum_insured=Decimal("500000"), deductible=Decimal("0"),
         start_date=date(2026, 1, 1), end_date=date(2026, 12, 31),
         terms={"initial_waiting_days": 30, "specific_waiting": {"cataract": 730, "hernia": 730},
                "exclusions": ["cosmetic", "self-inflicted", "infertility"], "copay_percent": 10, "reporting_window_days": 30}),
    dict(policy_number="MOT-2026-0042", category=InsuranceCategory.VEHICLE, product_name="DriveSecure Comprehensive",
         holder_name="Arjun Mehta", sum_insured=Decimal("650000"), deductible=Decimal("1000"),
         start_date=date(2026, 3, 1), end_date=date(2027, 2, 28),
         terms={"insured_vehicle_registration": "KA05MN4321", "exclusions": ["racing", "drunk"], "reporting_window_days": 7}),
    dict(policy_number="LIF-2024-0310", category=InsuranceCategory.LIFE, product_name="TermShield 1Cr",
         holder_name="Ramesh Iyer", sum_insured=Decimal("10000000"), start_date=date(2024, 6, 1), end_date=date(2054, 5, 31),
         terms={"suicide_exclusion_days": 365, "contestability_days": 1095, "nominee_name": "Lakshmi Iyer"}),
    dict(policy_number="TRV-2026-0777", category=InsuranceCategory.TRAVEL, product_name="GlobeTrotter Single Trip",
         holder_name="Neha Kapoor", sum_insured=Decimal("2000000"), start_date=date(2026, 10, 1), end_date=date(2026, 10, 15),
         terms={"trip_start": "2026-10-01", "trip_end": "2026-10-15",
                "covered_perils": ["medical", "baggage", "delay", "cancellation"]}),
    dict(policy_number="PRP-2026-0115", category=InsuranceCategory.PROPERTY, product_name="HomeGuard Standard Fire",
         holder_name="Kiran Rao", sum_insured=Decimal("7500000"), deductible=Decimal("10000"),
         start_date=date(2026, 4, 1), end_date=date(2027, 3, 31),
         terms={"insured_address": "14 Lake View Road, Pune", "covered_perils": ["fire", "lightning", "flood", "burglary"]}),
    dict(policy_number="OTH-2026-0009", category=InsuranceCategory.OTHER, product_name="Gadget Protect",
         holder_name="Sam Joseph", sum_insured=Decimal("120000"), start_date=date(2026, 2, 1), end_date=date(2027, 1, 31), terms={}),
    dict(policy_number="HLT-2026-0101", category=InsuranceCategory.HEALTH, product_name="CarePlus Individual",
         holder_name="N. Reddy", sum_insured=Decimal("300000"), deductible=Decimal("0"),
         start_date=date(2026, 1, 1), end_date=date(2026, 12, 31),
         terms={"initial_waiting_days": 30, "copay_percent": 10, "reporting_window_days": 30}),
]

# Fictitious customers. Identifier numbers are synthetic (valid format/checksum, not issued to anyone).
CUSTOMERS = [
    dict(full_name="Priya Sharma", date_of_birth=date(1992, 2, 14), email="priya@example.com", city="Mumbai",
         state="Maharashtra", pan_number="BXZPS4821L", biometric_consent=True, policies=["HLT-2026-0001"]),
    dict(full_name="Arjun Mehta", date_of_birth=date(1985, 11, 2), city="Bengaluru", state="Karnataka",
         policies=["MOT-2026-0042"]),
    dict(full_name="Ramesh Iyer", date_of_birth=date(1969, 7, 9), city="Chennai", state="Tamil Nadu",
         policies=["LIF-2024-0310"]),
    dict(full_name="Naveen Reddy", date_of_birth=date(1990, 8, 14), city="Bengaluru", state="Karnataka",
         address_line="12 MG Road", postal_code="560001", aadhaar_number="2345 6789 0124", pan_number="ABCPR1234K",
         biometric_consent=True, policies=["HLT-2026-0101"]),
]

# Demonstration products. They carry no underwriting rules: eligibility stays INSUFFICIENT_RULES
# until an authorised user publishes a rule version for the product.
PRODUCTS = [
    dict(code="TERM-LIFE-DEMO", name="Synthetic Term Life (demo)", category=InsuranceCategory.LIFE,
         description="Demonstration product for medical underwriting. Not a real insurance product."),
    dict(code="HEALTH-DEMO", name="Synthetic Health Cover (demo)", category=InsuranceCategory.HEALTH,
         description="Demonstration product for medical underwriting. Not a real insurance product."),
]


def ensure_products(db) -> int:
    """Idempotent: adds missing demo products (also on databases seeded before they existed)."""
    have = set(db.scalars(select(InsuranceProduct.code)).all())
    new = [InsuranceProduct(**p) for p in PRODUCTS if p["code"] not in have]
    db.add_all(new)
    db.commit()
    return len(new)


def run(create_all: bool = False) -> None:
    if create_all:
        Base.metadata.create_all(engine)
    db = SessionLocal()
    try:
        if added := ensure_products(db):
            print(f"Added {added} demo insurance product(s)")
        if db.scalar(select(User).limit(1)):
            if not db.scalar(select(User).where(User.role == UserRole.UNDERWRITER)):
                db.add(User(**dict(zip(("email", "display_name", "role"),
                                       next(u for u in USERS if u[2] == UserRole.UNDERWRITER)))))
                db.commit()
                print("Added the underwriter demo user")
            print("Database already seeded - skipping")
            return
        users = {}
        for email, name, role in USERS:
            users[role] = User(email=email, display_name=name, role=role)
            db.add(users[role])
        policies = {p["policy_number"]: InsurancePolicy(**p) for p in POLICIES}
        db.add_all(policies.values())
        db.commit()

        analyst, officer = users[UserRole.CLAIMS_ANALYST], users[UserRole.CLAIMS_OFFICER]
        customers: dict[str, Customer] = {}
        for spec in CUSTOMERS:
            spec = dict(spec)
            numbers = spec.pop("policies")
            c = CustomerService(db).create(CustomerCreate(**spec, consent_method="signed_form"), analyst)
            customers[c.full_name] = c
            for n in numbers:
                policies[n].customer_id = c.id
        db.commit()
        svc = ClaimService(db)
        _history(db, svc, analyst, officer)

        # Demo claims with real documents run through the full pipeline.
        if not (SAMPLES / "health_hospital_bill.pdf").exists():
            sys.path.insert(0, str(SAMPLES))
            import generate  # type: ignore

            generate.build(SAMPLES)

        health = svc.create(ClaimCreate(category=InsuranceCategory.HEALTH, policy_number="HLT-2026-0001",
                                        claimant_name="Priya Sharma", claimant_email="priya@example.com",
                                        customer_id=customers["Priya Sharma"].id,
                                        incident_date=date(2026, 11, 3), claim_amount=Decimal("84500"),
                                        description="Emergency admission for acute appendicitis; laparoscopic surgery.",
                                        details={"hospital_name": "City Care Hospital", "patient_name": "Priya Sharma"}), analyst)
        _attach(db, svc, health, analyst, [("health_claim_form.pdf", DocumentType.CLAIM_FORM),
                                           ("health_hospital_bill.pdf", DocumentType.HOSPITAL_BILL),
                                           ("health_discharge_summary.pdf", DocumentType.DISCHARGE_SUMMARY),
                                           ("health_id_proof.pdf", DocumentType.ID_PROOF)])

        vehicle = svc.create(ClaimCreate(category=InsuranceCategory.VEHICLE, policy_number="MOT-2026-0042",
                                         claimant_name="Arjun Mehta", incident_date=date(2026, 12, 12),
                                         customer_id=customers["Arjun Mehta"].id,
                                         claim_amount=Decimal("65000"),
                                         description="Front bumper and headlamp damaged in a collision with a divider.",
                                         details={"vehicle_registration": "KA05MN4321"}), analyst)
        _attach(db, svc, vehicle, analyst, [("vehicle_claim_form.pdf", DocumentType.CLAIM_FORM),
                                            ("vehicle_rc.pdf", DocumentType.VEHICLE_REGISTRATION),
                                            ("vehicle_dl.pdf", DocumentType.DRIVING_LICENSE),
                                            ("vehicle_repair_estimate.pdf", DocumentType.REPAIR_ESTIMATE)])

        life = svc.create(ClaimCreate(category=InsuranceCategory.LIFE, policy_number="LIF-2024-0310", claimant_name="Lakshmi Iyer",
                               incident_date=date(2026, 12, 2), claim_amount=Decimal("10000000"),
                               description="Death claim - cardiac arrest at home (illness)."), analyst)
        svc.run_assessment(svc.get_or_404(life.id), analyst)  # no documents yet -> additional documents required

        # Identity-verification example from the requirements: ID documents say "Naveen Reddy",
        # the policy says "N. Reddy" (initials), the medical bill (page 2) says "Naveen Kumar".
        naveen = svc.create(ClaimCreate(category=InsuranceCategory.HEALTH, policy_number="HLT-2026-0101",
                                        claimant_name="Naveen Reddy", customer_id=customers["Naveen Reddy"].id,
                                        incident_date=date(2026, 12, 7), claim_amount=Decimal("42300"),
                                        description="Inpatient treatment at Greenleaf Hospital, 7-10 Dec 2026.",
                                        details={"hospital_name": "Greenleaf Hospital", "patient_name": "Naveen Reddy"}), analyst)
        _attach(db, svc, naveen, analyst, [("naveen_aadhaar.pdf", DocumentType.AADHAAR),
                                           ("naveen_pan.pdf", DocumentType.PAN_CARD),
                                           ("naveen_policy.pdf", DocumentType.POLICY_DOCUMENT),
                                           ("naveen_medical_bill.pdf", DocumentType.HOSPITAL_BILL)])
        for claim in (health, vehicle, naveen):
            biometrics.run_identity_verification(db, svc.get_or_404(claim.id), analyst)
        print("Seed complete. Dev users:", ", ".join(e for e, _, _ in USERS))
    finally:
        db.close()


def _attach(db, svc: ClaimService, claim: Claim, user: User, files: list[tuple[str, DocumentType]]) -> None:
    for name, dtype in files:
        data = (SAMPLES / name).read_bytes()
        doc = doc_service.upload_document(db, svc.get_or_404(claim.id), data=data, filename=name,
                                          declared_type="application/pdf", document_type=dtype, user=user)
        doc_service.process_document(doc.id)
    db.expire_all()
    svc.run_assessment(svc.get_or_404(claim.id), user)


def _history(db, svc: ClaimService, analyst: User, officer: User) -> None:
    """Historical, already-decided claims so the dashboard has a year of data."""
    rnd = random.Random(42)
    names = ["Rahul Verma", "Sneha Patil", "Vikram Singh", "Divya Nair", "Imran Khan", "Meera Joshi", "Karthik R",
             "Fatima Sheikh", "Rohan Das", "Pooja Gupta", "Aditya Rao", "Zoya Ali"]
    cats = [InsuranceCategory.HEALTH] * 5 + [InsuranceCategory.VEHICLE] * 4 + [InsuranceCategory.TRAVEL] * 2 + \
           [InsuranceCategory.PROPERTY] * 2 + [InsuranceCategory.LIFE, InsuranceCategory.OTHER]
    today = date.today()
    for i in range(46):
        cat = rnd.choice(cats)
        inc = today - timedelta(days=rnd.randint(20, 360))
        amount = Decimal(rnd.choice([12000, 23500, 48250, 76100, 131000, 254300, 18990, 9400, 61200]))
        rec = rnd.choice([Recommendation.APPROVE] * 5 + [Recommendation.INVESTIGATE, Recommendation.REJECT, Recommendation.MORE_DOCUMENTS])
        status = {Recommendation.APPROVE: ClaimStatus.APPROVED, Recommendation.REJECT: ClaimStatus.REJECTED}.get(rec, rnd.choice(
            [ClaimStatus.UNDER_INVESTIGATION, ClaimStatus.AWAITING_DOCUMENTS, ClaimStatus.AI_ASSESSED]))
        c = Claim(claim_number=svc.repo.next_claim_number(), category=cat, status=status,
                  policy_number=f"HIST-{cat.value[:3].upper()}-{1000 + i}", claimant_name=rnd.choice(names),
                  incident_date=inc, claim_amount=amount, description="Historical claim (seed data)",
                  latest_recommendation=rec, risk_score=round(rnd.uniform(0.02, 0.7), 2), created_by_id=analyst.id)
        db.add(c)
        db.flush()
        if status in (ClaimStatus.APPROVED, ClaimStatus.REJECTED):
            approve = status == ClaimStatus.APPROVED
            c.approved_amount = amount * Decimal("0.9") if approve else None
            db.add(ClaimDecision(claim_id=c.id, decision=OfficerDecision.APPROVE if approve else OfficerDecision.REJECT,
                                 approved_amount=c.approved_amount, reason="Historical decision (seed data).",
                                 ai_recommendation=rec, decided_by_id=officer.id))
        db.commit()


if __name__ == "__main__":
    run(create_all="--create-all" in sys.argv)
