from socket import *
import sys
import threading


def handle_client_connection(client_socket, connected_clients, clients_lock):
    message_buffer = ""
    while True:
        received_data = client_socket.recv(1024)
        if not received_data:
            break
        message_buffer += received_data.decode()
        while "\n" in message_buffer:
            incoming_line, message_buffer = message_buffer.split("\n", 1)
            chat_message = incoming_line.rstrip("\r")
            if chat_message == "":
                continue
            with clients_lock:
                for other_client_socket in connected_clients:
                    if other_client_socket is not client_socket:
                        other_client_socket.sendall((chat_message + "\n").encode())
    with clients_lock:
        if client_socket in connected_clients:
            connected_clients.remove(client_socket)
    client_socket.close()


# command-line arguments
if len(sys.argv) != 2:
    print("usage: python3 teddy_taussig_pa2_server.py <port>")
    sys.exit(1)

port = int(sys.argv[1])
serverSocket = socket(AF_INET, SOCK_STREAM)
serverSocket.bind(("", port))
serverSocket.listen()

# connected client tracking
connected_clients = []
clients_lock = threading.Lock()

# accept incoming clients forever
while True:
    client_socket, client_address = serverSocket.accept()
    with clients_lock:
        connected_clients.append(client_socket)
    threading.Thread(
        target=handle_client_connection,
        args=(client_socket, connected_clients, clients_lock),
        daemon=True,
    ).start()
