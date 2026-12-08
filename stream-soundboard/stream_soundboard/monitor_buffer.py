"""Bounded monitor FIFO. Caller serializes access with the monitor lock."""
import numpy as np


class MonitorBuffer:
    def __init__(self, capacity, channels):
        if capacity < 1 or channels < 1:
            raise ValueError("capacity and channels must be positive")
        self.data = np.empty((capacity, channels), dtype=np.float32)
        self.capacity = capacity
        self.clear()

    def clear(self):
        self.read_pos = 0
        self.size = 0

    def push(self, audio):
        """Keep the newest frames on overflow; return the dropped frame count."""
        n = len(audio)
        if not n:
            return 0
        dropped = max(0, self.size + n - self.capacity)
        if n >= self.capacity:
            self.data[:] = audio[-self.capacity:]
            self.read_pos = 0
            self.size = self.capacity
            return dropped
        if dropped:
            self.read_pos = (self.read_pos + dropped) % self.capacity
            self.size -= dropped
        write = (self.read_pos + self.size) % self.capacity
        first = min(n, self.capacity - write)
        self.data[write:write + first] = audio[:first]
        if first < n:
            self.data[:n - first] = audio[first:]
        self.size += n
        return dropped

    def pop_into(self, out):
        """Fill caller-owned output, zero-padding any unavailable frames."""
        out.fill(0)
        n = min(len(out), self.size)
        first = min(n, self.capacity - self.read_pos)
        out[:first] = self.data[self.read_pos:self.read_pos + first]
        if first < n:
            out[first:n] = self.data[:n - first]
        self.read_pos = (self.read_pos + n) % self.capacity
        self.size -= n
        return n
