"""`python -m messengers`: the supervised chat service the launcher starts beside her other services."""

from messengers.service import main


# Guarded: the smoke test and any importer may import this module without starting the service on its port.
if __name__ == "__main__":
    main()
