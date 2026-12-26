import logging

import httpx
from telegram.ext import Application, ApplicationBuilder, MessageHandler, filters

from app.bot import handlers
from app.core import config
from app.core.logging_config import setup_logging

logger = logging.getLogger(__name__)


async def post_init_handler(application: Application) -> None:
    client = httpx.AsyncClient(timeout=10)
    logger.debug("HTTP client saved to bot!")
    application.bot_data["http_client"] = client


async def post_stop_handler(application: Application) -> None:
    client = application.bot_data["http_client"]
    await client.aclose()
    logger.debug("HTTP client closed!")


def main() -> None:
    setup_logging()
    logger.info("Starting Telegram bot...")

    application = (
        ApplicationBuilder()
        .token(config.BOT_TOKEN)
        .post_init(post_init_handler)
        .post_stop(post_stop_handler)
        .concurrent_updates(True)
        .build()
    )

    message_handler = MessageHandler(
        filters.TEXT & (~filters.COMMAND), handlers.handle_order_message
    )
    application.add_handler(message_handler)
    logger.info("Telegram bot started!")

    application.run_polling()


if __name__ == "__main__":
    main()
