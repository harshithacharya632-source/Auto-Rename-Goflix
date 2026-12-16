import asyncio
import itertools
import time
from collections import Counter
from contextlib import asynccontextmanager
from html import escape

BAR_CELLS = 12


# -------------------------------------------------------------
# FORMATTERS
# -------------------------------------------------------------
def fmt_size(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{int(n)}B" if unit == "B" else f"{n:.2f}{unit}"
        n /= 1024


def fmt_time(sec):
    sec = int(sec)
    if sec < 0:
        sec = 0
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h{m:02d}m{s:02d}s"
    if m:
        return f"{m}m{s:02d}s"
    return f"{s}s"


def make_bar(percent):
    filled = min(BAR_CELLS, int(percent / 100 * BAR_CELLS))
    return "[" + "■" * filled + "□" * (BAR_CELLS - filled) + "]"


# -------------------------------------------------------------
# TASK
# -------------------------------------------------------------
class Task:
    def __init__(self, tid, user_id, user_name, chat_id, message, name, msg_id=None):
        self.id = tid
        self.user_id = user_id
        self.user_name = user_name
        self.chat_id = chat_id
        self.message = message         # None for a task restored after a restart (re-fetched when it starts)
        self.msg_id = msg_id if msg_id is not None else getattr(message, "id", None)
        self.key = f"{chat_id}:{self.msg_id}"      # stable id, used in MongoDB and in the work folder name
        self.restored = False
        self.user_cancelled = False    # True only when the USER stopped it (not a restart)
        self.name = name
        self.state = "queued"          # queued | running | done | failed | cancelled
        self.stage = "Queued"          # Queued | Download | Metadata | Upload
        self.engine = ""
        self.meta_status = ""          # result of the metadata step, shown in the panel
        self.meta_time = 0.0           # how long the metadata step took
        self.meta_size = 0             # size of the file the metadata was written to
        self.meta_engine = ""          # FFmpeg or mkvpropedit
        self.done = 0
        self.total = 0
        self.speed = 0.0
        self.stage_start = time.time()
        self._t = time.time()
        self._b = 0
        self.aio_task = None
        self.error = ""
        self.created = time.time()
        self.silent = False            # True after /allclear: no summary message

    def start(self):
        self.state = "running"

    def set_stage(self, stage, total, engine):
        self.stage = stage
        self.total = int(total or 0)
        self.engine = engine
        self.done = 0
        self.speed = 0.0
        self.stage_start = self._t = time.time()
        self._b = 0

    def update(self, done):
        """Memory only. Never edits a Telegram message, so no FloodWait from progress."""
        self.done = done
        now = time.time()
        dt = now - self._t
        if dt >= 1:
            inst = max(0, done - self._b) / dt
            self.speed = inst if not self.speed else 0.6 * self.speed + 0.4 * inst
            self._t, self._b = now, done

    def add(self, n):
        self.update(self.done + n)

    def cancel(self):
        """Only user actions call this (/clearlist, /allclear, Cancel button)."""
        self.user_cancelled = True
        if self.aio_task and not self.aio_task.done():
            self.aio_task.cancel()

    @property
    def percent(self):
        if not self.total:
            return 0.0
        return max(0.0, min(100.0, self.done * 100 / self.total))

    def current_speed(self):
        if self.speed > 0:
            return self.speed
        elapsed = time.time() - self.stage_start      # first second: use the average so far
        return self.done / elapsed if elapsed > 0.2 else 0.0

    def eta(self):
        sp = self.current_speed()
        if sp <= 0 or not self.total:
            return "N/A"
        return fmt_time((self.total - self.done) / sp)


# -------------------------------------------------------------
# MANAGER
# -------------------------------------------------------------
class TaskManager:
    def __init__(self, parallel=2, global_limit=6):
        self.parallel = parallel
        self.global_limit = global_limit
        self.users = {}
        self.stats = {}
        self._usem = {}
        self._gsem = None
        self._ids = itertools.count(1)
        self.shutting_down = False      # set by Bot.stop(): errors during shutdown are not real failures

    def configure(self, parallel, global_limit):
        self.parallel = max(1, int(parallel))
        self.global_limit = max(1, int(global_limit))
        self._usem.clear()
        self._gsem = None

    def add(self, user_id, user_name, chat_id, message, name):
        t = Task(next(self._ids), user_id, user_name, chat_id, message, name)
        self.users.setdefault(user_id, {})[t.id] = t
        self.stats.setdefault(user_id, Counter())["total"] += 1
        return t

    def restore(self, user_id, user_name, chat_id, msg_id, name):
        """Re-create a task that was queued before a restart. Does not touch the batch counters."""
        t = Task(next(self._ids), user_id, user_name, chat_id, None, name, msg_id=msg_id)
        t.restored = True
        self.users.setdefault(user_id, {})[t.id] = t
        return t

    def active(self, user_id):
        return sorted(self.users.get(user_id, {}).values(), key=lambda t: t.id)

    def running(self, user_id):
        return [t for t in self.active(user_id) if t.state == "running"]

    def get(self, user_id, tid):
        return self.users.get(user_id, {}).get(tid)

    def finish(self, task, outcome):
        """Returns the batch stats when the user has nothing left, else None."""
        task.state = outcome
        self.users.get(task.user_id, {}).pop(task.id, None)
        st = self.stats.setdefault(task.user_id, Counter())
        st[outcome] += 1
        if not self.users.get(task.user_id):
            self.users.pop(task.user_id, None)
            return self.stats.pop(task.user_id, st)
        return None

    @asynccontextmanager
    async def slot(self, user_id):
        sem = self._usem.get(user_id)
        if sem is None:
            sem = self._usem[user_id] = asyncio.Semaphore(self.parallel)
        if self._gsem is None:
            self._gsem = asyncio.Semaphore(self.global_limit)
        async with sem:
            async with self._gsem:
                yield


MANAGER = TaskManager()


# -------------------------------------------------------------
# PANEL TEXT (HTML)
# -------------------------------------------------------------
def render_meta(t):
    """Metadata lines shown under a task once the step is over (the live bar is the normal stage block)."""
    if not t.meta_status or t.stage == "Metadata":
        return ""
    if not t.meta_engine:                   # off / skipped: there was no progress to show
        return f"Metadata: {t.meta_status}\n"
    took = "<1s" if t.meta_time < 1 else fmt_time(t.meta_time)
    if not t.meta_status.startswith("✅"):
        return f"Metadata: {t.meta_status} in {took} ({escape(t.meta_engine)})\n"
    lines = [f"\n<b>Metadata: {t.meta_status}</b>", f"{make_bar(100)} 100.00%"]
    if t.meta_engine != "mkvpropedit":      # in-place edit copies nothing: no bytes or speed to show
        speed = t.meta_size / max(t.meta_time, 0.1)
        lines += [f"Processed: {fmt_size(t.meta_size)}", f"Size: {fmt_size(t.meta_size)}",
                  f"Speed: {fmt_size(speed)}/s"]
    lines += [f"Time: {took}", f"Engine: {escape(t.meta_engine)}"]
    return "\n".join(lines) + "\n\n"


def render_panel(mgr, user_id, max_queue):
    active = mgr.active(user_id)
    running = [t for t in active if t.state == "running"]
    queued = len(active) - len(running)

    if not active:
        return "<b>✅ No active tasks</b>", []

    now = time.time()
    if max_queue:
        parts = [f"<b>Tasks: {len(active)}/{max_queue}</b>"]
    else:                                   # unlimited queue: running / total waiting
        parts = [f"<b>Tasks: {len(running)}/{len(active)}</b>"]
    if queued:
        parts[0] += f"   ⏳ Queued: {queued}"

    for i, t in enumerate(running, 1):
        elapsed = fmt_time(now - t.stage_start)
        parts.append(
            "──────────────\n"
            f"<b>{i}. {t.stage}</b>\n"
            f"<code>{escape(t.name[:45])}</code>\n"
            f"{make_bar(t.percent)} {t.percent:.2f}%\n"
            f"Processed: {fmt_size(t.done)}\n"
            f"Size: {fmt_size(t.total)}\n"
            f"Speed: {fmt_size(t.current_speed())}/s\n"
            f"ETA: {t.eta()}\n"
            f"Elapsed: {elapsed}\n"
            f"Upload: Telegram\n"
            f"Engine: {escape(t.engine)}\n"
            + render_meta(t) +
            f"User: {escape(t.user_name)} ({t.user_id})"
        )
    if not running:
        parts.append("⏳ Starting...")
    return "\n".join(parts), running
