import html
import os
import socket
import sys
import threading


# Server setup
host = '127.0.0.1'
buffer_size = 4096
max_header_bytes = 65536
header_line_break = b'\r\n'

# Static files required by PA3
supported_files = {
    '/index.html': ('index.html', 'text/html; charset=utf-8'),
    '/internet.jpg': ('internet.jpg', 'image/jpeg')
}


def make_response(status_line, content_type, response_body, connection_value='close', include_body=True):
    response_headers = [
        f'HTTP/1.1 {status_line}',
        f'Content-Length: {len(response_body)}',
        f'Content-Type: {content_type}',
        f'Connection: {connection_value}',
        '',
        ''
    ]
    response_head = header_line_break.join(line.encode('utf-8') for line in response_headers)

    if include_body:
        return response_head + response_body
    return response_head


def read_request(connection_socket, carryover_bytes):
    request_data = carryover_bytes

    while b'\r\n\r\n' not in request_data:
        if len(request_data) > max_header_bytes:
            raise ValueError('header too large')

        packet_data = connection_socket.recv(buffer_size)
        if not packet_data:
            return None, b''
        request_data += packet_data

    header_end_index = request_data.find(b'\r\n\r\n')
    header_bytes = request_data[:header_end_index]
    remaining_bytes = request_data[header_end_index + 4:]

    request_text = header_bytes.decode('iso-8859-1', errors='replace')
    request_lines = request_text.split('\r\n')
    request_line_parts = request_lines[0].split()
    if len(request_line_parts) != 3:
        raise ValueError('bad request line')

    method, requested_path, _http_version = request_line_parts

    header_values = {}
    for line in request_lines[1:]:
        if ':' in line:
            key, value = line.split(':', 1)
            header_values[key.strip().lower()] = value.strip()

    content_length = int(header_values.get('content-length', '0') or '0')
    if content_length < 0:
        raise ValueError('bad content-length')

    while len(remaining_bytes) < content_length:
        packet_data = connection_socket.recv(buffer_size)
        if not packet_data:
            raise ValueError('incomplete body')
        remaining_bytes += packet_data

    request_body = remaining_bytes[:content_length]
    new_carryover_bytes = remaining_bytes[content_length:]

    connection_header = header_values.get('connection', '').lower()
    keep_connection_open = connection_header != 'close'

    parsed_request = {
        'method': method,
        'path': requested_path,
        'body': request_body,
        'keep_open': keep_connection_open
    }
    return parsed_request, new_carryover_bytes


def handle_request(parsed_request, base_directory):
    method = parsed_request['method']
    requested_path = parsed_request['path']
    request_body = parsed_request['body']
    keep_connection_open = parsed_request['keep_open']
    connection_value = 'keep-alive' if keep_connection_open else 'close'

    if requested_path == '/':
        requested_path = '/index.html'

    # GET and HEAD for required resources
    if method == 'GET' or method == 'HEAD':
        should_include_body = (method == 'GET')

        if requested_path in supported_files:
            file_name, content_type = supported_files[requested_path]
            file_path = os.path.join(base_directory, file_name)
            try:
                with open(file_path, 'rb') as file_handle:
                    file_bytes = file_handle.read()
                return make_response('200 OK', content_type, file_bytes, connection_value, should_include_body)
            except OSError:
                pass

        not_found_body = b'<html><body><h1>404 Not Found</h1><p>Resource not found.</p></body></html>'
        return make_response(
            '404 Not Found',
            'text/html; charset=utf-8',
            not_found_body,
            connection_value,
            should_include_body
        )

    # POST /echo extra credit endpoint
    if method == 'POST' and requested_path == '/echo':
        posted_text = request_body.decode('utf-8', errors='replace')
        escaped_text = html.escape(posted_text)
        echo_html = f'<html><body><h1>Echo</h1><pre>{escaped_text}</pre></body></html>'
        echo_body = echo_html.encode('utf-8')
        return make_response('200 OK', 'text/html; charset=utf-8', echo_body, connection_value, True)

    not_found_body = b'<html><body><h1>404 Not Found</h1><p>Resource not found.</p></body></html>'
    return make_response('404 Not Found', 'text/html; charset=utf-8', not_found_body, connection_value, True)


def handle_client(connection_socket, client_address, base_directory):
    carryover_bytes = b''

    with connection_socket:
        while True:
            try:
                parsed_request, carryover_bytes = read_request(connection_socket, carryover_bytes)
                if parsed_request is None:
                    break

                response_bytes = handle_request(parsed_request, base_directory)
                connection_socket.sendall(response_bytes)

                if not parsed_request['keep_open']:
                    break
            except Exception:
                bad_request_body = b'<html><body><h1>400 Bad Request</h1></body></html>'
                bad_request_response = make_response(
                    '400 Bad Request',
                    'text/html; charset=utf-8',
                    bad_request_body,
                    'close',
                    True
                )
                connection_socket.sendall(bad_request_response)
                break

    print(f'Closed connection from {client_address}')


def main():
    if len(sys.argv) != 2:
        print('Usage: python3 teddy_taussig_pa3.py <port>')
        sys.exit(1)

    try:
        port = int(sys.argv[1])
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        print('Port must be an integer between 1 and 65535.')
        sys.exit(1)

    base_directory = os.path.dirname(os.path.abspath(__file__))

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server_socket:
        server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server_socket.bind((host, port))
        server_socket.listen()
        print(f'Serving HTTP on http://{host}:{port}/')

        while True:
            connection_socket, client_address = server_socket.accept()
            worker_thread = threading.Thread(
                target=handle_client,
                args=(connection_socket, client_address, base_directory),
                daemon=True
            )
            worker_thread.start()


if __name__ == '__main__':
    main()
