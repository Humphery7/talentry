from db import connect


def test_pool_checks_a_connection_before_handing_it_out(monkeypatch):
    # Neon closes idle TLS connections. A pool that does not check would give
    # the next request a dead socket and turn it into a random 500.
    monkeypatch.setattr(
        connect,
        "get_database_url",
        lambda: "postgresql://user:pass@127.0.0.1:1/db",
    )
    pool = connect.create_pool()
    try:
        assert pool._check is connect.ConnectionPool.check_connection
        assert pool.max_idle == 120
    finally:
        pool.close()
