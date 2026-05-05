from __future__ import annotations

from dataclasses import dataclass
import queue
import tkinter as tk
from tkinter import scrolledtext, ttk
from typing import Callable, Mapping

try:
    from serial.tools import list_ports
except ImportError:  # pragma: no cover - exercised in environments without pyserial
    list_ports = None

from pitune.serial_comm import SerialManager


@dataclass(frozen=True)
class ParameterSpec:
    key: str
    name: str
    min_value: float
    max_value: float
    default: float
    precision: int

    @property
    def resolution(self) -> float:
        if self.precision <= 0:
            return 1.0
        return 10 ** (-self.precision)

    def clamp(self, value: float) -> float:
        bounded = min(max(value, self.min_value), self.max_value)
        if self.precision <= 0:
            return float(int(round(bounded)))
        return round(bounded, self.precision)


PARAMETER_SPECS: tuple[ParameterSpec, ...] = (
    ParameterSpec("KP", "KP", 0.0, 10.0, 1.2, 2),
    ParameterSpec("KI", "KI", 0.0, 5.0, 0.3, 2),
    ParameterSpec("KD", "KD", 0.0, 2.0, 0.05, 2),
    ParameterSpec("SPEED", "SPEED", 0.0, 500.0, 100.0, 0),
)
PARAMETER_INDEX = {spec.key: spec for spec in PARAMETER_SPECS}


def format_parameter_value(spec: ParameterSpec, value: float | int) -> str:
    normalized = spec.clamp(float(value))
    if spec.precision <= 0:
        return str(int(round(normalized)))
    rendered = f"{normalized:.{spec.precision}f}".rstrip("0").rstrip(".")
    return rendered or "0"


def parse_parameter_input(spec: ParameterSpec, raw_value: str) -> float | int:
    normalized = spec.clamp(float(raw_value.strip()))
    if spec.precision <= 0:
        return int(round(normalized))
    return normalized


def compute_xor8(text: str) -> str:
    checksum = 0
    for byte in text.encode("ascii"):
        checksum ^= byte
    return f"{checksum:02X}"


def build_param_message(values: Mapping[str, float | int]) -> str:
    segments: list[str] = []
    for spec in PARAMETER_SPECS:
        if spec.key not in values:
            raise KeyError(f"Missing parameter value for {spec.key}")
        rendered = format_parameter_value(spec, values[spec.key])
        segments.append(f"{spec.key}={rendered}")

    payload = "$PARAM," + ",".join(segments)
    checksum = compute_xor8(payload)
    return f"{payload},CHK={checksum}\n"


def describe_parameter_values(values: Mapping[str, float | int]) -> str:
    segments = [
        f"{spec.key}={format_parameter_value(spec, values[spec.key])}"
        for spec in PARAMETER_SPECS
        if spec.key in values
    ]
    return " | ".join(segments)


class ParameterController:
    def __init__(
        self,
        specs: tuple[ParameterSpec, ...] = PARAMETER_SPECS,
        send_callback: Callable[[str], None] | None = None,
    ) -> None:
        self._specs = specs
        self._spec_index = {spec.key: spec for spec in specs}
        self._send_callback = send_callback
        self._values: dict[str, float | int] = {
            spec.key: parse_parameter_input(spec, str(spec.default)) for spec in specs
        }

    def set_numeric_value(self, key: str, value: float | int) -> float | int:
        spec = self._spec_index[key]
        normalized = parse_parameter_input(spec, str(value))
        self._values[key] = normalized
        return normalized

    def set_text_value(self, key: str, raw_value: str) -> float | int:
        spec = self._spec_index[key]
        normalized = parse_parameter_input(spec, raw_value)
        self._values[key] = normalized
        return normalized

    def get_value(self, key: str) -> float | int:
        return self._values[key]

    def collect_values(self) -> dict[str, float | int]:
        return {spec.key: self._values[spec.key] for spec in self._specs}

    def describe_current_values(self) -> str:
        return describe_parameter_values(self.collect_values())

    def build_current_message(self) -> str:
        return build_param_message(self.collect_values())

    def send_current_state(self) -> str:
        message = self.build_current_message()
        if self._send_callback is not None:
            self._send_callback(message)
        return message


class TuneApp(tk.Tk):
    def __init__(self, preview_mode: bool = False) -> None:
        super().__init__()
        self.preview_mode = preview_mode
        self.title("piTune 串口调参")
        self.geometry("900x700")
        self.minsize(780, 560)

        self._ui_queue: queue.Queue[tuple[str, str]] = queue.Queue()
        self._parameter_controls: dict[str, dict[str, object]] = {}
        self._active_drag_key: str | None = None

        self.port_var = tk.StringVar(value=self._default_port())
        self.baudrate_var = tk.StringVar(value="115200")
        self.status_var = tk.StringVar(value="预览模式" if preview_mode else "未连接")
        self.parsed_result_var = tk.StringVar()

        self.serial_manager = SerialManager(
            message_callback=self._queue_message,
            status_callback=self._queue_status,
        )
        self.parameter_controller = ParameterController(send_callback=self._send_serial_message)

        self._build_layout()
        self._refresh_parameter_preview()
        self._set_parameter_controls_enabled(preview_mode)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self._process_ui_queue)

    def _build_layout(self) -> None:
        root = ttk.Frame(self, padding=12)
        root.pack(fill="both", expand=True)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(3, weight=1)

        self._build_serial_frame(root)
        self._build_parameter_frame(root)
        self._build_result_frame(root)
        self._build_log_frame(root)

    def _build_serial_frame(self, parent: ttk.Frame) -> None:
        frame = ttk.LabelFrame(parent, text="串口设置", padding=12)
        frame.grid(row=0, column=0, sticky="ew")
        frame.columnconfigure(1, weight=1)
        frame.columnconfigure(3, weight=1)

        ttk.Label(frame, text="端口").grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.port_combo = ttk.Combobox(
            frame,
            textvariable=self.port_var,
            values=self._list_serial_ports(),
        )
        self.port_combo.grid(row=0, column=1, sticky="ew", padx=(0, 16))

        ttk.Label(frame, text="波特率").grid(row=0, column=2, sticky="w", padx=(0, 8))
        self.baudrate_entry = ttk.Entry(frame, textvariable=self.baudrate_var)
        self.baudrate_entry.grid(row=0, column=3, sticky="ew", padx=(0, 16))

        self.connect_button = ttk.Button(frame, text="连接", command=self._connect_serial)
        self.connect_button.grid(row=0, column=4, padx=(0, 8))

        self.disconnect_button = ttk.Button(
            frame,
            text="断开",
            command=self._disconnect_serial,
            state="disabled",
        )
        self.disconnect_button.grid(row=0, column=5, padx=(0, 8))

        ttk.Label(frame, text="状态").grid(row=0, column=6, sticky="w", padx=(8, 8))
        ttk.Label(frame, textvariable=self.status_var).grid(row=0, column=7, sticky="w")

        if self.preview_mode:
            self.connect_button.configure(state="disabled")
            self.disconnect_button.configure(state="disabled")
            self.port_combo.configure(state="disabled")
            self.baudrate_entry.configure(state="disabled")

    def _build_parameter_frame(self, parent: ttk.Frame) -> None:
        frame = ttk.LabelFrame(parent, text="参数控制", padding=12)
        frame.grid(row=1, column=0, sticky="nsew", pady=(12, 12))
        frame.columnconfigure(1, weight=1)

        for row, spec in enumerate(PARAMETER_SPECS):
            value_var = tk.DoubleVar(value=spec.default)
            entry_var = tk.StringVar(value=format_parameter_value(spec, spec.default))
            display_var = tk.StringVar(value=format_parameter_value(spec, spec.default))

            ttk.Label(frame, text=spec.name, width=10).grid(
                row=row,
                column=0,
                sticky="w",
                padx=(0, 8),
                pady=6,
            )

            scale = tk.Scale(
                frame,
                from_=spec.min_value,
                to=spec.max_value,
                orient="horizontal",
                resolution=spec.resolution,
                showvalue=False,
                variable=value_var,
                command=lambda raw, key=spec.key: self._on_scale_change(key, raw),
                length=360,
            )
            scale.grid(row=row, column=1, sticky="ew", padx=(0, 12), pady=6)
            scale.bind("<ButtonPress-1>", lambda _event, key=spec.key: self._on_scale_press(key))
            scale.bind("<ButtonRelease-1>", lambda _event, key=spec.key: self._on_scale_release(key))

            entry = ttk.Entry(frame, textvariable=entry_var, width=12)
            entry.grid(row=row, column=2, sticky="ew", padx=(0, 12), pady=6)
            entry.bind("<Return>", lambda _event, key=spec.key: self._commit_entry_value(key))
            entry.bind("<FocusOut>", lambda _event, key=spec.key: self._commit_entry_value(key))

            ttk.Label(frame, textvariable=display_var, width=10).grid(
                row=row,
                column=3,
                sticky="w",
                pady=6,
            )

            self._parameter_controls[spec.key] = {
                "spec": spec,
                "value_var": value_var,
                "entry_var": entry_var,
                "display_var": display_var,
                "scale": scale,
                "entry": entry,
            }

    def _build_result_frame(self, parent: ttk.Frame) -> None:
        frame = ttk.LabelFrame(parent, text="参数解析结果", padding=12)
        frame.grid(row=2, column=0, sticky="ew", pady=(0, 12))
        frame.columnconfigure(0, weight=1)

        ttk.Label(
            frame,
            textvariable=self.parsed_result_var,
            justify="left",
            anchor="w",
        ).grid(row=0, column=0, sticky="ew")

    def _build_log_frame(self, parent: ttk.Frame) -> None:
        frame = ttk.LabelFrame(parent, text="日志", padding=12)
        frame.grid(row=3, column=0, sticky="nsew")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)

        self.log_text = scrolledtext.ScrolledText(frame, wrap="word", height=16, state="disabled")
        self.log_text.grid(row=0, column=0, sticky="nsew")

    def _default_port(self) -> str:
        ports = self._list_serial_ports()
        if ports:
            return ports[0]
        return "COM3"

    def _list_serial_ports(self) -> list[str]:
        if list_ports is None:
            return ["COM3"]
        return [item.device for item in list_ports.comports()] or ["COM3"]

    def _connect_serial(self) -> None:
        port = self.port_var.get().strip()
        if not port:
            self._append_log("SYS", "串口号不能为空。")
            return

        try:
            baudrate = int(self.baudrate_var.get().strip())
        except ValueError:
            self._append_log("SYS", "波特率必须是整数。")
            return

        try:
            self.serial_manager.connect(port=port, baudrate=baudrate, timeout=0.1)
        except Exception as exc:
            self.status_var.set("连接失败")
            self._append_log("SYS", f"串口连接失败: {exc}")
            return

        self.status_var.set(f"已连接 {port}@{baudrate}")
        self.connect_button.configure(state="disabled")
        self.disconnect_button.configure(state="normal")
        self._set_parameter_controls_enabled(True)
        self._append_log("SYS", f"串口已连接: {port}@{baudrate}")

    def _disconnect_serial(self) -> None:
        self.serial_manager.disconnect()
        self.status_var.set("未连接")
        self.connect_button.configure(state="normal")
        self.disconnect_button.configure(state="disabled")
        self._set_parameter_controls_enabled(False)
        self._append_log("SYS", "串口已断开。")

    def _set_parameter_controls_enabled(self, enabled: bool) -> None:
        scale_state = "normal" if enabled else "disabled"
        entry_state = "normal" if enabled else "disabled"
        for controls in self._parameter_controls.values():
            controls["scale"].configure(state=scale_state)
            controls["entry"].configure(state=entry_state)

    def _refresh_parameter_preview(self) -> None:
        description = self.parameter_controller.describe_current_values()
        self.parsed_result_var.set(description)

    def _on_scale_press(self, key: str) -> None:
        self._active_drag_key = key

    def _on_scale_change(self, key: str, raw_value: str) -> None:
        controls = self._parameter_controls[key]
        spec: ParameterSpec = controls["spec"]  # type: ignore[assignment]
        numeric = self.parameter_controller.set_numeric_value(key, float(raw_value))
        rendered = format_parameter_value(spec, numeric)
        controls["entry_var"].set(rendered)
        controls["display_var"].set(rendered)
        self._refresh_parameter_preview()

    def _on_scale_release(self, key: str) -> None:
        controls = self._parameter_controls[key]
        spec: ParameterSpec = controls["spec"]  # type: ignore[assignment]
        value_var: tk.DoubleVar = controls["value_var"]  # type: ignore[assignment]
        normalized = self.parameter_controller.set_numeric_value(key, value_var.get())
        value_var.set(normalized)
        rendered = format_parameter_value(spec, normalized)
        controls["entry_var"].set(rendered)
        controls["display_var"].set(rendered)
        self._active_drag_key = None
        self._handle_parameter_commit()

    def _commit_entry_value(self, key: str) -> None:
        controls = self._parameter_controls[key]
        spec: ParameterSpec = controls["spec"]  # type: ignore[assignment]
        entry_var: tk.StringVar = controls["entry_var"]  # type: ignore[assignment]
        value_var: tk.DoubleVar = controls["value_var"]  # type: ignore[assignment]

        try:
            normalized = self.parameter_controller.set_text_value(key, entry_var.get())
        except ValueError:
            rendered = format_parameter_value(spec, value_var.get())
            entry_var.set(rendered)
            controls["display_var"].set(rendered)
            self._append_log("SYS", f"{spec.key} 输入无效，已恢复当前值。")
            return

        value_var.set(normalized)
        rendered = format_parameter_value(spec, normalized)
        entry_var.set(rendered)
        controls["display_var"].set(rendered)
        self._handle_parameter_commit()

    def _handle_parameter_commit(self) -> None:
        self._refresh_parameter_preview()
        self._append_log("PARAM", self.parameter_controller.describe_current_values())
        self._send_controller_state()

    def _send_controller_state(self) -> None:
        if not self.serial_manager.is_connected:
            return

        try:
            message = self.parameter_controller.send_current_state()
        except Exception as exc:
            self._append_log("SYS", f"发送失败: {exc}")
            return

        self._append_log("TX", message.rstrip("\n"))

    def _send_serial_message(self, message: str) -> None:
        self.serial_manager.send_command(message)

    def _queue_message(self, message: str) -> None:
        self._ui_queue.put(("RX", message))

    def _queue_status(self, message: str) -> None:
        self._ui_queue.put(("SYS", message))

    def _process_ui_queue(self) -> None:
        while True:
            try:
                tag, message = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            self._append_log(tag, message)
        self.after(100, self._process_ui_queue)

    def _append_log(self, tag: str, message: str) -> None:
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"[{tag}] {message}\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _on_close(self) -> None:
        self.serial_manager.disconnect()
        self.destroy()


def main(preview_mode: bool = False) -> None:
    app = TuneApp(preview_mode=preview_mode)
    app.mainloop()


if __name__ == "__main__":
    main()
