"""启动入口。

用法：python run.py

默认只绑本机（127.0.0.1）。把 .env 里 LAN=true 之后启动：
  1. 绑 0.0.0.0，局域网里的手机/平板能直连
  2. 打印本机局域网地址，并在终端里画出二维码，手机扫码即达
"""

import socket
import sys

import uvicorn

import config


def _lan_ips():
    """找出本机局域网地址（排除回环 127.*）。"""
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        if not ip.startswith("127."):
            ips.add(ip)
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127."):
                ips.add(ip)
    except OSError:
        pass
    return sorted(ips)


def _print_qr(text):
    try:
        import qrcode
        qr = qrcode.QRCode(border=1)
        qr.add_data(text)
        qr.make(fit=True)
        qr.print_ascii(invert=True)
    except ImportError:
        print("（未安装 qrcode，跳过二维码：pip install qrcode）")
    except UnicodeEncodeError:
        print("（当前终端不支持二维码字符，请直接打开上方地址）")


def main():
    port = 8000
    if config.LAN:
        urls = [f"http://{ip}:{port}" for ip in _lan_ips()]
        print("局域网模式已开启，手机连同一 Wi-Fi 后打开下面任一地址：")
        if not urls:
            print("  （没找到局域网 IP，请检查网络连接）")
            return
        for url in urls:
            print("  ", url)
        print("扫码直达：")
        _print_qr(urls[0])
        uvicorn.run("main:app", host="0.0.0.0", port=port)
    else:
        print(f"本机模式：http://127.0.0.1:{port}")
        print("想用手机访问？把 .env 里加一行 LAN=true 再启动。")
        uvicorn.run("main:app", host="127.0.0.1", port=port)


if __name__ == "__main__":
    main()
