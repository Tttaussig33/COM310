import subprocess

target = "136.244.224.30"

result = subprocess.run(
    ["nmap", target],
    capture_output=True,
    text=True
)

print(result.stdout)
print(result.stderr)

 