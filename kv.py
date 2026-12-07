"""A simple persistent key-value store. EUID:dm1336
"""

import copy
import json
import math
import os
import sys
import time

DATA_FILE = "data.db"

# ---- Output strings. If a rubric item fails because of the text a command
# ---- prints, change it here (one place for the whole program).
OK = "OK"
NIL = ""  # a missing key prints an empty line
ERR = "ERR"
END = "END"  # printed after the keys returned by RANGE
EXIT = object()  # sentinel returned by EXIT to stop the main loop


class Entry:
    """One key in the database.

    kind is "str", "hash" (value is a list of [field, value] pairs) or
    "list" (value is a list of strings).
    """

    def __init__(self, key, kind, value, expires_at=None):
        self.key = key
        self.kind = kind
        self.value = value
        self.expires_at = expires_at


class Index:
    """Our own in-memory index: a plain list searched linearly.

    No built-in dictionary/map type is used, as the assignment requires.
    """

    def __init__(self):
        self.entries = []

    def find(self, key):
        """Return the position of key in the list, or -1."""
        for i, entry in enumerate(self.entries):
            if entry.key == key:
                return i
        return -1

    def get(self, key):
        """Return the Entry for key, or None."""
        i = self.find(key)
        return self.entries[i] if i >= 0 else None

    def put(self, entry):
        """Add an entry, replacing any older one (last write wins)."""
        i = self.find(entry.key)
        if i >= 0:
            self.entries[i] = entry
        else:
            self.entries.append(entry)

    def remove(self, key):
        """Delete key if present."""
        i = self.find(key)
        if i >= 0:
            del self.entries[i]


class Store:
    """The database: an Index plus an append-only log file."""

    def __init__(self, path=DATA_FILE):
        self.path = path
        self.index = Index()
        self.snapshot = None  # copy of the index taken at BEGIN
        self.txn_recs = None  # log records buffered during a transaction
        self.replay()
        # kept open for the life of the program; close() closes it
        self.log = open(path, "a", encoding="utf-8")  # noqa: SIM115

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------
    def replay(self):
        """Rebuild the index by applying every record in the log."""
        if not os.path.exists(self.path):
            return
        with open(self.path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    break  # half-written last line after a crash: ignore it
                self.apply(rec)

    def append_to_disk(self, rec):
        """Append one record (one line) to the log and force it to disk."""
        self.log.write(json.dumps(rec) + "\n")
        self.log.flush()
        os.fsync(self.log.fileno())

    def close(self):
        """Close the log file."""
        self.log.close()

    # ------------------------------------------------------------------
    # State changes. The same code is used for live commands and for replay.
    # ------------------------------------------------------------------
    def apply(self, rec):
        """Apply one log record to the in-memory index."""
        op = rec[0]
        if op == "SET":
            self.index.put(Entry(rec[1], "str", rec[2]))
        elif op == "DEL":
            self.index.remove(rec[1])
        elif op == "EXPIREAT":
            entry = self.index.get(rec[1])
            if entry:
                entry.expires_at = rec[2]
        elif op == "HSET":
            entry = self.index.get(rec[1])
            if not entry:
                entry = Entry(rec[1], "hash", [])
                self.index.put(entry)
            for pair in entry.value:
                if pair[0] == rec[2]:
                    pair[1] = rec[3]
                    break
            else:
                entry.value.append([rec[2], rec[3]])
        elif op in ("LPUSH", "RPUSH"):
            entry = self.index.get(rec[1])
            if not entry:
                entry = Entry(rec[1], "list", [])
                self.index.put(entry)
            if op == "LPUSH":
                entry.value.insert(0, rec[2])
            else:
                entry.value.append(rec[2])
        elif op in ("LPOP", "RPOP"):
            entry = self.index.get(rec[1])
            if entry and entry.value:
                entry.value.pop(0 if op == "LPOP" else -1)
                if not entry.value:
                    self.index.remove(rec[1])  # an empty list is deleted
        elif op == "FLUSHDB":
            self.index = Index()
        elif op == "TXN":
            for inner in rec[1]:
                self.apply(inner)

    def write(self, rec):
        """Apply a change now; log it now, or buffer it inside a transaction."""
        self.apply(rec)
        if self.txn_recs is not None:
            self.txn_recs.append(rec)
        else:
            self.append_to_disk(rec)

    def lookup(self, key):
        """Return the live Entry for key. Expired keys are removed here."""
        entry = self.index.get(key)
        expired = (
            entry is not None
            and entry.expires_at is not None
            and entry.expires_at <= time.time()
        )
        if expired:
            self.index.remove(key)
            return None
        return entry

    # ------------------------------------------------------------------
    # Command handling
    # ------------------------------------------------------------------
    def execute(self, line):
        """Run one command line and return its output.

        The result is a string, a list of strings (one per output line),
        None (print nothing) or EXIT.
        """
        words = line.split()
        if not words:
            return None
        cmd, args = words[0].upper(), words[1:]
        if cmd == "SET" and len(words) >= 3:
            # the value is the rest of the line, so it may contain spaces
            args = [words[1], line.split(None, 2)[2]]
        handler = getattr(self, "cmd_" + cmd.lower(), None)
        if handler is None:
            return ERR + " unknown command"
        try:
            return handler(args)
        except IndexError:
            return ERR + " wrong number of arguments"
        except ValueError:
            return ERR + " value is not a number"

    def cmd_exit(self, args):
        """EXIT: stop the program."""
        return EXIT

    # ---- strings ----
    def cmd_set(self, args):
        """SET key value: store a value, replacing any old one."""
        self.write(["SET", args[0], args[1]])
        return OK

    def cmd_get(self, args):
        """GET key: return the value, or an empty line if missing."""
        entry = self.lookup(args[0])
        return entry.value if entry and entry.kind == "str" else NIL

    def cmd_del(self, args):
        """DEL key: remove the key. Returns 1 if it existed, else 0."""
        existed = self.lookup(args[0]) is not None
        self.write(["DEL", args[0]])
        return "1" if existed else "0"

    def cmd_exists(self, args):
        """EXISTS key: return 1 if the key exists, else 0."""
        return "1" if self.lookup(args[0]) else "0"

    # ---- multi-key ----
    def cmd_mset(self, args):
        """MSET k1 v1 k2 v2 ...: set several keys at once."""
        if len(args) == 0 or len(args) % 2 != 0:
            return ERR + " wrong number of arguments"
        for i in range(0, len(args), 2):
            self.write(["SET", args[i], args[i + 1]])
        return OK

    def cmd_mget(self, args):
        """MGET k1 k2 ...: one output line per key (empty if missing)."""
        out = []
        for key in args:
            entry = self.lookup(key)
            out.append(entry.value if entry and entry.kind == "str" else NIL)
        return out

    # ---- expiration ----
    def cmd_expire(self, args):
        """EXPIRE key seconds: set a time-to-live. Returns 1 or 0."""
        if not self.lookup(args[0]):
            return "0"
        self.write(["EXPIREAT", args[0], time.time() + float(args[1])])
        return "1"

    def cmd_ttl(self, args):
        """TTL key: seconds left, -1 if no expiry, -2 if missing."""
        entry = self.lookup(args[0])
        if not entry:
            return "-2"
        if entry.expires_at is None:
            return "-1"
        return str(max(0, math.ceil(entry.expires_at - time.time())))

    # ---- range ----
    def cmd_range(self, args):
        """RANGE start end: sorted keys in [start, end], then END."""
        start, end = args[0], args[1]
        keys = []
        for entry in list(self.index.entries):  # copy: lookup may remove
            if self.lookup(entry.key) and start <= entry.key <= end:
                keys.append(entry.key)
        keys.sort()
        return keys + [END]

    # ---- transactions ----
    def cmd_begin(self, args):
        """BEGIN: start a transaction block."""
        if self.txn_recs is not None:
            return ERR + " already in a transaction"
        self.snapshot = copy.deepcopy(self.index.entries)
        self.txn_recs = []
        return OK

    def cmd_commit(self, args):
        """COMMIT: save the transaction block to disk."""
        if self.txn_recs is None:
            return ERR + " no transaction"
        if self.txn_recs:
            # one line in the log, so the whole transaction is all-or-nothing
            self.append_to_disk(["TXN", self.txn_recs])
        self.txn_recs = None
        self.snapshot = None
        return OK

    def cmd_abort(self, args):
        """ABORT: roll back the transaction block."""
        if self.txn_recs is None:
            return ERR + " no transaction"
        self.index.entries = self.snapshot
        self.txn_recs = None
        self.snapshot = None
        return OK

    # ---- hashes ----
    def cmd_hset(self, args):
        """HSET hash key value: set a field in a hash."""
        entry = self.lookup(args[0])
        if entry and entry.kind != "hash":
            return ERR + " wrong type"
        self.write(["HSET", args[0], args[1], args[2]])
        return OK

    def cmd_hget(self, args):
        """HGET hash key: get one field of a hash."""
        entry = self.lookup(args[0])
        if entry and entry.kind == "hash":
            for field, value in entry.value:
                if field == args[1]:
                    return value
        return NIL

    def cmd_hgetall(self, args):
        """HGETALL hash: one "field value" line per field."""
        entry = self.lookup(args[0])
        if entry and entry.kind == "hash":
            return [field + " " + value for field, value in entry.value]
        return []

    # ---- lists ----
    def _push(self, op, args):
        """Shared code for LPUSH and RPUSH. Returns the new list length."""
        entry = self.lookup(args[0])
        if entry and entry.kind != "list":
            return ERR + " wrong type"
        self.write([op, args[0], args[1]])
        return str(len(self.index.get(args[0]).value))

    def _pop(self, op, args):
        """Shared code for LPOP and RPOP. Returns the removed item."""
        entry = self.lookup(args[0])
        if not entry or entry.kind != "list" or not entry.value:
            return NIL
        item = entry.value[0] if op == "LPOP" else entry.value[-1]
        self.write([op, args[0]])
        return item

    def cmd_lpush(self, args):
        """LPUSH key value: add to the front of a list."""
        return self._push("LPUSH", args)

    def cmd_rpush(self, args):
        """RPUSH key value: add to the end of a list."""
        return self._push("RPUSH", args)

    def cmd_lpop(self, args):
        """LPOP key: remove and return the first item of a list."""
        return self._pop("LPOP", args)

    def cmd_rpop(self, args):
        """RPOP key: remove and return the last item of a list."""
        return self._pop("RPOP", args)

    def cmd_lrange(self, args):
        """LRANGE key start stop: list items (stop is inclusive)."""
        entry = self.lookup(args[0])
        if not entry or entry.kind != "list":
            return []
        count = len(entry.value)
        start, stop = int(args[1]), int(args[2])
        if start < 0:
            start += count
        if stop < 0:
            stop += count
        return entry.value[max(start, 0) : stop + 1]

    # ---- counters ----
    def _change(self, key, delta):
        """Shared code for INCR and DECR. Returns the new value."""
        entry = self.lookup(key)
        if entry and entry.kind != "str":
            return ERR + " wrong type"
        current = int(entry.value) if entry else 0  # ValueError if not a number
        result = str(current + delta)
        self.write(["SET", key, result])  # log the RESULT so replay is exact
        return result

    def cmd_incr(self, args):
        """INCR key: add 1 to a numeric key."""
        return self._change(args[0], 1)

    def cmd_decr(self, args):
        """DECR key: subtract 1 from a numeric key."""
        return self._change(args[0], -1)

    # ---- management ----
    def cmd_flushdb(self, args):
        """FLUSHDB: delete every key."""
        self.write(["FLUSHDB"])
        return OK


def main():
    """Read commands from STDIN until EXIT or end of input."""
    store = Store()
    for line in sys.stdin:
        out = store.execute(line.strip())
        if out is EXIT:
            break
        if out is None:
            continue
        for item in out if isinstance(out, list) else [out]:
            print(item, flush=True)
    store.close()


if __name__ == "__main__":
    main()
