"""Read-only mixed-instrument quote check. Does not print prices or credentials."""
from breezex import BreezeX, BreezeXError


def main():
    client = BreezeX()
    names = ["ICICIBANK", "ICIBAN", "NIFTY", "NIFTY 50",
             client.get_future_script("NIFTY"), "ICICIBANK"]
    data = client.get_ltp_data(names=names)
    if (list(data) != list(dict.fromkeys(names)) or data["NIFTY"] != data["NIFTY 50"]
            or data["ICICIBANK"] != data["ICIBAN"] or not all(v > 0 for v in data.values())):
        raise SystemExit("Unexpected LTP results.")
    print("PASS mixed LTP and aliases", len(data), "keys")
    report = client.get_ltp_report(["BANKNIFTY", "NIFTY BANK", " "])
    if (report["BANKNIFTY"]["status"] != "ok" or report["BANKNIFTY"] != report["NIFTY BANK"]
            or report[" "]["status"] != "invalid_symbol" or report[" "]["ltp"] is not None):
        raise SystemExit("Unexpected report results.")
    print("PASS alias report and isolated invalid input")


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as exc:
        raise SystemExit(exc.status) from None
