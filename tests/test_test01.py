from __future__ import annotations

import threading
import time
import unittest

from pitune.serial_comm import SerialManager


class ConcurrentFakeSerial:
    def __init__(self, **_kwargs) -> None:
        self.writes: list[bytes] = []
        self.flush_count = 0
        self.active_calls = 0
        self.max_active_calls = 0
        self._guard = threading.Lock()

    def write(self, data: bytes) -> None:
        with self._guard:
            self.active_calls += 1
            if self.active_calls > self.max_active_calls:
                self.max_active_calls = self.active_calls
        time.sleep(0.02)
        self.writes.append(data)
        with self._guard:
            self.active_calls -= 1

    def flush(self) -> None:
        self.flush_count += 1

    def readline(self) -> bytes:
        return b""

    def close(self) -> None:
        return None


class ReadFakeSerial:
    def __init__(self, payloads: list[bytes] | None = None, **_kwargs) -> None:
        self.payloads = list(payloads or [])
        self.closed = False

    def write(self, _data: bytes) -> None:
        return None

    def flush(self) -> None:
        return None

    def readline(self) -> bytes:
        if not self.payloads:
            return b""
        return self.payloads.pop(0)

    def close(self) -> None:
        self.closed = True


class SerialManagerTests(unittest.TestCase):
    def test_send_command_is_serialized(self) -> None:
        serial_port = ConcurrentFakeSerial()
        manager = SerialManager(serial_factory=lambda **_kwargs: serial_port)
        manager.connect(port="COM9", baudrate=115200, timeout=0.1)

        threads = [
            threading.Thread(target=manager.send_command, args=(f"CMD{i}\n",))
            for i in range(5)
        ]

        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        manager.disconnect()

        self.assertEqual(serial_port.max_active_calls, 1)
        self.assertEqual(len(serial_port.writes), 5)
        self.assertEqual(serial_port.flush_count, 5)

    def test_read_serial_message_handles_newline(self) -> None:
        serial_port = ReadFakeSerial([b"$READY\n"])
        manager = SerialManager()
        manager._serial_port = serial_port

        self.assertEqual(manager.read_serial_message(), "$READY")

        manager.disconnect()

    def test_read_serial_message_handles_empty_payload(self) -> None:
        serial_port = ReadFakeSerial([])
        manager = SerialManager()
        manager._serial_port = serial_port

        self.assertIsNone(manager.read_serial_message())

        manager.disconnect()

    def test_read_serial_message_replaces_decode_errors(self) -> None:
        serial_port = ReadFakeSerial([b"\xffABC\n"])
        manager = SerialManager()
        manager._serial_port = serial_port

        self.assertEqual(manager.read_serial_message(), "\ufffdABC")

        manager.disconnect()


if __name__ == "__main__":
    unittest.main()
