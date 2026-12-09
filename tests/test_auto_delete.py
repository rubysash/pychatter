import datetime
import sqlite3

from chatter.auto_delete import AUTO_DELETE_INTERVAL_MS, AutoDelete, removed_notice
from chatter.config import TIME_FORMAT
from chatter.storage import Message

IDLE = -1  # FakeRoot's "delay" for an after_idle job


class FakeRoot:
    """Records after() / after_idle() jobs instead of running them; tests run them by hand."""

    def __init__(self):
        self.jobs: dict[str, tuple[int, object]] = {}
        self._next = 0

    def after(self, ms, fn):
        self._next += 1
        job = f"after#{self._next}"
        self.jobs[job] = (ms, fn)
        return job

    def after_idle(self, fn):
        return self.after(IDLE, fn)

    def after_cancel(self, job):
        self.jobs.pop(job, None)

    def delays(self):
        return sorted(ms for ms, _ in self.jobs.values())

    def run_one(self):
        """Run the oldest idle or 0 ms job."""
        job = next(job for job, (ms, _) in self.jobs.items() if ms in (IDLE, 0))
        _ms, fn = self.jobs.pop(job)
        fn()

    def run_steps(self):
        """Run idle and 0 ms jobs (each may schedule the next) until none are left."""
        while any(ms in (IDLE, 0) for ms, _ in self.jobs.values()):
            self.run_one()

    def run_hourly(self):
        [job] = [job for job, (ms, _) in self.jobs.items() if ms == AUTO_DELETE_INTERVAL_MS]
        _ms, fn = self.jobs.pop(job)
        fn()


class FakeStore:
    """delete_expired answers from a script of (last id, deleted) results."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def delete_expired(self, now, after_id=0):
        self.calls.append((now, after_id))
        result = self.script.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def make(script):
    root, store, done = FakeRoot(), FakeStore(script), []
    return root, store, done, AutoDelete(root, store, done.append)


def test_removed_notice():
    assert removed_notice(12) == "Auto-delete removed 12 old messages"
    assert removed_notice(1) == "Auto-delete removed 1 old message"
    assert AUTO_DELETE_INTERVAL_MS == 3_600_000


def test_one_run_over_several_batches_reports_once():
    root, store, done, runner = make([(1000, 3), (2000, 0), (None, 4)])
    runner.run()
    assert root.delays() == [IDLE]  # each step waits for idle first: the window redraws between steps
    assert store.calls == []
    root.run_one()  # idle: queues the step on a 0 ms timer
    assert root.delays() == [0] and store.calls == []
    root.run_one()  # the step
    assert len(store.calls) == 1 and root.delays() == [IDLE]  # the next one waits for idle again
    root.run_steps()
    assert [after_id for _, after_id in store.calls] == [0, 1000, 2000]
    assert len({now for now, _ in store.calls}) == 1  # one "now" for the whole run
    assert done == [7]
    assert root.jobs == {}


def test_run_during_a_run_does_not_start_a_second_one_at_once():
    root, store, done, runner = make([(1000, 1), (None, 1), (None, 5), (None, 6)])
    runner.run()
    while not store.calls:
        root.run_one()  # one step done, the next is scheduled
    runner.run()
    assert len(root.jobs) == 1 and runner.running  # still the one run, no second job
    root.run_steps()
    assert done == [2, 5]  # the follow-up ran after the first run reported
    runner.run()  # finished: a new run starts
    root.run_steps()
    assert done == [2, 5, 6]


def test_run_during_a_run_queues_one_follow_up_run():
    root, store, done, runner = make([(None, 3), (None, 4)])
    runner.run()
    runner.run()  # a rule saved mid-run
    runner.run()  # and another: still only one follow-up
    root.run_steps()
    assert done == [3, 4]  # on_done once per run, the first run's total before the second starts
    assert len(store.calls) == 2 and not runner.running and root.jobs == {}


def test_no_follow_up_without_a_mid_run_request():
    root, store, done, runner = make([(None, 3)])
    runner.run()
    root.run_steps()
    assert done == [3] and len(store.calls) == 1


def test_stop_clears_the_pending_follow_up():
    root, store, done, runner = make([(None, 3), (None, 4)])
    runner.run()
    runner.run()
    runner.stop()
    root.run_steps()
    assert done == [] and store.calls == []
    runner.run()  # a fresh run after stop has no leftover follow-up
    root.run_steps()
    assert done == [3] and len(store.calls) == 1


def test_start_runs_now_then_every_interval():
    root, store, done, runner = make([(None, 0), (None, 2)])
    runner.start()
    assert root.delays() == [IDLE, AUTO_DELETE_INTERVAL_MS]
    root.run_steps()
    assert done == [0]
    assert root.delays() == [AUTO_DELETE_INTERVAL_MS]
    root.run_hourly()
    root.run_steps()
    assert done == [0, 2]
    assert root.delays() == [AUTO_DELETE_INTERVAL_MS]  # and again in an hour


def test_stop_cancels_everything():
    root, store, done, runner = make([(1000, 1), (None, 1), (None, 1)])
    runner.start()
    assert root.delays() == [IDLE, AUTO_DELETE_INTERVAL_MS]
    runner.stop()  # while the step waits for idle
    assert root.jobs == {}
    assert store.calls == [] and done == []
    runner.start()
    root.run_one()
    assert root.delays() == [0, AUTO_DELETE_INTERVAL_MS]
    runner.stop()  # while the step waits on its 0 ms timer
    assert root.jobs == {}
    assert store.calls == [] and done == []
    runner.stop()  # twice is fine
    runner.run()  # a stopped run no longer counts as in progress
    root.run_steps()
    assert done == [2]
    assert [after_id for _, after_id in store.calls] == [0, 1000]


def test_errors_end_the_run_quietly(capsys):
    root, store, done, runner = make([(1000, 2), sqlite3.OperationalError("locked"), (None, 1)])
    runner.run()
    root.run_steps()
    assert done == [2]  # what was deleted before the error still counts
    assert "locked" in capsys.readouterr().err
    root2, store2, done2, runner2 = make([RuntimeError("database is locked")])
    runner2.run()
    root2.run_steps()
    assert done2 == [0]


def test_runs_against_a_real_store(tk_root, store):
    store.set_unknown_auto_delete_days(1)
    old = (datetime.datetime.now() - datetime.timedelta(days=5)).strftime(TIME_FORMAT)
    for i in range(5):
        store.save_message(Message(old, "10.9.9.9", 1, f"old {i}", "in"))
    store.save_message(Message(datetime.datetime.now().strftime(TIME_FORMAT), "10.9.9.9", 1, "new", "in"))
    done = []
    runner = AutoDelete(tk_root, store, done.append)
    real = store.delete_expired
    steps = []
    store.delete_expired = lambda now, after_id=0: (steps.append(after_id), real(now, after_id, batch=2))[1]
    try:
        runner.run()
        for _ in range(20):
            if done:
                break
            tk_root.update()
    finally:
        runner.stop()
    assert done == [5]
    assert steps == [0, 2, 4, 6]  # two rows a step, then one that finds none left
    assert [m.text for m in store.messages()] == ["new"]


def test_idle_handlers_run_between_steps(tk_root):
    """Tk redraws widgets in idle handlers: one queued during a step must run long before the
    run ends (a chain of 0 ms timers would starve it until the very last step)."""
    idle_ran_after = []

    class SlowStore:
        calls = 0

        def delete_expired(self, now, after_id=0):
            SlowStore.calls += 1
            if SlowStore.calls == 10:  # as a widget change queues its redraw
                tk_root.after_idle(lambda: idle_ran_after.append(SlowStore.calls))
            return (None, 0) if SlowStore.calls == 50 else (SlowStore.calls, 0)

    done = []
    runner = AutoDelete(tk_root, SlowStore(), done.append)
    try:
        runner.run()
        for _ in range(200):
            if done:
                break
            tk_root.update()
    finally:
        runner.stop()
    assert done == [0] and SlowStore.calls == 50
    assert idle_ran_after and idle_ran_after[0] <= 11  # right after the step that queued it
