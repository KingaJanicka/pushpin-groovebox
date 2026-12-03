"""isobar's Track, for the browser: just enough for sequencer/isobar_threads.py to patch."""


class Track:
    def __init__(self, timeline=None, event=None):
        self.timeline = timeline
        self.event = dict(event or {})
        self.is_finished = False

    def update(self, event, quantize=None):
        self.event.update(event)

    def stop(self):
        self.is_finished = True

    def _callback_thread(self):
        pass
