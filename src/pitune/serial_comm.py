from __future__ import annotations

import threading
from typing import Callable

try:
    import serial
except ImportError:  # pragma: no cover - exercised in environments without pyserial
    serial = None


class SerialManager:
    def __init__(
        self,
        message_callback: Callable[[str], None] | None = None,
        status_callback: Callable[[str], None] | None = None,
        serial_factory: Callable[..., object] | None = None,
    ) -> None:
        self._message_callback = message_callback
        self._status_callback = status_callback
        self._serial_factory = serial_factory
        self._serial_port: object | None = None
        self._write_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._reader_thread: threading.Thread | None = None

    @property
    def is_connected(self) -> bool:
        return self._serial_port is not None

    def connect(self, port: str, baudrate: int, timeout: float = 0.1) -> None:
        if self.is_connected:
            self.disconnect()

        factory = self._serial_factory
        if factory is None:
            if serial is None:
                raise RuntimeError("pyserial is not installed.")
            factory = serial.Serial

        self._serial_port = factory(port=port, baudrate=baudrate, timeout=timeout)
        self._stop_event.clear()
        self._reader_thread = threading.Thread(
            target=self._receive_loop,
            name="serial-reader",
            daemon=True,
        )
        self._reader_thread.start()

    def disconnect(self) -> None:
        self._stop_event.set()
        serial_port = self._serial_port
        self._serial_port = None

        if serial_port is not None:
            close = getattr(serial_port, "close", None)
            if callable(close):
                close()

        thread = self._reader_thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=0.5)
        self._reader_thread = None

    def send_command(self, message: str) -> None:
        encoded = message.encode("ascii")
        with self._write_lock:
            serial_port = self._serial_port
            if serial_port is None:
                raise RuntimeError("Serial port is not connected.")

            write = getattr(serial_port, "write")
            write(encoded)

            flush = getattr(serial_port, "flush", None)
            if callable(flush):
                flush()

    def read_serial_message(self) -> str | None:
        serial_port = self._serial_port
        if serial_port is None:
            return None

        readline = getattr(serial_port, "readline")
        raw = readline()
        if not raw:
            return None

        return raw.decode("utf-8", errors="replace").rstrip("\r\n")

    def _receive_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                message = self.read_serial_message()
            except Exception as exc:  # pragma: no cover - runtime path
                self._emit_status(f"串口接收异常: {exc}")
                break

            if message is not None and self._message_callback is not None:
                self._message_callback(message)

    def _emit_status(self, message: str) -> None:
        if self._status_callback is not None:
            self._status_callback(message)
