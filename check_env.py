import os

root = r"c:\Users\Admin\Desktop\Python-Codes\Ai-Agents\AuSight-AI"
env_path = os.path.join(root, ".env")

print(f".env exists: {os.path.exists(env_path)}")

if os.path.exists(env_path):
    with open(env_path, "r") as f:
        content = f.read()
    # Print only the keys, not values
    for line in content.splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key = line.split("=")[0].strip()
            print(f"Key: {key}")
else:
    print(".env file not found in project root")