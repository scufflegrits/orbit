"""Loopback-only SSH endpoint for the Orbit Windows fixture. No shell or commands."""
import socket
import sys
from pathlib import Path
from threading import Event

import paramiko


class FixtureServer(paramiko.ServerInterface):
    def __init__(self, key):
        self.key = key
        self.authenticated = False
        self.shell_requested = Event()

    def get_allowed_auths(self, username):
        return "publickey"

    def check_auth_publickey(self, username, key):
        if username == "orbitfixture" and key == self.key:
            self.authenticated = True
            return paramiko.AUTH_SUCCESSFUL
        return paramiko.AUTH_FAILED

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED if kind == "session" else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_channel_pty_request(self, *args):
        return True

    def check_channel_shell_request(self, channel):
        self.shell_requested.set()
        return True


def main(directory):
    host_key = paramiko.RSAKey.generate(2048)
    user_key = paramiko.RSAKey.generate(2048)
    user_key.write_private_key_file(str(directory / "test-identity"))
    (directory / "test-host-key").write_text(host_key.get_base64())
    with socket.create_server(("127.0.0.1", 0)) as listener:
        (directory / "live-port").write_text(str(listener.getsockname()[1]))
        connection, _ = listener.accept()
        transport = paramiko.Transport(connection)
        try:
            transport.add_server_key(host_key)
            server = FixtureServer(user_key)
            transport.start_server(server=server)
            channel = transport.accept(15)
            if not server.authenticated or channel is None or not server.shell_requested.wait(10):
                raise RuntimeError("No authenticated Terminal session")
            channel.sendall(b"Orbit SSH test fixture authenticated.\r\n")
            channel.send_exit_status(0)
            channel.close()
            print("PASS SSH19 authenticated exactly one loopback OpenSSH session", flush=True)
        finally:
            transport.close()


if __name__ == "__main__":
    main(Path(sys.argv[1]))
