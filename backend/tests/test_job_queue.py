"""
Every background task goes to a queue the production worker reads: a task
sent anywhere else waits forever, and so does the run that waits on it.
"""

import re
from pathlib import Path

from services.job_queue import celery_app

COMPOSE = Path(__file__).resolve().parents[2] / "docker-compose.prod.yml"


def _queues_read() -> set[str]:
    command = re.search(
        r"celery -A services\.job_queue\.celery_app worker[^\n]*?-Q ([\w,]+)", COMPOSE.read_text()
    )
    assert command, f"no Celery worker command with -Q in {COMPOSE.name}"
    return set(command.group(1).split(","))


def _queue_of(task: str) -> str:
    queue = celery_app.amqp.router.route({}, task)["queue"]
    return getattr(queue, "name", queue)


def test_every_task_goes_to_a_queue_the_worker_reads():
    celery_app.loader.import_default_modules()
    tasks = sorted(name for name in celery_app.tasks if not name.startswith("celery."))
    assert "services.kobo_history.import_kobo_history_task" in tasks
    read = _queues_read()
    lost = {task: _queue_of(task) for task in tasks if _queue_of(task) not in read}
    assert not lost, f"sent to a queue the worker doesn't read ({sorted(read)}): {lost}"
