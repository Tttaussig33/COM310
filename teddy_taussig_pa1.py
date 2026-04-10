# 700 Payload size Part A
file_size = 5 * 2**20   # 5,242,880 bytes
file_size_bits = file_size * 8

link1_transmission_rate = 10   # Mbps
link2_transmission_rate = 5    # Mbps
link3_transmission_rate = 20   # Mbps

link1_propagation = 10    # ms
link2_propagation = 20    # ms
link3_propagation = 5     # ms

payload_bytes = 700
header_bytes = 100

packet_size_bits = (payload_bytes + header_bytes) * 8

num_packets = (file_size + payload_bytes - 1) // payload_bytes

link1_transmission_delay = packet_size_bits / (link1_transmission_rate * 1e6)
link2_transmission_delay = packet_size_bits / (link2_transmission_rate * 1e6)
link3_transmission_delay = packet_size_bits / (link3_transmission_rate * 1e6)

link1_propagation_delay = link1_propagation / 1000  # seconds
link2_propagation_delay = link2_propagation / 1000
link3_propagation_delay = link3_propagation / 1000

print(f"payload_bytes: {payload_bytes}")
print(f"num_packets: {num_packets}")
print(f"packet_size_bits: {packet_size_bits}")

# 700 Payload size Part B
link1_delay = link1_transmission_delay + link1_propagation_delay
link2_delay = link2_transmission_delay + link2_propagation_delay
link3_delay = link3_transmission_delay + link3_propagation_delay

first_packet_arrival_s = link1_delay + link2_delay + link3_delay
print(f"first_packet_arrival_s: {first_packet_arrival_s}")

# 700 payload size Part C
bottleneck_mbps = min(link1_transmission_rate, link2_transmission_rate, link3_transmission_rate)
bottleneck_transmission_delay_s = packet_size_bits / (bottleneck_mbps * 1e6)

file_arrival_s = first_packet_arrival_s + (num_packets - 1) * bottleneck_transmission_delay_s
print(f"file_arrival_s: {file_arrival_s:.4f}")

# 700 payload Part D
throughput_mbps = (file_size_bits / file_arrival_s) / 1e6
print(f"throughput_mbps: {throughput_mbps:.4f}")

print(f"bottleneck_transmission_delay_s: {bottleneck_transmission_delay_s}")

utilization1 = round(throughput_mbps / link1_transmission_rate, 4)
utilization2 = round(throughput_mbps / link2_transmission_rate, 4)
utilization3 = round(throughput_mbps / link3_transmission_rate, 4)

link_utilizations = [utilization1, utilization2, utilization3]
print(f"link_utilizations: {link_utilizations}\n")



# 1400 Payload size Part A
file_size = 5 * 2**20   # 5,242,880 bytes
file_size_bits = file_size * 8

link1_transmission_rate = 10   # Mbps
link2_transmission_rate = 5   # Mbps
link3_transmission_rate = 20    # Mbps

link1_propagation = 10    #ms
link2_propagation = 20    #ms
link3_propagation = 5     #ms

payload_bytes = 1400
header_bytes = 100

packet_size_bits = (payload_bytes + header_bytes) * 8    # 12000 bits for 1500 total packet size 1400 + 100 bytes

num_packets = (file_size + payload_bytes - 1) // payload_bytes

link1_transmission_delay = packet_size_bits / (link1_transmission_rate * 1e6)
link2_transmission_delay = packet_size_bits / (link2_transmission_rate * 1e6)
link3_transmission_delay = packet_size_bits / (link3_transmission_rate * 1e6)

link1_propagation_delay = link1_propagation / 1000  #seconds
link2_propagation_delay = link2_propagation / 1000
link3_propagation_delay = link3_propagation / 1000

print(f"payload_bytes: {payload_bytes}")
print(f"num_packets: {num_packets}")
print(f"packet_size_bits: {packet_size_bits}")

# 1400 Payload size Part B
link1_delay = link1_transmission_delay + link1_propagation_delay
link2_delay = link2_transmission_delay + link2_propagation_delay
link3_delay = link3_transmission_delay + link3_propagation_delay

first_packet_arrival_s = link1_delay + link2_delay + link3_delay
print(f"first_packet_arrival_s: {first_packet_arrival_s}")

# 1400 payload size Part C
bottleneck_mbps = min(link1_transmission_rate, link2_transmission_rate, link3_transmission_rate)
bottleneck_transmission_delay_s = packet_size_bits / (bottleneck_mbps * 1e6)

file_arrival_s = first_packet_arrival_s + (num_packets - 1) * bottleneck_transmission_delay_s
print(f"file_arrival_s: {file_arrival_s:.4f}")

# 1400 payload Part D
throughput_mbps = (file_size_bits / file_arrival_s) / 1e6
print(f"throughput_mbps: {throughput_mbps:.4}")

print(f"bottleneck_transmission_delay_s: {bottleneck_transmission_delay_s}")

utilization1 = round(throughput_mbps / link1_transmission_rate, 4)
utilization2 = round(throughput_mbps / link2_transmission_rate, 4)
utilization3 = round(throughput_mbps / link3_transmission_rate, 4)

link_utilizations = [utilization1, utilization2, utilization3]
print(f"link_utilizations: {link_utilizations}\n")



# 2800 Payload size Part A
file_size = 5 * 2**20   # 5,242,880 bytes
file_size_bits = file_size * 8

link1_transmission_rate = 10   # Mbps
link2_transmission_rate = 5    # Mbps
link3_transmission_rate = 20   # Mbps

link1_propagation = 10    # ms
link2_propagation = 20    # ms
link3_propagation = 5     # ms

payload_bytes = 2800
header_bytes = 100

packet_size_bits = (payload_bytes + header_bytes) * 8

num_packets = (file_size + payload_bytes - 1) // payload_bytes

link1_transmission_delay = packet_size_bits / (link1_transmission_rate * 1e6)
link2_transmission_delay = packet_size_bits / (link2_transmission_rate * 1e6)
link3_transmission_delay = packet_size_bits / (link3_transmission_rate * 1e6)

link1_propagation_delay = link1_propagation / 1000  # seconds
link2_propagation_delay = link2_propagation / 1000
link3_propagation_delay = link3_propagation / 1000

print(f"payload_bytes: {payload_bytes}")
print(f"num_packets: {num_packets}")
print(f"packet_size_bits: {packet_size_bits}")

# 2800 Payload size Part B
link1_delay = link1_transmission_delay + link1_propagation_delay
link2_delay = link2_transmission_delay + link2_propagation_delay
link3_delay = link3_transmission_delay + link3_propagation_delay

first_packet_arrival_s = link1_delay + link2_delay + link3_delay
print(f"first_packet_arrival_s: {first_packet_arrival_s:.4f}")

# 2800 payload size Part C
bottleneck_mbps = min(link1_transmission_rate, link2_transmission_rate, link3_transmission_rate)
bottleneck_transmission_delay_s = packet_size_bits / (bottleneck_mbps * 1e6)

file_arrival_s = first_packet_arrival_s + (num_packets - 1) * bottleneck_transmission_delay_s
print(f"file_arrival_s: {file_arrival_s:.4f}")

# 2800 payload Part D
throughput_mbps = (file_size_bits / file_arrival_s) / 1e6
print(f"throughput_mbps: {throughput_mbps:.4f}")

print(f"bottleneck_transmission_delay_s: {bottleneck_transmission_delay_s}")

utilization1 = round(throughput_mbps / link1_transmission_rate, 4)
utilization2 = round(throughput_mbps / link2_transmission_rate, 4)
utilization3 = round(throughput_mbps / link3_transmission_rate, 4)

link_utilizations = [utilization1, utilization2, utilization3]
print(f"link_utilizations: {link_utilizations}")

