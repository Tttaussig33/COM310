from socket import *
import sys
import threading


def receive_messages_loop(client_socket):
    message_buffer = ""
    while True:
        received_data = client_socket.recv(1024)
        if not received_data:
            break
        message_buffer += received_data.decode()
        while "\n" in message_buffer:
            incoming_line, message_buffer = message_buffer.split("\n", 1)
            chat_message = incoming_line.rstrip("\r")
            if chat_message != "":
                print(chat_message)


# command-line arguments
if len(sys.argv) != 4:
    print("usage: python3 teddy_taussig_pa2_client.py <host> <port> <username>")
    sys.exit(1)

serverName = sys.argv[1]
serverPort = int(sys.argv[2])
username = sys.argv[3]

clientSocket = socket(AF_INET, SOCK_STREAM)
clientSocket.connect((serverName, serverPort))

# receive messages in the background while user types
receive_thread = threading.Thread(
    target=receive_messages_loop, args=(clientSocket,), daemon=True
)
receive_thread.start()

# send user input continuously
while True:
    outgoing_text = input()
    if outgoing_text == "":
        continue
    formatted_message = f"[{username}]: {outgoing_text}\n"
    clientSocket.send(formatted_message.encode())
