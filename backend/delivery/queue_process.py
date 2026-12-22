"""Executed only in the throwaway Linux transport lab, with a JSON control message on stdin."""

import json
import os
import re
import sys
import time


def exercise(data):
    from celery import Celery
    from celery.contrib.testing.worker import start_worker
    from redis import Redis
    from sqlalchemy import URL, create_engine
    from receiver import process, reference

    name, operation = data["database"], data["command"]
    if not re.fullmatch(r"lab858_[0-9a-f]{16}", name) or os.getuid() != 10001:
        raise ValueError("invalid installation")
    secret = data["broker"]
    if not re.fullmatch("[a-zA-Z0-9_-]{43}", secret):
        raise ValueError("invalid lab secret")
    queue = "clear_858"
    app = Celery("clear_lab", broker="redis://:" + secret + "@queue:6379/0", set_as_current=False)
    app.conf.update(task_default_queue=queue, task_serializer="json", accept_content=["json"],
                    broker_transport_options={"visibility_timeout": 3, "socket_connect_timeout": 1,
                                              "socket_timeout": 2, "max_retries": 0},
                    broker_connection_retry=False, broker_connection_retry_on_startup=False,
                    broker_connection_max_retries=0, task_publish_retry=False,
                    task_acks_late=True, worker_prefetch_multiplier=1,
                    task_ignore_result=True, worker_enable_remote_control=False)
    client = Redis(host="queue", password=secret, socket_connect_timeout=1, socket_timeout=3)

    def counts():
        return [client.llen(queue), client.hlen("unacked"), client.zcard("unacked_index")]

    if operation == "count":
        return counts()
    if operation == "send":
        from kombu.exceptions import OperationalError
        identity = str(reference(data["duty"]))
        try:
            app.send_task("lab.clear", args=[identity], task_id=identity, retry=False, ignore_result=True)
        except OperationalError:
            return "offline"
        return "published"
    if operation not in ("interrupted", "drain"):
        raise ValueError("invalid operation")
    url = URL.create("postgresql+psycopg", username="runtime_consumer", password=data["consumer"],
                     host="database", database=name, port=5432)
    engine = create_engine(url, hide_parameters=True, connect_args={"connect_timeout": 3}, pool_size=1)
    seen = []

    @app.task(name="lab.clear", bind=True, acks_late=True, ignore_result=True)
    def clean(self, duty):
        if self.request.id != duty:
            raise ValueError("unexpected event")
        replay = bool(self.request.delivery_info.get("redelivered"))
        changed = process(engine, name, duty, redelivered=replay, route="broker")
        if operation == "interrupted" and changed == 1:
            # Intentional abrupt process loss after DB COMMIT but before the broker ACK.
            os._exit(42)
        seen.append([changed, replay])

    expected = data["expected"]
    with start_worker(app, concurrency=1, pool="solo", loglevel="CRITICAL", perform_ping_check=False,
                      shutdown_timeout=8, without_heartbeat=True):
        end = time.monotonic() + 24
        while time.monotonic() < end:
            if len(seen) == expected and counts() == [0, 0, 0]:
                break
            time.sleep(.15)
        else:
            raise TimeoutError("unconfirmed delivery")
    engine.dispose()
    return seen


if __name__ == "__main__":
    try:
        print(json.dumps(exercise(json.load(sys.stdin))), flush=True)
    except Exception as error:
        import traceback
        print(json.dumps({"failure": type(error).__name__,
                          "source": [[os.path.basename(f.filename), f.lineno] for f in
                                     traceback.extract_tb(error.__traceback__)[-5:]]}))
        sys.exit(1)
