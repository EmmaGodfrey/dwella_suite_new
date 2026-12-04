import re

ZAMBIA_CODE = "260"

# First two digits of the nine-digit Zambian mobile number (after 0 / 260).
# Zambia has no mobile number portability (confirmed by the owner, Dec 2026), so the
# prefix identifies the network and nobody is asked to choose it. If portability
# is ever introduced this inference must be revisited.
# Listed: 07x/09x plus the newer 055/056/057 ranges (added at the owner's request, Dec
# 2026). Other prefixes such as 098 are left out on purpose: they return None and
# the number is refused (never a manual pick). Add a range here once it is verified.
OPERATOR_PREFIXES = {
    "mtn": ("96", "76", "56"),
    "airtel": ("97", "77", "57"),
    "zamtel": ("95", "75", "55"),
}
OPERATORS = tuple(OPERATOR_PREFIXES)
OPERATOR_LABELS = {"mtn": "MTN", "airtel": "Airtel", "zamtel": "Zamtel"}
_PREFIX_TO_OPERATOR = {p: name for name, prefixes in OPERATOR_PREFIXES.items() for p in prefixes}


def normalize_phone_number(value):
    """Return `value` as E.164, reading local numbers as Zambian.

    Accepts `0971234567`, `971234567`, `260971234567`, `00260971234567` and
    `+260 97 123 4567` style input (spaces, dashes, dots and brackets ignored),
    plus any other `+<country><number>`. Returns None when the result is not a
    plausible phone number.
    """
    text = str(value or "").strip()
    # Only digits, a leading "+", and spaces, dashes, dots or brackets are phone
    # formatting. Anything else (letters, symbols) means this is not a number.
    if not re.fullmatch(r"\+?[0-9\s().-]+", text):
        return None
    raw = re.sub(r"[\s().-]", "", text)
    has_plus = raw.startswith("+") or raw.startswith("00")
    digits = re.sub(r"[^0-9]", "", raw)
    if raw.startswith("00"):
        digits = digits[2:]

    if not has_plus:
        if digits.startswith("0") and len(digits) == 10:
            digits = ZAMBIA_CODE + digits[1:]
        elif len(digits) == 9:
            digits = ZAMBIA_CODE + digits

    if digits.startswith(ZAMBIA_CODE):
        return f"+{digits}" if len(digits) == 12 else None
    if has_plus and 8 <= len(digits) <= 15 and digits[0] != "0":
        return f"+{digits}"
    return None


def normalize_zambian_mobile(value):
    """E.164 for a Zambian mobile number (07x, 09x or 055-057), else None.

    Stricter than `normalize_phone_number`: landlines, other countries and
    malformed input are refused. Used wherever a number must be a mobile wallet.
    """
    phone = normalize_phone_number(value)
    return phone if phone and re.fullmatch(r"\+260(?:5[567][0-9]{7}|[79][0-9]{8})", phone) else None


def detect_operator(value):
    """Return "mtn", "airtel" or "zamtel" for a Zambian mobile number, else None.

    Reads 096/076 as MTN, 097/077 as Airtel and 095/075 as Zamtel,
    in any format `normalize_phone_number` understands.
    """
    phone = normalize_phone_number(value)
    if not phone or not phone.startswith(f"+{ZAMBIA_CODE}"):
        return None
    return _PREFIX_TO_OPERATOR.get(phone[4:6])
