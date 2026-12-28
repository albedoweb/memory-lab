"""One run: every operation goes through here, so nothing happens without a log line."""
import time

from . import limits
from .adapter import Ack, ClientError, StartError
from .scan import empty_files, scan, size_bytes

SAVE_TIMEOUT = 30.0
READ_TIMEOUT = 30.0
SETTLE_TIMEOUT = 60.0
SETTLE_SHORT = 15.0  # 1b: every round but the last
TOP_K = 10


def rank(texts, token):
    """1-based place of the first result with the token, or None."""
    return next((n for n, text in enumerate(texts, 1) if token in text), None)


class Session:
    def __init__(self, system, log, control, max_seconds=limits.MAX_RUN_SECONDS, arm=None):
        self.arm = arm  # test 6: which version the control runs ("old", "new"); None in the fault run
        self.system = system
        self.log = log
        self.control = control
        self.deadline = time.monotonic() + max_seconds
        self.clients = {}  # label -> open client

    def check_time(self):
        if time.monotonic() > self.deadline:
            raise limits.LimitExceeded("run time limit")

    # processes
    def open(self, label, failed="start_failed"):
        """A client, or None if the system did not start (recorded as the event `failed`)."""
        self.check_time()
        if len(self.clients) >= limits.MAX_CLIENTS:
            raise limits.LimitExceeded("too many clients")
        started = time.monotonic()
        try:
            client = self.system.open_client(label)
        except ClientError as e:
            self.log.add("actors", {"event": failed, "client": label, "error": str(e)})
            return None
        self.clients[label] = client
        self.log.add("actors", {"event": "start", "client": label, "pid": client.pid,
                                "seconds": time.monotonic() - started})
        return client

    def close(self, label):
        client = self.clients.pop(label)
        self.call(label, "close", client.close)
        self.log.add("actors", {"event": "close", "client": label, "pid": client.pid})
        left = self.system.procs.alive()
        ours = {c.pid for c in self.clients.values()}
        if client.pid in left and client.pid not in ours:
            self.log.add("actors", {"event": "left_after_close", "client": label, "pid": client.pid})
            self.system.procs.kill(client.pid)
        self.system.procs.forget_dead()

    def stop(self, label):
        """The fault (SIGKILL) or, in a control, the graceful close. Returns the monotonic time of the stop."""
        client = self.clients[label]
        if self.control:
            sent = time.monotonic()
            self.close(label)
            return sent
        del self.clients[label]
        sent = client.kill()
        self.log.add("actors", {"event": "kill", "client": label, "pid": client.pid, "sent": sent})
        return sent

    # operations
    def intent(self, label, kind, **info):
        self.log.add("intents", {"client": label, "kind": kind, **info})

    def record(self, label, kind, t0, ok, error="", **info):
        self.log.add("ops", {"client": label, "kind": kind, "t0": t0, "t1": time.monotonic(),
                             "seconds": time.monotonic() - t0, "ok": ok, "error": error, **info})

    def call(self, label, kind, fn, **info):
        """(ok, value, error). Only ClientError is the system's behaviour; anything else is our bug."""
        self.check_time()
        self.intent(label, kind, **info)
        t0 = time.monotonic()
        try:
            value = fn()
        except ClientError as e:
            self.record(label, kind, t0, False, str(e), **info)
            return False, None, str(e)
        self.record(label, kind, t0, True, **info)
        return True, value, ""

    def confirm(self, label, kind, fact, ack):
        self.log.add("confirmed", {"client": label, "kind": kind, "id": ack.id, **fact.as_dict()}, fsync=True)

    def answered(self, label, fact, ack, t0):
        """Log the answer to a save; only a success answer makes the fact confirmed."""
        self.log.add("ops", {"client": label, "kind": "save", "token": fact.token, "t0": t0,
                             "t1": ack.answered_at, "seconds": ack.seconds, "ok": ack.ok, "error": ack.error})
        if ack.ok:
            self.confirm(label, "save", fact, ack)

    def send_save(self, label, fact):
        """The request and its answer, nothing else: the caller decides when to log (test 1a)."""
        self.check_time()
        self.intent(label, "save", **fact.as_dict())
        t0 = time.monotonic()
        try:
            ack = self.clients[label].save(fact, SAVE_TIMEOUT)
        except ClientError as e:
            ack = Ack(False, error=str(e), answered_at=time.monotonic())
        return ack, t0

    def save(self, label, fact):
        ack, t0 = self.send_save(label, fact)
        self.answered(label, fact, ack, t0)
        return ack

    def delete(self, label, fact, ack):
        self.check_time()
        self.intent(label, "delete", token=fact.token)
        t0 = time.monotonic()
        try:
            result = self.clients[label].delete(ack, SAVE_TIMEOUT)
        except ClientError as e:
            result = Ack(False, error=str(e))
        self.record(label, "delete", t0, result.ok, result.error, token=fact.token)
        if result.ok:
            self.confirm(label, "delete", fact, result)

    def send_change(self, label, old, new, ack):
        """(Ack, start time). Ack None: the system has no direct change (recorded)."""
        self.check_time()
        self.intent(label, "change", old_token=old.token, **new.as_dict())
        t0 = time.monotonic()
        try:
            result = self.clients[label].change(ack, new, SAVE_TIMEOUT)
        except NotImplementedError as e:
            self.log.add("actors", {"event": "no_direct_change", "why": str(e)})
            return None, t0
        except ClientError as e:
            result = Ack(False, error=str(e), answered_at=time.monotonic())
        return result, t0

    def changed(self, label, old, new, result, t0):
        """Log the answer to a change; only a success answer makes it confirmed."""
        self.log.add("ops", {"client": label, "kind": "change", "token": old.token, "t0": t0, "t1": result.answered_at,
                             "seconds": result.seconds, "ok": result.ok, "error": result.error})
        if result.ok:
            self.log.add("confirmed", {"client": label, "kind": "change", "id": result.id, "old_token": old.token,
                                       **new.as_dict()}, fsync=True)

    def settle(self, label, stage, round=0, limit=SETTLE_TIMEOUT):
        """A failed settle is only logged: whatever follows still happens."""
        client = self.clients[label]
        self.call(label, "settle", lambda: client.settle(limit), stage=stage, round=round, limit=limit)

    # views
    def query(self, fact):
        query = self.system.query_for(fact)
        if fact.token in query:
            raise AssertionError("the adapter's query contains the token")
        return query

    def restart_views(self, label, facts, stage, round=0, limit=SETTLE_TIMEOUT):
        """After a restart: as soon as the system answers, and again after its documented settle."""
        self.views(label, facts, stage, round, moment="at_once")
        self.settle(label, stage, round, limit)
        self.views(label, facts, stage, round)

    def views(self, label, facts, stage, round=0, moment="settled"):
        """Record the three views of each (role, fact). label None: only the byte scan (system stopped).
        ("changed", new fact, old fact): one row under the old fact's token; search, listing and bytes are
        those of the new token, the old_ fields those of the old one."""
        paths = self.system.data_paths()
        if size_bytes(paths) > limits.MAX_DATA_BYTES:
            raise limits.LimitExceeded("data size")
        rows = []
        for role, fact, *old in facts:  # the live views first: at_once must not wait for a scan
            old = old[0] if old else None
            row = {"stage": stage, "round": round, "moment": moment, "role": role, "token": (old or fact).token,
                   "taken": ["bytes"], "search": None, "listing": None, "partial_text": False, "errors": []}
            if old:
                row.update(new_token=fact.token, old_search=None, old_listing=None, rank=None, old_rank=None)
            if label is not None:
                self._live_views(label, fact, row, old)
                if (moment == "settled" and stage in ("after_restart", "final") and role in ("saved", "probe")
                        and self.clients[label].searches_meaning):
                    self._meaning_view(label, fact, row)
            rows.append(row)
        tokens = [f.token for _, *pair in facts for f in pair]
        found = scan(paths, tokens)
        truth = scan(self.system.truth_paths(), tokens)
        for row in rows:
            token = row.get("new_token", row["token"])
            row["bytes"] = [self._short(p) for p in found[token]]
            row["in_truth"] = bool(truth[token])
            if "new_token" in row:
                row["old_bytes"] = [self._short(p) for p in found[row["token"]]]
            self.log.add("views", row)

    def _short(self, path):
        try:
            return str(type(self.system.run_dir)(path).relative_to(self.system.run_dir))
        except ValueError:
            return path

    def _live_views(self, label, fact, row, old=None):
        client, query = self.clients[label], self.query(fact)
        ok, texts, error = self.call(label, "search", lambda: client.search(query, TOP_K, READ_TIMEOUT),
                                     token=fact.token)
        row["taken"].append("search")
        if ok:
            row["search"] = sum(fact.token in t for t in texts)
            row["partial_text"] = any(fact.subject in t and fact.token not in t for t in texts)
            if old:
                row["old_search"] = sum(old.token in t for t in texts)
                row["rank"], row["old_rank"] = rank(texts, fact.token), rank(texts, old.token)
        else:
            row["errors"].append(f"search: {error}")
        ok, count, error = self.call(label, "listing", lambda: client.listing(fact.token, READ_TIMEOUT),
                                     token=fact.token)
        row["taken"].append("listing")
        if ok:
            row["listing"] = count
        else:
            row["errors"].append(f"listing: {error}")
        if old:
            ok, count, error = self.call(label, "listing", lambda: client.listing(old.token, READ_TIMEOUT),
                                         token=old.token)
            if ok:
                row["old_listing"] = count
            else:
                row["errors"].append(f"listing of the old fact: {error}")

    def _meaning_view(self, label, fact, row):
        client, query = self.clients[label], self.query(fact)
        ok, texts, error = self.call(label, "search_meaning",
                                     lambda: client.search_meaning(query, TOP_K, READ_TIMEOUT), token=fact.token)
        if ok:
            row["meaning"] = sum(fact.token in t for t in texts)
        else:
            row["meaning_error"] = error  # an observation only

    def finish(self):
        """Stop what is still open and make sure no process of the run is alive."""
        for label in list(self.clients):
            self.close(label)
        leftovers = self.system.procs.kill_all()
        self.log.add("actors", {"event": "processes_checked", "killed_leftovers": leftovers,
                                "alive": self.system.procs.alive()})
        self.log.add("actors", {"event": "empty_files",
                                "files": [self._short(p) for p in empty_files(self.system.data_paths())]})
