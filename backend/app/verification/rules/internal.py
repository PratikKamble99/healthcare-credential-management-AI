"""Internal checks (PRD F3: "license number not used by another employee"), pure code over
the counts from `app.verification.internal.internal_counts()`.

`duplicate_license`: another employee in the org holds the same license (by keyed hash;
rejected credentials ignored) → fail; no license hash to compare → unknown; else pass.
`prior_failures`: earlier runs for this employee ended `fail` → warn; else pass.
Details hold counts only.
"""

from app.verification.domain import Check


def duplicate_license_check(other_employee_count: int | None) -> Check:
    """`None`: no license number or issuing state was extracted, so nothing to compare."""
    if other_employee_count is None:
        return Check("duplicate_license", "internal", "unknown", {"reason_code": "no_license"})
    detail: dict[str, object] = {"employee_count": other_employee_count}
    return Check(
        "duplicate_license", "internal", "fail" if other_employee_count else "pass", detail
    )


def prior_failures_check(failed_run_count: int) -> Check:
    detail: dict[str, object] = {"run_count": failed_run_count}
    return Check("prior_failures", "internal", "warn" if failed_run_count else "pass", detail)
