from procrastinate.jobs import Job

from app.core.jobs import _Retry


def retries_after(runs: int, max_attempts: int) -> bool:
    retry = _Retry()
    retry.max_attempts = max_attempts
    job = Job(id=1, queue="default", lock=None, queueing_lock=None, task_name="t",
              attempts=runs - 1)  # fmt: skip
    return retry.get_retry_decision(exception=RuntimeError(), job=job) is not None


def test_job_runs_at_most_max_attempts_times() -> None:
    assert [retries_after(runs, max_attempts=3) for runs in (1, 2, 3)] == [True, True, False]


def test_one_attempt_means_no_retry() -> None:
    assert not retries_after(runs=1, max_attempts=1)
