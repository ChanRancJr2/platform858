"""Run manually with pytest -s. No external database connection settings."""
from redis_lab import check, issue, server  # noqa: F401


def test_practice(server):
    client, _ = server
    # Long enough to inspect the result in a debugger. No human wait with a live key.
    keys = issue(client, idle=30000, maximum=60000)
    session, epoch = keys
    initial = client.pttl(session)
    assert check(client, keys) == "active"

    def change_account():
        client.incr(epoch)

    attempt = check(client, keys, 60000, change_account)
    remaining = client.pttl(session)
    fresh = check(client, keys)
    print(f"1. INCR epoch | before={initial} ms | renewal={attempt} | "
          f"remaining={remaining} ms | recheck={fresh}")
    assert attempt == "conflict" and remaining > 0 and fresh == "revoked"

    keys = issue(client, idle=30000, maximum=60000)
    session, _ = keys
    attempt = check(client, keys, 60000, lambda: client.delete(session))
    remaining = client.pttl(session)
    fresh = check(client, keys)
    print(f"2. DEL session | renewal={attempt} | PTTL={remaining} | recheck={fresh}")
    assert attempt == "conflict" and remaining == -2 and fresh == "expired"
