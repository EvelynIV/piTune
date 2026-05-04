from __future__ import annotations

import unittest

from pitune.test01 import PARAMETER_INDEX, ParameterController, build_param_message, compute_xor8
from pitune.test01 import describe_parameter_values, format_parameter_value, main, parse_parameter_input


class ParameterProtocolTests(unittest.TestCase):
    def test_compute_xor8(self) -> None:
        payload = "$PARAM,KP=1.2,KI=0.3,KD=0.05,SPEED=100"
        self.assertEqual(compute_xor8(payload), "10")

    def test_format_parameter_value(self) -> None:
        self.assertEqual(format_parameter_value(PARAMETER_INDEX["KP"], 1.20), "1.2")
        self.assertEqual(format_parameter_value(PARAMETER_INDEX["KD"], 0.05), "0.05")
        self.assertEqual(format_parameter_value(PARAMETER_INDEX["SPEED"], 100), "100")

    def test_parse_parameter_input_clamps_and_preserves_integer_fields(self) -> None:
        self.assertEqual(parse_parameter_input(PARAMETER_INDEX["KP"], "12.9"), 10.0)
        self.assertEqual(parse_parameter_input(PARAMETER_INDEX["SPEED"], "100.6"), 101)

    def test_build_param_message(self) -> None:
        message = build_param_message(
            {
                "KP": 1.2,
                "KI": 0.3,
                "KD": 0.05,
                "SPEED": 100,
            }
        )
        self.assertEqual(message, "$PARAM,KP=1.2,KI=0.3,KD=0.05,SPEED=100,CHK=10\n")

    def test_describe_parameter_values(self) -> None:
        description = describe_parameter_values(
            {
                "KP": 1.2,
                "KI": 0.3,
                "KD": 0.05,
                "SPEED": 100,
            }
        )
        self.assertEqual(description, "KP=1.2 | KI=0.3 | KD=0.05 | SPEED=100")


class ParameterControllerTests(unittest.TestCase):
    def test_controller_collects_and_sends_current_state(self) -> None:
        sent_messages: list[str] = []
        controller = ParameterController(send_callback=sent_messages.append)

        controller.set_numeric_value("KP", 2.56)
        controller.set_text_value("KI", "1.5")
        controller.set_text_value("KD", "0.88")
        controller.set_text_value("SPEED", "250")

        message = controller.send_current_state()

        self.assertEqual(
            controller.collect_values(),
            {"KP": 2.56, "KI": 1.5, "KD": 0.88, "SPEED": 250},
        )
        self.assertEqual(sent_messages, [message])
        self.assertEqual(message, "$PARAM,KP=2.56,KI=1.5,KD=0.88,SPEED=250,CHK=26\n")

    def test_invalid_text_input_raises_value_error(self) -> None:
        controller = ParameterController()

        with self.assertRaises(ValueError):
            controller.set_text_value("KP", "abc")


if __name__ == "__main__":
    main(preview_mode=True)
