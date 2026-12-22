"""One versioned JSON header and an optional byte payload per TCP request/reply."""
import json
import socket
import struct

MAX_BYTES = 8 * 1024 * 1024
FILES = ('results.csv', 'input_factors.csv')


def send(sock, header, payload=b''):
    """Frame UTF-8 metadata and optional file bytes."""
    data = json.dumps(dict(header, version=1, size=len(payload)), allow_nan=False).encode()
    if len(data) > 16384 or len(payload) > MAX_BYTES:
        raise ValueError('Message too large')
    sock.sendall(struct.pack('!I', len(data)) + data + payload)


def receive(sock):
    """Read exactly one frame, rejecting truncated and oversized transfers."""
    with sock.makefile('rb') as stream:
        def read(size):
            data = stream.read(size)
            if len(data) != size:
                raise ValueError('Incomplete TCP frame')
            return data

        length, = struct.unpack('!I', read(4))
        if not 0 < length <= 16384:
            raise ValueError('Invalid header length')
        header = json.loads(read(length).decode())
        if not isinstance(header, dict) or header.get('version') != 1:
            raise ValueError('Invalid protocol version')
        size = header['size']
        if type(size) is not int or not 0 <= size <= MAX_BYTES:
            raise ValueError('Invalid payload size')
        return header, read(size)


def request(address, command, payload=b'', **fields):
    """Make one bounded request from a client worker thread."""
    with socket.create_connection(address, timeout=10) as sock:
        sock.settimeout(35)
        send(sock, dict(command=command, **fields), payload)
        header, data = receive(sock)
        if not header.get('ok'):
            raise ValueError(header.get('error', 'Request failed'))
        return header, data
