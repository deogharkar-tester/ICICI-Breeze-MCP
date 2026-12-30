"""Compare a synthetic current ATM IV with five prior daily readings."""
from breezex import OptionStrategyEngine


def main():
    engine = OptionStrategyEngine()
    history = [0.12, 0.14, 0.16, 0.18, 0.32]
    rank = engine.get_iv_rank(history, current_iv=0.20)
    percentile = engine.get_iv_percentile(history, current_iv=0.20)
    print(f"IV rank {rank:.2f} | IV percentile {percentile:.2f}%")
    if (rank, percentile) != (40.0, 80.0):
        raise AssertionError("Unexpected IV comparison")


if __name__ == "__main__":
    main()
