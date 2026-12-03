"""psutil for the browser: the one call the settings page makes (memory use)."""


class _MemInfo:
    rss = 0
    vms = 0


class Process:
    def __init__(self, pid=None):
        self.pid = pid

    def memory_info(self):
        return _MemInfo()

    def cpu_percent(self, interval=None):
        return 0.0
