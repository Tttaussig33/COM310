import random
import socket
import struct
import sys
from typing import Dict, Optional, Tuple


DATA_HEADER_STRUCT = struct.Struct("!IH")  # seq(uint32), payload_len(uint16)
ACK_STRUCT = struct.Struct("!I")  # ack(uint32)


def parse_data_packet(packet: bytes) -> Optional[Tuple[int, bytes]]:
    if len(packet) < DATA_HEADER_STRUCT.size:
        return None
    seq, payload_len = DATA_HEADER_STRUCT.unpack_from(packet, 0)
    payload = packet[DATA_HEADER_STRUCT.size :]
    if len(payload) != payload_len:
        return None
    return seq, payload


def main() -> None:
    if len(sys.argv) != 4:
        print(
            "Usage: python3 teddy_taussig_receiver.py <listen_port> <output_filename> <loss_probability>"
        )
        sys.exit(1)

    try:
        listen_port = int(sys.argv[1])
        if not (1 <= listen_port <= 65535):
            raise ValueError
    except ValueError:
        print("Listen port must be an integer between 1 and 65535.")
        sys.exit(1)

    output_filename = sys.argv[2]

    try:
        loss_probability = float(sys.argv[3])
        if not (0.0 <= loss_probability <= 1.0):
            raise ValueError
    except ValueError:
        print("Loss probability must be a number in [0.0, 1.0].")
        sys.exit(1)

    expected_seq = 0
    buffer: Dict[int, bytes] = {}
    fin_seq: Optional[int] = None
    sender_addr: Optional[Tuple[str, int]] = None

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock, open(
        output_filename, "wb"
    ) as out:
        sock.bind(("", listen_port))

        while True:
            packet, addr = sock.recvfrom(65535)

            parsed = parse_data_packet(packet)
            if parsed is None:
                continue

            seq, payload = parsed

            if random.random() < loss_probability:
                continue

            sender_addr = addr

            if len(payload) == 0:
                fin_seq = seq
                buffer.setdefault(seq, b"")
            else:
                if seq >= expected_seq:
                    buffer.setdefault(seq, payload)

            while expected_seq in buffer:
                if fin_seq is not None and expected_seq == fin_seq:
                    del buffer[expected_seq]
                    expected_seq += 1
                    if sender_addr is not None:
                        sock.sendto(ACK_STRUCT.pack(expected_seq), sender_addr)
                    return

                out.write(buffer[expected_seq])
                del buffer[expected_seq]
                expected_seq += 1

            if sender_addr is not None:
                sock.sendto(ACK_STRUCT.pack(expected_seq), sender_addr)


if __name__ == "__main__":
    main()

