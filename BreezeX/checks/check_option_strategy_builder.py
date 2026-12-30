"""Build and edit a two-leg options plan without a broker connection."""
import json

from breezex import OptionStrategyEngine


def main():
    engine = OptionStrategyEngine()
    spread = engine.build_multileg_strategy("Practice", "NIFTY", legs={
        "lower": dict(instrument="CE", direction="LONG", strike="ATM"),
        "upper": dict(instrument="CE", direction="SHORT", strike="OTM", steps=1),
    })
    wider = spread.update_leg("upper", steps=2)
    print(json.dumps(wider.to_dict(), indent=2))
    if spread.get_legs()["upper"]["steps"] != 1 or wider.get_legs()["upper"]["steps"] != 2:
        raise AssertionError("Leg edit was not isolated")
    if wider.to_automation_kwargs()["expiry"] != 0:
        raise AssertionError("Unexpected expiry")
    print("PASS offline multi-leg strategy builder")


if __name__ == "__main__":
    main()
