"""Check ATM, ITM and OTM pairs using one spot snapshot per underlying."""
from time import sleep

from breezex import BreezeX, BreezeXError


def main():
    client = BreezeX()
    for name in ("NIFTY", "BANKNIFTY", "RELIANCE"):
        if name != "NIFTY":
            sleep(2)
        quote = client.get_advanced_quote(name)
        spot = quote["ltp"]
        day = client.get_expiry_date(name)[0]
        print(name, day, spot, quote["freshness"])
        ce, pe, atm = client.ATM_Strike_Selection(name, day, spot_price=spot)
        itm = client.ITM_Strike_Selection(name, day, 1, spot_price=spot)
        otm = client.OTM_Strike_Selection(name, day, 1, spot_price=spot)
        if not (itm[2] < atm < otm[2] and otm[3] < atm < itm[3]
                and itm[2] < spot < itm[3] and otm[3] < spot < otm[2]):
            raise SystemExit("Unexpected strike direction.")
        for mode, pair in (("ATM", (ce, pe, atm, atm)), ("ITM", itm), ("OTM", otm)):
            if (pair[0] != client.get_option_symbol(name, day, pair[2], "CE")
                    or pair[1] != client.get_option_symbol(name, day, pair[3], "PE")):
                raise SystemExit("Unexpected contract.")
            print(mode, pair[0], "|", pair[1])


if __name__ == "__main__":
    try:
        main()
    except BreezeXError as exc:
        raise SystemExit(exc.status) from None
