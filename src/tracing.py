import os
import logging

logger = logging.getLogger(__name__)


def configure_tracing():
    """
    Initialize Langfuse and log tracing status at startup.

    Tracing is controlled by environment variables:
      - LANGFUSE_SECRET_KEY   authenticates with Langfuse
      - LANGFUSE_PUBLIC_KEY   identifies the project
      - LANGFUSE_BASE_URL     Langfuse endpoint (cloud or self-hosted)

    When configured, two layers of tracing are active:
      1. LangChain CallbackHandler auto-traces all chain.invoke() calls
      2. @observe() decorators trace custom orchestration logic

    When the env vars are absent, @observe() is a no-op and the
    CallbackHandler silently skips — zero overhead in dev/test.
    """
    secret_key = os.getenv("LANGFUSE_SECRET_KEY")
    public_key = os.getenv("LANGFUSE_PUBLIC_KEY")
    base_url = os.getenv("LANGFUSE_BASE_URL", "https://cloud.langfuse.com")

    if secret_key and public_key:
        logger.info(f"Langfuse tracing enabled — endpoint: '{base_url}'")
    else:
        logger.info(
            "Langfuse tracing is disabled. "
            "Set LANGFUSE_SECRET_KEY and LANGFUSE_PUBLIC_KEY to enable."
        )
