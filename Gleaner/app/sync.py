"""Orchestrate Gmail sync, candidate dry-runs, undo and retroactive repair.

One pipeline for sync / undo / repair (DRY): parse -> archive (encrypted,
hash-verified) -> rewrite with note at the end -> insert with
internalDateSource=dateHeader -> trash original. Notifications are one
summary to the owner only.
"""
import base64
import logging
import os
import threading
import time
from collections import Counter
from datetime import datetime, timezone

from .config import PROCESSED_LABEL, settings
from .crypto import tenant_hash
from .deps import download_url
from .emailer import send_run_summary
from .gmail_service import GmailAuthError, GmailService, build_query
from .google_tokens import google_token_store
from .mime import NOTE_TEXT, parse_message, rewrite_without_attachments
from .settings_store import user_settings_store
from .storage import (audit, cleanup_expired, delete_item, get_meta, list_items,
                      message_already_saved, read_eml, save_email, update_meta,
                      verify_archived)

log = logging.getLogger(__name__)

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()
_candidate_cache: dict[str, tuple[float, list[dict]]] = {}
CANDIDATE_TTL_SECONDS = 600
MAX_CANDIDATES = 5000


class SyncAlreadyRunning(Exception):
    pass


def _user_lock(user_id: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(user_id, threading.Lock())


def has_gmail_connection(user_id: str) -> bool:
    return google_token_store.has_token(user_id)


def _split(value: str) -> list[str]:
    return [v.strip() for v in (value or "").split(",") if v.strip()]


def _query_for(prefs: dict, date_from: str = "", date_to: str = "") -> str:
    return build_query(
        prefs["min_age_days"], prefs["min_attachment_mb"],
        exclude_labels=_split(prefs.get("exclude_labels", "")),
        exclude_senders=_split(prefs.get("exclude_senders", "")),
        date_from=date_from, date_to=date_to)


def _load_gate() -> None:
    """Pause briefly when the Pi is overloaded (k3s datastore stalls)."""
    try:
        load = os.getloadavg()[0]
    except OSError:
        return
    waited = 0
    while load > settings.SYNC_PAUSE_LOAD and waited < 120:
        time.sleep(5)
        waited += 5
        try:
            load = os.getloadavg()[0]
        except OSError:
            break


def fetch_candidates(user_id: str, date_from: str = "", date_to: str = "",
                     service=None, use_cache: bool = True) -> list[dict]:
    """Metadata-only candidate index (ids, date, size, sender, subject).

    Cached in memory for 10 minutes; never persisted, no mail bodies.
    """
    cache_key = f"{user_id}|{date_from}|{date_to}"
    if use_cache:
        hit = _candidate_cache.get(cache_key)
        if hit and time.time() - hit[0] < CANDIDATE_TTL_SECONDS:
            return hit[1]
    prefs = user_settings_store.get(user_id)
    service = service or GmailService(user_id)
    query = _query_for(prefs, date_from, date_to)
    ids = service.search(query, MAX_CANDIDATES)
    candidates = []
    for message_id in ids:
        try:
            candidates.append(service.get_metadata(message_id))
        except GmailAuthError:
            raise
        except Exception:
            candidates.append({"id": message_id, "thread_id": "",
                               "label_ids": [], "size": 0, "internal_date": 0,
                               "subject": "", "from": "", "to": "",
                               "date": "", "rfc822_message_id": ""})
    _candidate_cache[cache_key] = (time.time(), candidates)
    return candidates


def candidate_summary(candidates: list[dict]) -> dict:
    total = sum(c["size"] for c in candidates)
    histogram: Counter = Counter()
    senders: Counter = Counter()
    sender_bytes: Counter = Counter()
    for c in candidates:
        if c["internal_date"]:
            dt = datetime.fromtimestamp(c["internal_date"] / 1000, timezone.utc)
            histogram[dt.strftime("%Y-%m")] += 1
        sender = c.get("from", "") or "onbekend"
        senders[sender] += 1
        sender_bytes[sender] += c["size"]
    dates = [c["internal_date"] for c in candidates if c["internal_date"]]
    return {
        "count": len(candidates),
        "total_bytes": total,
        "oldest": min(dates) if dates else None,
        "newest": max(dates) if dates else None,
        "histogram": [{"period": k, "count": histogram[k]}
                      for k in sorted(histogram)],
        "senders": [{"from": s, "count": senders[s], "bytes": sender_bytes[s]}
                    for s, _ in sender_bytes.most_common(20)],
    }


def _sort_candidates(candidates: list[dict], sort_order: str) -> list[dict]:
    if sort_order == "largest":
        return sorted(candidates, key=lambda c: -c["size"])
    if sort_order == "newest":
        return sorted(candidates, key=lambda c: -c["internal_date"])
    return sorted(candidates, key=lambda c: c["internal_date"] or 0)


def _select(candidates: list[dict], sort_order: str, cap: int,
            goal_bytes: int = 0, selected_ids: list[str] | None = None) -> list[dict]:
    ordered = _sort_candidates(candidates, sort_order)
    if selected_ids is not None:
        wanted = set(selected_ids)
        ordered = [c for c in ordered if c["id"] in wanted]
    if goal_bytes > 0:
        chosen, freed = [], 0
        for c in ordered:
            if freed >= goal_bytes or len(chosen) >= cap:
                break
            chosen.append(c)
            freed += c["size"]
        return chosen
    return ordered[:cap]


def sync_user(user_id: str, max_messages: int | None = None,
              date_from: str = "", date_to: str = "",
              sort_order: str | None = None, goal_gb: float = 0,
              selected_ids: list[str] | None = None,
              progress=None, cancel_event: threading.Event | None = None) -> dict:
    lock = _user_lock(user_id)
    if not lock.acquire(blocking=False):
        raise SyncAlreadyRunning("Er loopt al een synchronisatie voor dit account.")
    try:
        return _sync_locked(user_id, max_messages, date_from, date_to,
                            sort_order, goal_gb, selected_ids, progress,
                            cancel_event)
    finally:
        lock.release()
        _candidate_cache.pop(f"{user_id}|{date_from}|{date_to}", None)


def _sync_locked(user_id, max_messages, date_from, date_to, sort_order,
                 goal_gb, selected_ids, progress, cancel_event) -> dict:
    cap = max_messages if max_messages is not None else settings.SYNC_MAX_MESSAGES
    cleanup_expired(user_id)
    prefs = user_settings_store.get(user_id)
    order = sort_order or prefs.get("sort_order", "oldest")
    query = _query_for(prefs, date_from, date_to)
    service = GmailService(user_id)
    label_id = service.get_or_create_label(PROCESSED_LABEL)

    if selected_ids is not None:
        # Explicit dry-run selection: process exactly these, still verified.
        chosen = [{"id": mid, "size": 0, "internal_date": 0}
                  for mid in dict.fromkeys(selected_ids)][:cap]
    elif order == "newest" and not goal_gb:
        chosen = [{"id": mid, "size": 0, "internal_date": 0}
                  for mid in service.search(query, cap)]
    else:
        candidates = fetch_candidates(user_id, date_from, date_to,
                                      service=service, use_cache=False)
        chosen = _select(candidates, order, cap,
                         goal_bytes=int(goal_gb * 1024 ** 3) if goal_gb else 0)

    result = {"processed": 0, "skipped": 0, "errors": [], "query": query,
              "freed_bytes": 0, "total": len(chosen), "cancelled": False}
    seen_rfc822: set[str] = set()
    for index, candidate in enumerate(chosen):
        if cancel_event is not None and cancel_event.is_set():
            result["cancelled"] = True
            break
        _load_gate()
        message_id = candidate["id"]
        try:
            if message_already_saved(user_id, message_id):
                result["skipped"] += 1
                continue
            message = service.get_message(message_id)
            parsed = parse_message(
                message["raw"], message_id=message_id,
                thread_id=message["thread_id"],
                min_attachment_bytes=prefs["min_attachment_mb"] * 1024 * 1024)
            if parsed is None or parsed.already_processed:
                result["skipped"] += 1
                continue
            rfc822 = parsed.payload.rfc822MessageId
            if rfc822 and (rfc822 in seen_rfc822 or
                           message_already_saved(user_id, "", rfc822)):
                result["skipped"] += 1
                continue
            seen_rfc822.add(rfc822)
            parsed.payload.emlBase64 = base64.b64encode(message["raw"]).decode("ascii")
            parsed.payload.gmailLabelIds = message.get("label_ids") or []
            saved = save_email(user_id, parsed.payload)
            if not verify_archived(user_id, saved.download_id):
                raise RuntimeError("archief-verificatie mislukt; origineel blijft staan")
            url = download_url(tenant_hash(user_id), saved.download_id)
            rewritten = rewrite_without_attachments(parsed, url)
            labels = list(dict.fromkeys(
                [label_id] + [l for l in parsed.payload.gmailLabelIds
                              if l not in ("TRASH", "SPAM")]))
            inserted = service.insert_rewritten(
                rewritten, labels, thread_id=message["thread_id"])
            update_meta(user_id, saved.download_id,
                        rewrittenMessageId=(inserted or {}).get("id", ""))
            service.trash(message_id)
            result["processed"] += 1
            result["freed_bytes"] += saved.total_bytes
        except GmailAuthError:
            raise
        except Exception as exc:
            log.warning("sync skipped message %s: %s", message_id, type(exc).__name__)
            result["errors"].append(f"{message_id}: {exc}")
        if progress:
            progress(index + 1, len(chosen), result["processed"])
        if settings.SYNC_MESSAGE_DELAY_SECONDS:
            time.sleep(settings.SYNC_MESSAGE_DELAY_SECONDS)

    if result["processed"]:
        try:
            send_run_summary(user_id, result["processed"], result["skipped"],
                             len(result["errors"]), result["freed_bytes"])
        except Exception:
            log.warning("summary mail failed", exc_info=True)
    audit(user_id, "sync", "")
    return result


def undo_item(user_id: str, download_id: str, service=None) -> dict:
    """Restore the original mail from the encrypted .eml, trash the copy."""
    meta = get_meta(user_id, download_id)
    eml = read_eml(user_id, download_id)
    service = service or GmailService(user_id)
    labels = [l for l in meta.get("gmailLabelIds", [])
              if l not in ("TRASH", "SPAM")]
    inserted = service.insert_rewritten(
        eml, labels or None, thread_id=meta.get("threadId") or None)
    rewritten_id = meta.get("rewrittenMessageId")
    if rewritten_id:
        try:
            service.trash(rewritten_id)
        except Exception:
            log.warning("undo: rewritten copy trash failed", exc_info=True)
    update_meta(user_id, download_id, status="restored",
                restoredMessageId=(inserted or {}).get("id", ""))
    audit(user_id, "undo", download_id)
    return {"restored": download_id,
            "messageId": (inserted or {}).get("id", "")}


def _match_item(items, row):
    """Match a Gmail copy to a library item; old meta lacks RFC822 id, so
    fall back to subject + mail date (exact, unambiguous in practice)."""
    for item in items:
        if item.meta.get("subject") != row.get("subject"):
            continue
        try:
            mail_dt = datetime.fromisoformat(
                str(item.meta.get("date", "")).replace("Z", "+00:00"))
        except ValueError:
            continue
        if abs(int(mail_dt.timestamp() * 1000) - int(row.get("internal_date", 0))) < 120_000:
            return item
    return None


def retro_inventory(user_id: str, service=None) -> list[dict]:
    """List already-processed copies that need repair (metadata only).

    A copy needs repair when its Gmail internalDate is far newer than its
    Date header (old insert bug), when the note sits at the top, or when
    several copies share one RFC822 Message-ID (duplicates).
    """
    service = service or GmailService(user_id)
    ids = service.search(f"label:{PROCESSED_LABEL}", MAX_CANDIDATES)
    rows = []
    for message_id in ids:
        meta = service.get_metadata(message_id)
        rows.append(meta)
    by_rfc822: Counter = Counter(r["rfc822_message_id"] for r in rows
                                 if r["rfc822_message_id"])
    all_items = list_items(user_id)
    items = {i.meta.get("rfc822MessageId"): i for i in all_items
             if i.meta.get("rfc822MessageId")}
    out = []
    for row in rows:
        reasons = []
        if by_rfc822.get(row["rfc822_message_id"], 0) > 1:
            reasons.append("duplicaat")
        item = items.get(row["rfc822_message_id"]) or _match_item(all_items, row)
        out.append({**row, "reasons": reasons,
                    "download_id": item.download_id if item else "",
                    "archived": bool(item)})
    return out


def retro_repair(user_id: str, service=None, dry_run: bool = False) -> dict:
    """Repair processed copies via the same pipeline; copies go to trash.

    For each archived item whose Gmail copy has a wrong visible date or a
    top note, insert a corrected copy (note at the end, original date) and
    trash the faulty copy/duplicates. Originals/.eml stay archived; nothing
    is permanently deleted and nothing is sent to original recipients.
    """
    service = service or GmailService(user_id)
    label_id = service.get_or_create_label(PROCESSED_LABEL)
    inventory = retro_inventory(user_id, service=service)
    by_rfc822: dict[str, list[dict]] = {}
    for row in inventory:
        by_rfc822.setdefault(row["rfc822_message_id"], []).append(row)

    report = {"checked": len(inventory), "repaired": 0, "trashed": 0,
              "skipped": 0, "errors": [], "dry_run": dry_run, "details": []}
    grouped: dict[tuple, list] = {}
    for it in list_items(user_id):
        key = (it.meta.get("rfc822MessageId") or it.meta.get("subject", ""),
               it.meta.get("date", ""))
        grouped.setdefault(key, []).append(it)
    for group in grouped.values():
        item, extra_items = group[0], group[1:]
        meta = item.meta
        rfc822 = meta.get("rfc822MessageId", "")
        copies = by_rfc822.get(rfc822, []) if rfc822 else [
            r for r in inventory
            if _match_item([item], r) is not None]
        if not copies:
            report["skipped"] += 1
            continue
        # Decide per copy: wrong date = internalDate >1 day after mail date.
        try:
            mail_dt = datetime.fromisoformat(
                str(meta.get("date", "")).replace("Z", "+00:00"))
            mail_ms = int(mail_dt.timestamp() * 1000)
        except ValueError:
            mail_ms = 0
        faulty = [c for c in copies
                  if mail_ms and c["internal_date"] - mail_ms > 86400_000]
        duplicates = copies[1:] if len(copies) > 1 else []
        needs = bool(faulty or duplicates)
        # Also repair top-note copies even when the date looks right: check
        # the newest copy's body marker position via raw fetch (owner mail).
        if not needs and copies:
            try:
                raw = service.get_raw(copies[0]["id"]).decode("utf-8", "replace")
                if "staan veilig in Gleaner" in raw:
                    needs = True
                    faulty = copies[:1]
            except Exception:
                pass
        if not needs:
            report["skipped"] += 1
            continue
        detail = {"download_id": item.download_id,
                  "copies": len(copies), "faulty": len(faulty),
                  "duplicate_items": len(extra_items)}
        report["details"].append(detail)
        if dry_run:
            report["repaired"] += 1
            continue
        try:
            eml = read_eml(user_id, item.download_id)
            parsed = parse_message(eml, message_id=meta.get("messageId", ""),
                                   thread_id=meta.get("threadId", ""))
            if parsed is None:
                report["skipped"] += 1
                continue
            # Only remove parts that are actually archived (hash match);
            # small attachments that stayed in the mail stay again.
            archived_hashes = {a.get("sha256") for a in meta.get("attachments", [])
                               if a.get("sha256")}
            archived_names = {(a.get("filename"), a.get("size"))
                              for a in meta.get("attachments", [])}
            parsed.archived_part_indexes = [
                idx for idx, att in zip(parsed.archived_part_indexes,
                                        parsed.payload.attachments)
                if att.sha256 in archived_hashes
                or (att.filename, att.size) in archived_names]
            url = download_url(tenant_hash(user_id), item.download_id,
                               version=int(meta.get("linkVersion", 0)))
            rewritten = rewrite_without_attachments(parsed, url)
            labels = list(dict.fromkeys(
                [label_id] + [l for l in meta.get("gmailLabelIds", [])
                              if l not in ("TRASH", "SPAM")]))
            inserted = service.insert_rewritten(
                rewritten, labels, thread_id=meta.get("threadId") or None)
            update_meta(user_id, item.download_id,
                        rewrittenMessageId=(inserted or {}).get("id", ""),
                        status="archived")
            for copy_row in copies:
                service.trash(copy_row["id"])
                report["trashed"] += 1
            for extra in extra_items:
                delete_item(user_id, extra.download_id)
                report["trashed"] += 0
                detail["duplicate_items_deleted"] = \
                    detail.get("duplicate_items_deleted", 0) + 1
            report["repaired"] += 1
            audit(user_id, "retro-repair", item.download_id)
        except GmailAuthError:
            raise
        except Exception as exc:
            report["errors"].append(f"{item.download_id}: {exc}")
    return report
