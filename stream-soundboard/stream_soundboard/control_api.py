"""Opt-in, loopback-only command transport for Stream Deck and local shortcuts."""

from __future__ import annotations

import hmac
import json
import secrets
import socket
import time
from collections import deque
from pathlib import Path

from .persistence import read_object, write_json

ACTIONS = {"next", "back", "skip", "replay", "stop_all", "stop_bgm", "stop_se", "mute"}


def valid_action(action):
    if not isinstance(action, str):
        return False
    return action in ACTIONS or action in {f"slot:{i}" for i in range(1, 41)}


class ControlServer:
    def __init__(self, endpoint):
        self.endpoint = Path(endpoint)
        self.token = secrets.token_hex(24)
        self.recent = deque(maxlen=128)
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.socket.bind(("127.0.0.1", 0))
            self.socket.setblocking(False)
            write_json(self.endpoint, {"port": self.socket.getsockname()[1], "token": self.token})
        except Exception:
            self.socket.close()
            raise

    def poll(self, dispatch):
        for _ in range(32):
            try:
                raw, peer = self.socket.recvfrom(2048)
            except BlockingIOError:
                break
            try:
                data = read_object(raw)
                nonce = data["id"]
                if (
                    peer[0] != "127.0.0.1"
                    or not hmac.compare_digest(data["token"], self.token)
                    or not isinstance(nonce, str)
                    or nonce in self.recent
                    or not abs(time.time() - float(data["time"])) < 2
                    or not valid_action(data["action"])
                ):
                    continue
                self.recent.append(nonce)
                dispatch(data["action"])
                self.socket.sendto(nonce.encode(), peer)
            except (ValueError, TypeError, KeyError, OSError):
                continue

    def discard(self):
        while True:
            try:
                self.socket.recvfrom(2048)
            except BlockingIOError:
                return

    def close(self):
        self.socket.close()
        try:
            if read_object(self.endpoint.read_bytes()).get("token") == self.token:
                self.endpoint.unlink()
        except (OSError, ValueError):
            pass


def send_action(endpoint, action):
    if not valid_action(action):
        raise ValueError("未定義の操作")
    details = read_object(Path(endpoint).read_bytes())
    request_id = secrets.token_hex(8)
    payload = {"action": action, "time": time.time(), "token": details["token"], "id": request_id}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
        client.settimeout(1.5)
        client.connect(("127.0.0.1", int(details["port"])))
        client.send(json.dumps(payload).encode())
        if client.recv(256).decode() != request_id:
            raise ValueError("操作の受理を確認できません")
