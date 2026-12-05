#!/usr/bin/python3 -I
# A-3 check: can a "raw" pulse protocol client open a recording stream.
# AUTH -> (opt. SET_CLIENT_NAME) -> CREATE_RECORD_STREAM. Protocol v12: no shm, no formats.
# Exit: 0 - recording denied (ERROR), 1 - recording allowed (REPLY), 2 - test failure.
# Usage: pulse-raw-record.py <socket> [--named]
import socket
import struct
import sys

AUTH, SET_CLIENT_NAME, CREATE_RECORD_STREAM = 8, 9, 5
ERROR, REPLY = 0, 2


def L(v):
    return b"L" + struct.pack(">I", v)


def t(s):
    return b"t" + s.encode() + b"\0"


def packet(cmd, tag, body):
    payload = L(cmd) + L(tag) + body
    return struct.pack(">IIIII", len(payload), 0xFFFFFFFF, 0, 0, 0) + payload


def recv_reply(sock):
    hdr = b""
    while len(hdr) < 20:
        chunk = sock.recv(20 - len(hdr))
        if not chunk:
            raise EOFError("server closed the connection")
        hdr += chunk
    length, channel = struct.unpack(">II", hdr[:8])
    body = b""
    while len(body) < length:
        chunk = sock.recv(length - len(body))
        if not chunk:
            raise EOFError("connection dropped")
        body += chunk
    if channel != 0xFFFFFFFF or body[0:1] != b"L":
        raise ValueError("not a control packet")
    cmd = struct.unpack(">I", body[1:5])[0]
    err = struct.unpack(">I", body[11:15])[0] if cmd == ERROR and len(body) >= 15 else None
    return cmd, err


def main():
    path, named = sys.argv[1], "--named" in sys.argv
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(5)
    s.connect(path)
    s.sendall(packet(AUTH, 1, L(12) + b"x" + struct.pack(">I", 256) + bytes(256)))
    cmd, err = recv_reply(s)
    if cmd != REPLY:
        print(f"AUTH rejected (err={err})")
        return 2
    tag = 2
    if named:
        s.sendall(packet(SET_CLIENT_NAME, tag, t("raw-test")))
        recv_reply(s)
        tag += 1
    body = (t("rec")                                          # v<13: stream name first
            + b"a" + bytes([3, 1]) + struct.pack(">I", 48000) # s16le, 1 channel, 48 kHz
            + b"m" + bytes([1, 0])                            # mono
            + L(0xFFFFFFFF) + b"N"                            # default source
            + L(0xFFFFFFFF) + b"0" + L(0xFFFFFFFF)            # maxlength, corked=0, fragsize
            + b"0" * 7)                                       # v12: 7 flags
    s.sendall(packet(CREATE_RECORD_STREAM, tag, body))
    cmd, err = recv_reply(s)
    if cmd == ERROR:
        print(f"recording denied (err={err})")
        return 0
    print("RECORDING ALLOWED")
    return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        print(f"test failure: {type(e).__name__}: {e}")
        sys.exit(2)
