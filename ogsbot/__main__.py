import logging

from .bot import OGSBot
from .config import load_config


def main() -> None:
    config = load_config()
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    OGSBot(config).run(config.discord_token, log_handler=None)


if __name__ == "__main__":
    main()
