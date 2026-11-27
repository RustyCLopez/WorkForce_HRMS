"""Regression checks for phone-ready startup without opening a server."""
import io
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

from run import server_options


class PhoneStartupTests(unittest.TestCase):
    @patch("scripts.phone_network.detect_lan_ip", return_value="192.168.1.20")
    def test_normal_startup_binds_lan_and_uses_reachable_qr_address(self, detect):
        options = server_options([])
        self.assertEqual(options.host, "0.0.0.0")
        self.assertEqual(options.qr_base_url, "http://192.168.1.20:5000")
        detect.assert_called_once_with()

    @patch("scripts.phone_network.detect_lan_ip")
    def test_specific_interface_and_custom_port_are_consistent(self, detect):
        options = server_options(["--lan", "--lan-ip", "192.168.1.30", "--port", "5001"])
        self.assertEqual(options.host, "0.0.0.0")
        self.assertEqual(options.qr_base_url, "http://192.168.1.30:5001")
        bound = server_options(["--host", "192.168.1.30"])
        self.assertEqual(bound.host, "192.168.1.30")
        self.assertEqual(bound.qr_base_url, "http://192.168.1.30:5000")
        detect.assert_not_called()

    @patch("scripts.phone_network.detect_lan_ip")
    def test_computer_only_mode_is_explicit_and_does_not_detect_wifi(self, detect):
        options = server_options(["--local-only", "--port", "5001"])
        self.assertEqual(options.host, "127.0.0.1")
        self.assertEqual(options.qr_base_url, "")
        detect.assert_not_called()

    def test_invalid_network_options_do_not_advertise_an_unbound_address(self):
        for args in [["--lan", "--local-only"], ["--local-only", "--lan-ip", "192.168.1.20"],
                     ["--local-only", "--host", "0.0.0.0"], ["--host", "127.0.0.1"],
                     ["--lan-ip", "127.0.0.1"], ["--lan-ip", "0.0.0.0"], ["--port", "65536"],
                     ["--host", "192.168.1.20", "--lan-ip", "192.168.1.30"]]:
            with self.subTest(args=args), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                server_options(args)
            self.assertEqual(error.exception.code, 2)

    @patch("scripts.phone_network.detect_lan_ip", side_effect=RuntimeError("No Wi-Fi address found."))
    def test_missing_network_shows_computer_only_option(self, detect):
        output = io.StringIO()
        with redirect_stderr(output), self.assertRaises(SystemExit):
            server_options([])
        self.assertIn("--local-only", output.getvalue())
