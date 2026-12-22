"""A loopback-only byte stream into an internal Docker network, with exactly two fixed destinations."""

import re
import socket
import socketserver
import subprocess
import threading
from contextlib import suppress

# Docker Desktop may omit all host bindings for an internal network. Do not attach another network.
# Run one small, non-root exec per TCP connection in the project's disposable link container.
# Nothing in this program parses or terminates TLS. No caller-supplied address or port is accepted.
_FORWARD = """
import os,socket,sys,threading
from contextlib import suppress
s=socket.create_connection({'api':('api',8443),'database':('database',5432)}[sys.argv[1]],timeout=4)
s.settimeout(None)
def feed():
    with suppress(OSError):
        while b:=os.read(0,65536):
            s.sendall(b)
        s.shutdown(socket.SHUT_WR)
threading.Thread(target=feed,daemon=True).start()
with suppress(OSError):
    while b:=s.recv(65536):
        sys.stdout.buffer.write(b)
s.close()
"""


class _Connection(socketserver.BaseRequestHandler):
    def handle(self):
        owner = self.server
        if not owner.slots.acquire(blocking=False):
            return
        try:
            with subprocess.Popen(
                ["docker", "exec", "-i", owner.container, "python", "-ISu", "-c", _FORWARD, owner.destination],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            ) as proc:
                source = self.request

                def send():
                    with suppress(OSError, ValueError):
                        while data := source.recv(65536):
                            proc.stdin.write(data)
                            proc.stdin.flush()
                    with suppress(OSError, ValueError):
                        proc.stdin.close()

                writer = threading.Thread(target=send, daemon=True)
                with owner.lock:
                    owner.peers.add((source, proc))
                try:
                    writer.start()
                    with suppress(OSError, ValueError):
                        while data := proc.stdout.read1(65536):
                            source.sendall(data)
                finally:
                    with suppress(OSError):
                        source.shutdown(socket.SHUT_RDWR)
                    writer.join(2)
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        proc.terminate()
                    with owner.lock:
                        owner.peers.discard((source, proc))
        finally:
            owner.slots.release()


class Loopback(socketserver.ThreadingTCPServer):
    request_queue_size = 16
    daemon_threads = True

    def __init__(self, container, destination):
        if not re.fullmatch("[a-f0-9]{64}", container) or destination not in {"api", "database"}:
            raise ValueError("unexpected local destination")
        self.container = container
        self.destination = destination
        self.peers = set()
        self.lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(16)
        super().__init__(("127.0.0.1", 0), _Connection)
        self.thread = threading.Thread(target=self.serve_forever, args=(0.1,), daemon=True)
        self.thread.start()

    def close(self):
        self.shutdown()
        self.server_close()
        self.thread.join(3)
        with self.lock:
            for sock, proc in self.peers:
                with suppress(OSError):
                    sock.shutdown(socket.SHUT_RDWR)
                if proc.poll() is None:
                    proc.terminate()
