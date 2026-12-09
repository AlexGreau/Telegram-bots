# tally_client.py: mirror a logged transaction into Tally (plan step M2).
# The sheet stays the truth: callers write the sheet first, then call here.
import json
import os
import urllib.error
import urllib.request
from decimal import ROUND_HALF_UP, Decimal

TIMEOUT_SECONDS = 15


def enabled() -> bool:
    return bool(os.getenv("TALLY_API_URL"))


def _money(value: float, places: str) -> str:
    return format(Decimal(str(value)).quantize(Decimal(places), rounding=ROUND_HALF_UP), "f")


def transaction_payload(txn_id: str, item: dict) -> dict:
    """The Tally create body for a confirmed bot item, keyed by the sheet's id."""
    body = {
        "id": txn_id,
        "type": item["txn_type"],
        "amount": _money(item["amount"], "0.0001"),
        "currency": item["currency"],
        "date": item["date"],
        "category": item["category"],
        "description": item["description"],
        "merchant": item.get("merchant", ""),
        "notes": item.get("notes", ""),
        "tags": [t for t in (item.get("tags") or "").split(",") if t],
        "payment_method": item.get("payment_method", ""),
        "recurring": bool(item.get("recurring")),
        "linked_id": item.get("linked_id", ""),
        "source": "telegram",
    }
    if item["currency"] != "SGD":
        # Same rule as the M1 import: a 6-place rate; Tally derives amount_sgd from it.
        rate = Decimal(str(item["amount_sgd"])) / Decimal(body["amount"])
        body["fx_rate"] = format(rate.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP), "f")
    return body


class TallyError(Exception):
    pass


def _post(path: str, body: dict, chat_id: int) -> int:
    req = urllib.request.Request(
        os.environ["TALLY_API_URL"].rstrip("/") + path,
        data=json.dumps(body).encode(),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-API-Key": os.environ["TALLY_API_KEY"],
            "X-Telegram-Bot-Api-Secret-Token": os.environ["TALLY_WEBHOOK_SECRET"],
            "X-Telegram-Chat-Id": str(chat_id),
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
            return resp.status
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("error", "")
        except ValueError:
            msg = ""
        raise TallyError(f"{e.code} {msg}".strip()) from None


def _post_retrying(path: str, body: dict, chat_id: int) -> int:
    # One retry on a network error only: a repeated create with the same id is a no-op (ADR 0030).
    try:
        return _post(path, body, chat_id)
    except (urllib.error.URLError, TimeoutError):
        return _post(path, body, chat_id)


def mirror(txn_id: str, item: dict, chat_id: int) -> None:
    """Create the category if the bot just added it, then the transaction. Raises on failure."""
    if item.get("new_category"):
        try:
            _post_retrying("/api/categories", {"name": item["new_category"], "kind": item["txn_type"]}, chat_id)
        except TallyError as e:
            if not str(e).startswith("409"):  # already in Tally: fine
                raise
    _post_retrying("/api/transactions", transaction_payload(txn_id, item), chat_id)
