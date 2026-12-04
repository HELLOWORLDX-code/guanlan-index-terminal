"""Read-only CSI300 formal-release inventory; no provider or credentials."""
import json
from daily_valuation.cli import read_connection
from daily_valuation.service import DEFAULT_DB
from daily_valuation.readiness import inspect


def run():
    connection = read_connection(DEFAULT_DB)
    try:
        connection.execute("BEGIN")
        return inspect(connection, "000300.CSI")
    finally:
        connection.close()


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=True))
