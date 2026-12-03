"""
Libraries installed side by side that must fit each other, checked against
what is installed (CI installs requirements.txt afresh, as the image does).
"""

from importlib.metadata import requires, version

from packaging.requirements import Requirement


def _wanted(package: str, dependency: str, extra: str) -> Requirement:
    for line in requires(package) or []:
        requirement = Requirement(line)
        if (
            requirement.name == dependency
            and requirement.marker is not None
            and requirement.marker.evaluate({"extra": extra})
        ):
            return requirement
    raise AssertionError(f"{package} names no {dependency} for its {extra!r} extra")


def test_the_broker_library_accepts_the_installed_redis():
    # Celery queues every background task through kombu's Redis transport,
    # which refuses a redis-py outside this range when a task is sent.
    installed = version("redis")
    for package in ("kombu", "celery"):
        wanted = _wanted(package, "redis", "redis")
        assert wanted.specifier.contains(installed, prereleases=True), (
            f"{package} {version(package)} wants {wanted}, but redis {installed} is installed: "
            "pin them together in requirements.txt"
        )
