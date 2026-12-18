"""CyanManager trigger for "Batteries to CyanHouse": always true, so the function runs
every interval (10 s in the profile) and publishes the batteries (publish.py)."""


def check() -> bool:
    return True
