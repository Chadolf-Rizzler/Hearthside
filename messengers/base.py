"""The one interface a chat service implements, so a second adapter (Discord) needs no refactor elsewhere."""


class Channel:
    """A chat service: one poll loop, its own status, and one way to reach its person."""

    name = ""

    def start(self, stop):
        """Run the channel's poll loop until `stop` (a threading.Event) is set."""
        raise NotImplementedError

    def stop(self):
        """Stop the channel's work; a channel that never started may ignore this."""

    def status(self):
        """What the console, `hearthside check` and the page show: {name, connected, username, last_error, allowed}."""
        return {"name": self.name, "connected": False, "username": "", "last_error": "", "allowed": 0}

    def send_text(self, chat_id, text):
        """Deliver `text` to one conversation. Returns True when it was sent."""
        raise NotImplementedError

    def notify_proactive(self, text):
        """Forward one of her own quiet remarks, when the channel's config allows it. False when it did not."""
        return False

    def notify(self, text):
        """A line he explicitly asked to be told (a reminder): past the channel's own quiet hours and caps.
        False when it did not go out."""
        return False
