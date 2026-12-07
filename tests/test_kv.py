"""Internal tests for the key-value store."""

import time

from kv import NIL, Store


def make(tmp_path):
    return Store(str(tmp_path / "data.db"))


def test_set_get_and_overwrite(tmp_path):
    s = make(tmp_path)
    s.execute("SET a 1")
    s.execute("SET a 2")
    assert s.execute("GET a") == "2"


def test_missing_key(tmp_path):
    assert make(tmp_path).execute("GET nope") == NIL


def test_data_file_created(tmp_path):
    make(tmp_path)
    assert (tmp_path / "data.db").exists()


def test_persistence_after_restart(tmp_path):
    s = make(tmp_path)
    s.execute("SET a hello world")
    s.execute("SET a final value")
    s.close()
    assert make(tmp_path).execute("GET a") == "final value"


def test_delete_and_exists(tmp_path):
    s = make(tmp_path)
    s.execute("SET a 1")
    assert s.execute("EXISTS a") == "1"
    assert s.execute("DEL a") == "1"
    assert s.execute("EXISTS a") == "0"
    assert s.execute("GET a") == NIL


def test_delete_survives_restart(tmp_path):
    s = make(tmp_path)
    s.execute("SET a 1")
    s.execute("DEL a")
    s.close()
    assert make(tmp_path).execute("EXISTS a") == "0"


def test_mset_mget(tmp_path):
    s = make(tmp_path)
    s.execute("MSET a 1 b 2")
    assert s.execute("MGET a b z") == ["1", "2", NIL]


def test_ttl(tmp_path):
    s = make(tmp_path)
    s.execute("SET a 1")
    assert s.execute("TTL a") == "-1"
    assert s.execute("TTL missing") == "-2"
    assert s.execute("EXPIRE a 1") == "1"
    assert int(s.execute("TTL a")) in (0, 1)
    time.sleep(1.1)
    assert s.execute("GET a") == NIL


def test_range(tmp_path):
    s = make(tmp_path)
    s.execute("MSET a 1 b 2 c 3 d 4")
    assert s.execute("RANGE b c") == ["b", "c", "END"]


def test_transaction_abort(tmp_path):
    s = make(tmp_path)
    s.execute("SET a keep")
    s.execute("BEGIN")
    s.execute("SET a changed")
    s.execute("SET b new")
    s.execute("ABORT")
    assert s.execute("GET a") == "keep"
    assert s.execute("GET b") == NIL


def test_transaction_commit_persists(tmp_path):
    s = make(tmp_path)
    s.execute("BEGIN")
    s.execute("SET a 1")
    s.execute("COMMIT")
    s.close()
    assert make(tmp_path).execute("GET a") == "1"


def test_uncommitted_transaction_not_saved(tmp_path):
    s = make(tmp_path)
    s.execute("BEGIN")
    s.execute("SET a 1")
    s.close()
    assert make(tmp_path).execute("GET a") == NIL


def test_hash_commands(tmp_path):
    s = make(tmp_path)
    s.execute("HSET h f1 v1")
    s.execute("HSET h f2 v2")
    assert s.execute("HGET h f1") == "v1"
    assert s.execute("HGETALL h") == ["f1 v1", "f2 v2"]


def test_list_commands(tmp_path):
    s = make(tmp_path)
    s.execute("RPUSH l a")
    s.execute("RPUSH l b")
    s.execute("LPUSH l z")
    assert s.execute("LRANGE l 0 -1") == ["z", "a", "b"]
    assert s.execute("LRANGE l 0 1") == ["z", "a"]


def test_counters(tmp_path):
    s = make(tmp_path)
    assert s.execute("INCR n") == "1"
    assert s.execute("INCR n") == "2"
    assert s.execute("DECR n") == "1"
    s.close()
    assert make(tmp_path).execute("GET n") == "1"


def test_flushdb(tmp_path):
    s = make(tmp_path)
    s.execute("SET a 1")
    s.execute("FLUSHDB")
    assert s.execute("EXISTS a") == "0"


def test_list_pop(tmp_path):
    s = make(tmp_path)
    s.execute("RPUSH l a")
    s.execute("RPUSH l b")
    s.execute("RPUSH l c")
    assert s.execute("LPOP l") == "a"
    assert s.execute("RPOP l") == "c"
    assert s.execute("LRANGE l 0 -1") == ["b"]
    assert s.execute("LPOP missing") == NIL
