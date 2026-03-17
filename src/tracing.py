import os
import sys
import logging
import time

logger = logging.getLogger(__name__)

# Retry auth at startup in case Langfuse init (project/API keys) finishes just after container start
_LANGFUSE_AUTH_RETRIES = 5
_LANGFUSE_AUTH_RETRY_DELAY_SEC = 3


def configure_tracing():
    """
    Initialize Langfuse and log tracing status at startup.

    Tracing is controlled by environment variables:
      - LANGFUSE_SECRET_KEY   authenticates with Langfuse
      - LANGFUSE_PUBLIC_KEY   identifies the project
      - LANGFUSE_BASE_URL     Langfuse endpoint (cloud or self-hosted)

    When configured, validates that the Langfuse project and API keys exist
    (auth_check). If validation fails after retries, the process exits with
    code 1 so the container fails to start.

    When the env vars are absent, @observe() is a no-op and the
    CallbackHandler silently skips — zero overhead in dev/test.
    """
    secret_key = os.getenv("LANGFUSE_SECRET_KEY")
    public_key = os.getenv("LANGFUSE_PUBLIC_KEY")
    base_url = os.getenv("LANGFUSE_BASE_URL", "https://cloud.langfuse.com")

    if not secret_key or not public_key:
        logger.info(
            "Langfuse tracing is disabled. "
            "Set LANGFUSE_SECRET_KEY and LANGFUSE_PUBLIC_KEY to enable."
        )
        return

    logger.info(
        "Langfuse tracing enabled — endpoint: '%s', public_key: %s...",
        base_url,
        (public_key[:12] + "..." if len(public_key) > 12 else public_key),
    )

    try:
        from langfuse import get_client

        client = get_client()
        authenticated = False
        for attempt in range(1, _LANGFUSE_AUTH_RETRIES + 1):
            if client.auth_check():
                authenticated = True
                break
            if attempt < _LANGFUSE_AUTH_RETRIES:
                logger.debug(
                    "Langfuse auth_check attempt %s/%s failed; retrying in %ss (init may still be running).",
                    attempt,
                    _LANGFUSE_AUTH_RETRIES,
                    _LANGFUSE_AUTH_RETRY_DELAY_SEC,
                )
                time.sleep(_LANGFUSE_AUTH_RETRY_DELAY_SEC)

        if authenticated:
            logger.info("Langfuse client authenticated successfully; traces will be sent.")
        else:
            logger.error(
                "Langfuse keys/project validation failed after %s attempts. "
                "Ensure LANGFUSE_BASE_URL is correct and that the project and API keys exist in Langfuse "
                "(Project Settings → API Keys). Self-hosted: check that LANGFUSE_INIT_* created the project.",
                _LANGFUSE_AUTH_RETRIES,
            )
            sys.exit(1)
    except Exception as e:
        logger.error(
            "Langfuse client check failed: %s. Ensure LANGFUSE_BASE_URL is reachable and keys are valid.",
            e,
            exc_info=False,
        )
        sys.exit(1)
