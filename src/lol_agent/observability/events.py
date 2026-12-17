import json
import logging
from datetime import datetime, timezone

logger = logging.getLogger("lol_agent")


def emit(event, **fields):
    # Callers provide metrics and pseudonymous identifiers, never raw prompts or tokens.
    logger.info(json.dumps({"time": datetime.now(timezone.utc).isoformat(),
                            "event": event, **fields}, ensure_ascii=False))
