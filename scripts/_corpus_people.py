"""Synthetic people and identifier generation for the ClauseIQ corpus.

Everything here is fake. Faker with the ``en_IN`` locale, seeded for reproducibility.
No real personal data appears anywhere in this repository.

Two deliberate choices:

* Aadhaar numbers carry **valid Verhoeff checksums** so the checksum validator is
  genuinely exercised rather than trivially satisfied. They **start with 0 or 1**, which
  UIDAI never issues, so none can be a real person's. Extracted text and labels keep only
  the last 4 digits.
* Account numbers are **11 digits, never 12**, so the Aadhaar leak scanner can treat any
  standalone 12-digit run as a real finding rather than a false positive.
"""

from __future__ import annotations

import random
import sys
from datetime import date, timedelta
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from clauseiq.validate.rules import aadhaar_check_digit  # noqa: E402

BANKS = [
    ("State Bank of India", "SBIN"), ("HDFC Bank", "HDFC"), ("ICICI Bank", "ICIC"),
    ("Axis Bank", "UTIB"), ("Punjab National Bank", "PUNB"), ("Bank of Baroda", "BARB"),
    ("Kotak Mahindra Bank", "KKBK"), ("Canara Bank", "CNRB"),
]

INSURERS = [
    "Bharat General Insurance Co. Ltd.", "Sahyog Life Assurance Ltd.",
    "Deccan Health Insurance Ltd.", "Pragati General Insurance Ltd.",
]

UTILITIES = [
    "Maharashtra State Electricity Distribution Co. Ltd.",
    "Tamil Nadu Generation and Distribution Corporation",
    "BSES Rajdhani Power Ltd.", "Telangana Southern Power Distribution Co. Ltd.",
]

HOSPITALS = [
    "Sunrise Multispeciality Hospital", "Shree Krishna Medical Centre",
    "Apex Care Hospital", "Nirmal Nursing Home",
]

GARAGES = [
    "Shree Auto Works", "Kumar Motors Service Centre", "Prime Car Care",
]

LOAN_PURPOSES = ["Home Loan", "Vehicle Loan", "Personal Loan", "Loan Against Property"]
CLAIM_TYPES = ["Health - Hospitalisation", "Motor - Own Damage", "Personal Accident"]


@dataclass
class Person:
    """One synthetic customer, consistent across all of their documents."""

    customer_id: str
    full_name: str
    father_name: str
    gender: str
    dob: str                      # DD/MM/YYYY as printed
    address: str
    city: str
    state: str
    pincode: str
    phone: str
    pan: str
    aadhaar: str                  # full 12 digits; printed on the PDF, masked in extracted text
    passport: str
    bank_name: str
    bank_code: str
    ifsc: str
    account_number: str
    docs: list[str] = field(default_factory=list)

    @property
    def full_address(self) -> str:
        return f"{self.address}, {self.city}, {self.state} - {self.pincode}"


def make_pan(surname: str, rng: random.Random, *, holder: str = "P") -> str:
    """Build a format-valid PAN.

    Layout AAAAA9999A. The 4th character encodes holder category (``P`` = individual);
    the 5th conventionally carries the first letter of the surname.
    """
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    first_three = "".join(rng.choice(letters) for _ in range(3))
    surname_initial = (surname[:1] or "X").upper()
    if surname_initial not in letters:
        surname_initial = "X"
    digits = f"{rng.randint(0, 9999):04d}"
    return f"{first_three}{holder}{surname_initial}{digits}{rng.choice(letters)}"


def make_aadhaar(rng: random.Random, *, valid_checksum: bool = True) -> str:
    """Build a 12-digit Aadhaar that starts with 0 or 1, which UIDAI never issues.

    The first digit is drawn from 2-9 and then reduced to 0 or 1. Drawing it that way uses up
    the same random numbers as the corpus behind the published results did, so every other
    value on every document is still the same.
    """
    base = str(rng.randint(2, 9) % 2) + "".join(str(rng.randint(0, 9)) for _ in range(10))
    check = aadhaar_check_digit(base)
    if not valid_checksum:
        check = (check + rng.randint(1, 9)) % 10
    return base + str(check)


def make_passport(rng: random.Random) -> str:
    """One letter (excluding Q, X, Z) plus 7 digits."""
    return rng.choice("ABCDEFGHJKLMNPRSTUVWY") + f"{rng.randint(0, 9999999):07d}"


def make_ifsc(bank_code: str, rng: random.Random, *, valid: bool = True) -> str:
    """AAAA0XXXXXX. The 5th character is reserved and must be 0."""
    branch = "".join(rng.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789") for _ in range(6))
    fifth = "0" if valid else str(rng.randint(1, 9))
    return f"{bank_code}{fifth}{branch}"


def make_account_number(rng: random.Random) -> str:
    """11 digits. Deliberately not 12, so it can never look like an Aadhaar."""
    return "".join(str(rng.randint(0, 9)) for _ in range(11))


def indian_group(amount: float) -> str:
    """Format a number with Indian digit grouping: 500000 -> '5,00,000'."""
    whole = int(round(amount))
    s = str(abs(whole))
    if len(s) <= 3:
        grouped = s
    else:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        grouped = ",".join(parts + [tail])
    return ("-" if whole < 0 else "") + grouped


def build_people(count: int, seed: int, as_of: "date | None" = None) -> list[Person]:
    """Build ``count`` synthetic customers.

    Three of them deliberately share an address and two share a phone number, so the
    fraud-ring data capture (roadmap item 2) has something real to link on.

    ``as_of`` pins the reference date for ages. Faker's ``date_of_birth`` is computed
    relative to the wall clock, so leaving it unpinned made every date of birth shift by
    one day per day elapsed, and regenerating the corpus produced different documents even
    with the same seed. That quietly breaks the claim that the corpus and therefore the
    published numbers are reproducible, which is the one claim this project most needs to
    be true.
    """
    from faker import Faker
    from faker.providers.date_time import change_year

    Faker.seed(seed)
    fake = Faker("en_IN")
    rng = random.Random(seed)
    reference = as_of or date.today()

    people: list[Person] = []
    for i in range(count):
        gender = rng.choice(["Male", "Female"])
        name = fake.name_male() if gender == "Male" else fake.name_female()
        name = name.replace("Dr. ", "").replace("Mr. ", "").replace("Mrs. ", "")
        name = name.replace("Ms. ", "").replace("Miss ", "")
        surname = name.split()[-1]
        bank_name, bank_code = rng.choice(BANKS)
        # Faker's date_of_birth helper derives its range from the wall clock, which made
        # every date of birth shift by one day per day elapsed and broke corpus
        # reproducibility. This replicates exactly what that helper does, but against the
        # pinned reference date: same range computation, same draw from the same seeded
        # generator, so the values are identical to what the helper produced on the day
        # the corpus was first built.
        start_date = change_year(reference, -(68 + 1))
        end_date = change_year(reference, -21)
        dob = fake.date_time_ad(
            start_datetime=start_date, end_datetime=end_date
        ).date()
        if dob == start_date:
            dob = dob + timedelta(days=1)
        people.append(
            Person(
                customer_id=f"CUST{i + 1:04d}",
                full_name=name,
                father_name=fake.name_male().replace("Dr. ", "").replace("Mr. ", ""),
                gender=gender,
                dob=dob.strftime("%d/%m/%Y"),
                address=f"{rng.randint(1, 240)}{rng.choice(['', 'A', 'B', 'C'])}, "
                        f"{fake.street_name()}",
                city=fake.city(),
                state=rng.choice(
                    ["Maharashtra", "Karnataka", "Telangana", "Tamil Nadu",
                     "Delhi", "Gujarat", "West Bengal", "Odisha"]
                ),
                pincode=f"{rng.randint(110001, 799999)}",
                phone=f"9{rng.randint(100000000, 999999999)}",
                pan=make_pan(surname, rng),
                aadhaar=make_aadhaar(rng),
                passport=make_passport(rng),
                bank_name=bank_name,
                bank_code=bank_code,
                ifsc=make_ifsc(bank_code, rng),
                account_number=make_account_number(rng),
            )
        )

    # Seed the fraud-ring signal: a shared address across three customers and a shared
    # phone across two. Nothing in the MVP acts on this; it exists to be linked later.
    if len(people) >= 6:
        shared_addr, shared_city = people[0].address, people[0].city
        shared_state, shared_pin = people[0].state, people[0].pincode
        for p in (people[3], people[5]):
            p.address, p.city, p.state, p.pincode = (
                shared_addr, shared_city, shared_state, shared_pin
            )
        people[4].phone = people[1].phone

    return people
