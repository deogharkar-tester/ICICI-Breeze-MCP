"""Build two offline options plans and verify their settings stay independent."""
import json

from breezex import OptionStrategyEngine, ValidationError


def main():
    engine = OptionStrategyEngine(lots=1, expiry=0)
    index = engine.build_strategy("Index practice", "NIFTY")
    engine.configure_strategy(lots=2)
    stock = engine.build_strategy("Stock practice", "RELIANCE", exchange="NSE", expiry=1)
    print(json.dumps([index.to_dict(), stock.to_dict()], indent=2))
    try:
        engine.configure_strategy(mode="LIVE", lots=3)
    except ValidationError:
        pass
    else:
        raise AssertionError("Unexpected LIVE configuration")
    if engine.get_strategy_config()["lots"] != 2 or engine.reset_strategy_config()["lots"] != 1:
        raise AssertionError("Configuration rollback or reset failed")
    if index.config.lots != 1 or stock.config.lots != 2 or stock.config.expiry != 1:
        raise AssertionError("Draft settings changed")
    print("PASS offline options strategy configuration")


if __name__ == "__main__":
    main()
