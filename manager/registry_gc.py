"""Conservative registry cleanup; invoked by the single controller."""
import json
import logging
import time

def collect(registry, ledger, status):
    from reconcile import save
    old = json.loads(ledger.read_text()) if ledger.exists() else {}
    new = {}
    now = time.time()
    for path in registry.glob("*.json"):
        job = path.stem
        try:
            if not job.isdigit() or path.is_symlink():
                continue
            stat = path.stat()
            data = json.loads(path.read_text())
            if data.get("job_id") != job:
                continue
            st = status(job)
            if st not in {"DONE", "EXIT", "MISSING"}:
                continue
            signature = [stat.st_ino, stat.st_mtime_ns, stat.st_size, st]
            prev = old.get(job, {})
            if prev.get("signature") != signature:
                prev = {"signature": signature, "first": now, "count": 0}
            prev["count"] += 1
            new[job] = prev
            if now - prev["first"] < 3600 or prev["count"] < 3:
                continue
            # Recheck immediately before unlink; do not remove a rewritten record.
            if status(job) != st or path.stat() != stat:
                continue
            path.unlink()
            path.with_suffix(".drain").unlink(missing_ok=True)
            new.pop(job, None)
            logging.info("REGISTRY_REMOVED job=%s status=%s", job, st)
        except Exception as exc:
            new.pop(job, None)
            logging.warning("REGISTRY_GC_SKIP job=%s error=%s", job, type(exc).__name__)
    save(ledger, new)
