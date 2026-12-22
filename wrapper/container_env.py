"""Parse literal ENV profiles; never source shell code."""
import base64
import json
import re
import sys
from pathlib import Path

def merge(path, encoded):
    values = {}
    def put(key, value):
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) or key == "CUDA_VISIBLE_DEVICES" or key.startswith(("LSB_", "LSF_", "SINGULARITY", "APPTAINER")):
            raise ValueError("Invalid or reserved environment name")
        if not isinstance(value, str) or any(c in value for c in ("\x00", "\r", "\n")):
            raise ValueError("Invalid environment value")
        values[key] = value
    if path != "-":
        for line in Path(path).read_text().splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            key, sep, value = line.partition("=")
            if not sep:
                raise ValueError("Expected NAME=value")
            put(key, value)
    if encoded != "-":
        for item in json.loads(base64.b64decode(encoded, validate=True)):
            put(item["name"], item["value"])
    return values

if __name__ == "__main__":
    for key, value in merge(*sys.argv[1:]).items():
        sys.stdout.buffer.write((key + "=" + value + "\x00").encode())
