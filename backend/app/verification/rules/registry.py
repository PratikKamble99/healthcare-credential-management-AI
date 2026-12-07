"""The `registry` check (PRD F3: found, matching and active in the government registry).
Pure code; the lookup itself happens before, through `app.registries.domain.lookup`.

unavailable → unknown (never pass); not_found → fail; found → fail when the license isn't
active, the registry's holder isn't the employee, or the registry's expiry date is earlier
than the document's (a later one means renewed, which is fine). No holder name from the
registry → unknown. Details hold outcome, status and problem codes only.
"""

from app.registries.domain import RegistryResult
from app.verification.domain import Check, Extracted
from app.verification.rules.checks import name_score


def registry_check(
    result: RegistryResult, extracted: Extracted, first_name: str, last_name: str, *,
    name_threshold: float, check_name: str = "registry",
) -> Check:  # fmt: skip
    """Also the `npi` check (NPPES): same rules, called with `check_name="npi"` and an
    empty `Extracted` (an NPI record has no expiry date to compare)."""
    detail: dict[str, object] = {"outcome": result.outcome, "registry": result.source}
    if result.outcome == "unavailable":
        return Check(check_name, "gov_api", "unknown", detail)
    if result.outcome == "not_found":
        return Check(check_name, "gov_api", "fail", detail)

    problems = []
    if result.status != "active":
        problems.append(f"status_{result.status}")
    if result.holder_name and name_score(result.holder_name, first_name, last_name) < (
        name_threshold
    ):
        problems.append("name_mismatch")
    if result.expiry_date and extracted.expiry_date and result.expiry_date < extracted.expiry_date:
        problems.append("expiry_earlier_than_document")
    detail |= {"status": result.status, "problems": problems}
    if problems:
        return Check(check_name, "gov_api", "fail", detail)
    if not result.holder_name:  # nothing to match the employee against
        return Check(check_name, "gov_api", "unknown", detail)
    return Check(check_name, "gov_api", "pass", detail)
