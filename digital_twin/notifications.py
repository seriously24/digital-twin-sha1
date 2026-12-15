"""Optional Telegram delivery for new conversations."""

import json
import logging
import os
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)


def notify_new_chat(reference: str, visitor_role: str) -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return

    # Telegram embeds credentials in the URL. Avoid HTTP clients that log URLs.
    try:
        request = Request(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data=json.dumps({
                "chat_id": chat_id,
                "text": f"🟢 Digital Twin • New visitor started chat #{reference}\nVisitor: {visitor_role}",
            }).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urlopen(request, timeout=5) as response:
            if json.load(response).get("ok") is not True:
                logger.warning("Telegram rejected the new chat alert")
    except Exception:
        # Exception details can include the bot token.
        logger.warning("Could not deliver Telegram new chat alert")
