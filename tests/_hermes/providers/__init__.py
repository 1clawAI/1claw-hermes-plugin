"""Test stand-in for Hermes's provider registry (the real base.py sits beside it)."""
REGISTERED = {}
def register_provider(profile):
    REGISTERED[profile.name] = profile
