"""``python -m shiftlead``: print the settings Shiftlead would use (secrets masked)."""

from shiftlead.config import get_settings


def main() -> None:
    settings = get_settings()
    for name, value in settings.model_dump().items():
        print(f"{name:<18} {value}")


if __name__ == "__main__":
    main()
