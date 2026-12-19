"""Create local untracked credentials for Docker Compose."""
from pathlib import Path
from secrets import token_hex

example = Path(".env.example").read_text()
values = {"DATADNA_DB_PASSWORD": token_hex(24), "DATADNA_GRAFANA_PASSWORD": token_hex(24)}
try:
    with Path(".env").open("x") as config:
        for line in example.splitlines():
            key, _, default = line.partition("=")
            config.write(f"{key}={values.get(key, default)}\n")
    Path(".env").chmod(0o600)
    print("Created .env with new local credentials.")
except FileExistsError:
    print("Using the existing .env file.")
