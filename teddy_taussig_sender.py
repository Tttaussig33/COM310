import os
import socket
import struct
import sys
import time
from typing import List, Optional


DATA_HEADER_STRUCT = struct.Struct("!IH")  # seq(uint32), payload_len(uint16)
ACK_STRUCT = struct.Struct("!I")  # ack(uint32)

MAX_PAYLOAD_BYTES = 1000
RETRANSMIT_TIMEOUT_SECONDS = 0.25


def build_packets(file_bytes: bytes) -> List[bytes]:
    chunks = [
        file_bytes[i : i + MAX_PAYLOAD_BYTES]
        for i in range(0, len(file_bytes), MAX_PAYLOAD_BYTES)
    ]

    packets: List[bytes] = []
    for seq, chunk in enumerate(chunks):
        header = DATA_HEADER_STRUCT.pack(seq, len(chunk))
        packets.append(header + chunk)

    fin_seq = len(chunks)
    packets.append(DATA_HEADER_STRUCT.pack(fin_seq, 0))
    return packets


def sendto_counting(
    sock: socket.socket,
    packet: bytes,
    addr,
    sent_counts: List[int],
    seq: int,
) -> int:
    sent_counts[seq] += 1
    sock.sendto(packet, addr)
    return 1 if sent_counts[seq] > 1 else 0


def main() -> None:
    if len(sys.argv) != 5:
        print(
            "Usage: python3 teddy_taussig_sender.py <receiver_host> <receiver_port> <input_filename> <window_size>"
        )
        sys.exit(1)

    receiver_host = sys.argv[1]
    try:
        receiver_port = int(sys.argv[2])
        if not (1 <= receiver_port <= 65535):
            raise ValueError
    except ValueError:
        print("Receiver port must be an integer between 1 and 65535.")
        sys.exit(1)

    input_filename = sys.argv[3]
    try:
        window_size = int(sys.argv[4])
        if window_size <= 0:
            raise ValueError
    except ValueError:
        print("Window size must be a positive integer.")
        sys.exit(1)

    with open(input_filename, "rb") as f:
        file_bytes = f.read()

    file_size = len(file_bytes)
    packets = build_packets(file_bytes)
    last_seq = len(packets) - 1  # includes FIN at last_seq

    retransmissions = 0
    sent_counts = [0] * len(packets)

    base = 0
    next_seq = 0
    timer_start: Optional[float] = None

    receiver_addr = (receiver_host, receiver_port)

    start_time = time.monotonic()

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(0.05)

        while base <= last_seq:
            while next_seq <= last_seq and next_seq < base + window_size:
                retransmissions += sendto_counting(
                    sock, packets[next_seq], receiver_addr, sent_counts, next_seq
                )
                if base == next_seq:
                    timer_start = time.monotonic()
                next_seq += 1

            now = time.monotonic()
            if timer_start is not None and (now - timer_start) >= RETRANSMIT_TIMEOUT_SECONDS:
                for seq in range(base, next_seq):
                    retransmissions += sendto_counting(
                        sock, packets[seq], receiver_addr, sent_counts, seq
                    )
                timer_start = time.monotonic()
                continue

            try:
                data, _addr = sock.recvfrom(4096)
            except socket.timeout:
                continue

            if len(data) != ACK_STRUCT.size:
                continue

            (ack_num,) = ACK_STRUCT.unpack(data)
            if ack_num <= base:
                continue

            if ack_num > last_seq + 1:
                continue

            base = ack_num
            if base == next_seq:
                timer_start = None
            else:
                timer_start = time.monotonic()

    end_time = time.monotonic()
    elapsed = max(1e-9, end_time - start_time)
    throughput = file_size / elapsed

    print(f"retransmissions: {retransmissions}")
    print(f"time_seconds: {elapsed:.6f}")
    print(f"throughput_bytes_per_second: {throughput:.2f}")


if __name__ == "__main__":
    main()

