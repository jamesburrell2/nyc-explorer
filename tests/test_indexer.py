from db.indexer import retry_delay


def test_retries_soon_after_a_node_restart():
    assert retry_delay(0) == 5
    assert retry_delay(1) == 10
    assert retry_delay(50) == 30
