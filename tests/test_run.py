"""启动入口的回归测试。"""

from unittest.mock import patch

import run


def test_print_qr_does_not_abort_on_unsupported_terminal_encoding():
    error = UnicodeEncodeError("gbk", "▀", 0, 1, "illegal multibyte sequence")

    with (
        patch("qrcode.QRCode.print_ascii", side_effect=error),
        patch("builtins.print") as mocked_print,
    ):
        run._print_qr("http://127.0.0.1:8000")

    mocked_print.assert_called_once_with(
        "（当前终端不支持二维码字符，请直接打开上方地址）"
    )
