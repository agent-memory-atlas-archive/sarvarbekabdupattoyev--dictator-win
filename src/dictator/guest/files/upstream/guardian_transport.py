import http.client
import socket

VSOCK_HOST = 2
VSOCK_PORT = 8080


class Privileged(http.client.HTTPConnection):
    def __init__(self, timeout):
        super().__init__("dictator", timeout=timeout)

    def connect(self):
        sock = socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM)
        for port in range(1023, 511, -1):
            try:
                sock.bind((socket.VMADDR_CID_ANY, port))
                break
            except OSError:
                continue
        else:
            sock.close()
            raise OSError("no reserved vsock port is free")
        sock.settimeout(self.timeout)
        sock.connect((VSOCK_HOST, VSOCK_PORT))
        self.sock = sock


def privileged(method, path, body=None, timeout=40):
    connection = Privileged(timeout)
    try:
        headers = {"Content-Type": "application/json"} if body is not None else {}
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()
