"""
In-memory Firestore with optimistic transactions.

A transaction remembers the version of each document it read. Commit fails if any
of them changed, the function is retried, and after max_attempts it gives up with
ValueError, like google.cloud.firestore's `transactional`. Every read sleeps
briefly so parallel callers really do overlap.
"""
import threading
import time


class Increment:
    def __init__(self, value):
        self.value = value


class Aborted(Exception):
    pass


class Snapshot:
    def __init__(self, ref, data):
        self.id = ref.id
        self.reference = ref
        self.exists = data is not None
        self._data = data

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class Document:
    def __init__(self, db, path):
        self.db, self.path, self.id = db, path, path[-1]

    def collection(self, name):
        return Collection(self.db, self.path + (name,))

    def get(self, transaction=None):
        with self.db.lock:
            data = self.db.docs.get(self.path)
            data = dict(data) if data is not None else None
            if transaction is not None:
                assert not transaction.writes, "Firestore forbids reads after writes"
                transaction.reads[self.path] = self.db.versions.get(self.path, 0)
        time.sleep(self.db.delay)
        return Snapshot(self, data)

    def set(self, data, merge=False):
        with self.db.lock:
            self.db.write(self.path, data, merge)

    def delete(self):
        with self.db.lock:
            self.db.docs.pop(self.path, None)


class Collection:
    def __init__(self, db, path):
        self.db, self.path = db, path

    def document(self, name):
        return Document(self.db, self.path + (name,))

    def stream(self):
        with self.db.lock:
            found = [p for p in self.db.docs if p[:-1] == self.path]
        return [Snapshot(Document(self.db, p), self.db.docs[p]) for p in found]


class Transaction:
    def __init__(self, db, max_attempts):
        self.db, self.max_attempts = db, max_attempts
        self.reads, self.writes = {}, []

    def set(self, ref, data, merge=False):
        self.writes.append((ref.path, data, merge))

    def commit(self):
        with self.db.lock:
            if any(self.db.versions.get(p, 0) != v for p, v in self.reads.items()):
                raise Aborted()
            for write in self.writes:
                self.db.write(*write)


def transactional(func):
    def run(transaction):
        for _ in range(transaction.max_attempts):
            transaction.reads, transaction.writes = {}, []
            result = func(transaction)
            try:
                transaction.commit()
                return result
            except Aborted:
                continue
        raise ValueError("transaction retries exhausted")
    return run


class FakeFirestore:
    def __init__(self, max_attempts=5, delay=0.002):
        self.docs, self.versions = {}, {}
        self.lock = threading.RLock()
        self.max_attempts, self.delay = max_attempts, delay

    def write(self, path, data, merge):
        doc = dict(self.docs.get(path) or {}) if merge else {}
        for key, value in data.items():
            doc[key] = doc.get(key, 0) + value.value if isinstance(value, Increment) else value
        self.docs[path] = doc
        self.versions[path] = self.versions.get(path, 0) + 1

    def collection(self, name):
        return Collection(self, (name,))

    def transaction(self):
        return Transaction(self, self.max_attempts)
