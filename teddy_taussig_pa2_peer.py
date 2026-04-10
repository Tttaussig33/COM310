from socket import *
import sys
import threading


def receive_messages_loop(peer_socket, connected_peers, peers_lock):
    message_buffer = ""
    while True:
        received_data = peer_socket.recv(1024)
        if not received_data:
            break
        message_buffer += received_data.decode()
        while "\n" in message_buffer:
            incoming_line, message_buffer = message_buffer.split("\n", 1)
            chat_message = incoming_line.rstrip("\r")
            if chat_message != "":
                print(chat_message)
    with peers_lock:
        if peer_socket in connected_peers:
            connected_peers.remove(peer_socket)
    peer_socket.close()


def accept_peers_loop(serverSocket, connected_peers, peers_lock):
    while True:
        peer_socket, peer_address = serverSocket.accept()
        with peers_lock:
            connected_peers.append(peer_socket)
        threading.Thread(
            target=receive_messages_loop,
            args=(peer_socket, connected_peers, peers_lock),
            daemon=True,
        ).start()


# command-line arguments
if len(sys.argv) < 3:
    print("usage: python3 teddy_taussig_pa2_peer.py <username> <local_port> [peer_host:peer_port ...]")
    sys.exit(1)

username = sys.argv[1]
local_port = int(sys.argv[2])
peer_args = sys.argv[3:]

serverSocket = socket(AF_INET, SOCK_STREAM)
serverSocket.bind(("", local_port))
serverSocket.listen()

# connected peer tracking
connected_peers = []
peers_lock = threading.Lock()

# accept incoming peers in background
threading.Thread(
    target=accept_peers_loop, args=(serverSocket, connected_peers, peers_lock), daemon=True
).start()

# connect to peers listed at startup
for peer_entry in peer_args:
    peer_host, peer_port = peer_entry.rsplit(":", 1)
    peer_socket = socket(AF_INET, SOCK_STREAM)
    peer_socket.connect((peer_host, int(peer_port)))
    with peers_lock:
        connected_peers.append(peer_socket)
    threading.Thread(
        target=receive_messages_loop,
        args=(peer_socket, connected_peers, peers_lock),
        daemon=True,
    ).start()

# send user input to all connected peers
while True:
    outgoing_text = input()
    if outgoing_text == "":
        continue
    formatted_message = f"[{username}]: {outgoing_text}\n".encode()
    with peers_lock:
        for peer_socket in connected_peers:
            peer_socket.sendall(formatted_message)
