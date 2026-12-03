"""JACK for the browser: there's no JACK server; anything that needs one fails as without one."""


class JackError(Exception):
    pass


class Client:
    def __init__(self, *a, **k):
        raise JackError("no JACK server in the browser")
