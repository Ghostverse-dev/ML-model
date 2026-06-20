import logging
import datetime
import threading
import queue
import time
from pymongo import MongoClient
from pymongo.errors import PyMongoError


class MongoDBHandler(logging.Handler):
    """
    A non-blocking, fault-tolerant logging handler that writes log records to
    a MongoDB collection.

    Design decisions:
    - All DB inserts run on a dedicated daemon thread via an in-memory queue,
      so log calls never block the request thread.
    - MongoClient is lazy-loaded in the worker thread to prevent synchronous DNS 
      lookups from crashing the main FastAPI startup sequence.
    - A circuit-breaker skips DB writes for COOLDOWN_SECONDS after a failure,
      then retries. This silences the "--- Logging error ---" spam when MongoDB
      is temporarily unreachable.
    - handleError() is intentionally NOT called inside the worker thread so
      that transient network blips don't pollute stderr.
    """

    COOLDOWN_SECONDS = 30   # how long to pause after a failure before retrying
    MAX_QUEUE_SIZE   = 500  # drop oldest entries rather than grow unbounded

    def __init__(self, level=logging.NOTSET):
        super().__init__(level)

        self.client = None
        self.db = None
        self.collection = None

        # Circuit-breaker state
        self._failed_at: float | None = None
        self._lock = threading.Lock()

        # Background worker
        self._queue: queue.Queue = queue.Queue(maxsize=self.MAX_QUEUE_SIZE)
        self._worker = threading.Thread(target=self._process_queue, daemon=True, name="mongo-log-worker")
        self._worker.start()

    # ------------------------------------------------------------------
    # Public API (called by the logging framework on the request thread)
    # ------------------------------------------------------------------

    def emit(self, record):
        """Enqueue the record; never block, never raise."""
        try:
            self._queue.put_nowait(record)
        except queue.Full:
            pass  # Drop the record rather than block or error

    # ------------------------------------------------------------------
    # Internal worker (runs on its own daemon thread)
    # ------------------------------------------------------------------

    def _is_circuit_open(self) -> bool:
        """Return True if we are currently in the cool-down period."""
        with self._lock:
            if self._failed_at is None:
                return False
            if time.monotonic() - self._failed_at >= self.COOLDOWN_SECONDS:
                # Cool-down elapsed — reset and allow a retry
                self._failed_at = None
                return False
            return True

    def _trip_circuit(self):
        with self._lock:
            self._failed_at = time.monotonic()

    def _init_client(self):
        if self.client is None:
            # Import settings here to avoid circular imports during startup
            from core.config import settings
            self.client = MongoClient(settings.MONGO_URI, serverSelectionTimeoutMS=2000)
            self.db = self.client["storybook"]
            self.collection = self.db["system_logs"]

    def _process_queue(self):
        while True:
            record = self._queue.get()  # blocks until a record arrives
            if self._is_circuit_open():
                self._queue.task_done()
                continue
            try:
                self._init_client()
                
                log_doc = {
                    "timestamp": datetime.datetime.fromtimestamp(record.created),
                    "level":     record.levelname,
                    "name":      record.name,
                    "message":   record.getMessage(),
                    "filename":  record.filename,
                    "funcName":  record.funcName,
                    "lineno":    record.lineno,
                }
                if record.exc_info:
                    fmt = self.formatter or logging.Formatter()
                    log_doc["exc_text"] = fmt.formatException(record.exc_info)

                self.collection.insert_one(log_doc)

            except PyMongoError:
                # Trip the circuit so we stop hammering a down server
                self._trip_circuit()
                # Clear client to force reconnection attempt later
                self.client = None
            except Exception:
                # Unexpected error — trip circuit to be safe, but stay silent
                self._trip_circuit()
                self.client = None
            finally:
                self._queue.task_done()
