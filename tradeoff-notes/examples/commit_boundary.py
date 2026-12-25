"""Run with Python 3.10+ using only the standard library."""
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier


class CommitBoundary(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "demo.db"
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE members(tenant TEXT NOT NULL, email_key TEXT NOT NULL,
                                 UNIQUE(tenant, email_key));
            CREATE TABLE stock(id INTEGER PRIMARY KEY, available INTEGER NOT NULL
                               CHECK(available >= 0));
            INSERT INTO stock VALUES(1, 100);
            CREATE TABLE reservations(request_id TEXT PRIMARY KEY NOT NULL,
                                      qty INTEGER NOT NULL CHECK(qty > 0));
            CREATE TABLE dispatch(request_id TEXT PRIMARY KEY NOT NULL);
        """)

    def race(self, action, *args):
        gate = Barrier(len(args), timeout=5)

        def run(arg):
            with closing(sqlite3.connect(self.path)) as db:
                return action(db, gate, arg)

        with ThreadPoolExecutor(len(args)) as pool:
            return list(pool.map(run, args))

    def test_registration(self):
        def register(db, gate, tenant):
            params = (tenant, "one@example.invalid")
            self.assertIsNone(db.execute(
                "SELECT 1 FROM members WHERE tenant=? AND email_key=?", params
            ).fetchone())
            gate.wait()
            with db:
                return db.execute(
                    "INSERT INTO members VALUES(?, ?) ON CONFLICT(tenant,email_key) DO NOTHING",
                    params
                ).rowcount

        self.assertCountEqual(self.race(register, "A", "A"), [0, 1])
        self.assertEqual(self.race(register, "B"), [1])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM members").fetchone(), (2,))

    @staticmethod
    def reserve(db, key, qty, fail=False):
        if qty <= 0:
            raise ValueError("invalid quantity")
        with db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute("SELECT qty FROM reservations WHERE request_id=?", (key,)).fetchone()
            if prior:
                if prior != (qty,):
                    raise ValueError("key reused with different quantity")
                return "replay"
            if not db.execute(
                "UPDATE stock SET available=available-? WHERE id=1 AND available>=?",
                (qty, qty)
            ).rowcount:
                return "insufficient"
            db.execute("INSERT INTO reservations VALUES(?,?)", (key, qty))
            if fail:
                raise RuntimeError("before dispatch insert")
            db.execute("INSERT INTO dispatch VALUES(?)", (key,))
            return "reserved"

    def test_competing_reservations(self):
        def confirm(db, gate, arg):
            self.assertEqual(db.execute("SELECT available FROM stock").fetchone(), (100,))
            gate.wait()
            return self.reserve(db, *arg)

        result = self.race(confirm, ("A", 80), ("B", 60))
        self.assertCountEqual(result, ["reserved", "insufficient"])
        key, qty = self.db.execute("SELECT * FROM reservations").fetchone()
        self.assertEqual(self.reserve(self.db, key, qty), "replay")
        with self.assertRaises(ValueError):
            self.reserve(self.db, key, qty + 1)
        self.assertEqual(self.db.execute("SELECT available FROM stock").fetchone(), (100-qty,))
        self.assertEqual(self.db.execute("SELECT * FROM reservations").fetchall(), [(key, qty)])
        self.assertEqual(self.db.execute("SELECT * FROM dispatch").fetchall(), [(key,)])

    def test_rollback(self):
        with self.assertRaises(RuntimeError):
            self.reserve(self.db, "A", 80, fail=True)
        self.assertEqual(self.db.execute("SELECT available FROM stock").fetchone(), (100,))
        for table in ("reservations", "dispatch"):
            self.assertEqual(self.db.execute(f"SELECT * FROM {table}").fetchall(), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
